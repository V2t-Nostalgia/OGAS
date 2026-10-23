from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


SPEC = importlib.util.spec_from_file_location(
    "headless_experiment", Path(__file__).parents[1] / "tools" / "headless_experiment.py"
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
PATH_TYPE = type(Path())


def write_session(root: Path, port: int = 43210) -> dict:
    session = {
        "game": {"pid": 123, "start_ticks": 456, "exe": "/game/stellaris"},
        "xvfb": {"pid": 124, "start_ticks": 457, "exe": "/usr/bin/Xvfb"},
        "port": port,
    }
    root.joinpath("session.json").write_text(json.dumps(session), encoding="utf8")
    return session


@contextlib.contextmanager
def reply_server(payload: bytes):
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    server.settimeout(5)
    port = server.getsockname()[1]

    def serve():
        try:
            connection, _ = server.accept()
            with connection:
                connection.settimeout(5)
                received = bytearray()
                while b"\n" not in received:
                    chunk = connection.recv(4096)
                    if not chunk:
                        break
                    received.extend(chunk)
                connection.sendall(payload)
        except OSError:
            pass
        finally:
            server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        server.close()
        thread.join(5)
        if thread.is_alive():
            raise AssertionError("loopback protocol fixture did not finish")


def command_args(root: Path, command: str, timeout: float = 2.0):
    return SimpleNamespace(run_dir=root, command=command, timeout=timeout)


class BinaryAndEvidenceBoundaryTests(unittest.TestCase):
    def test_body_research_requires_runtime_before_any_startup(self):
        args = SimpleNamespace(serialized_body_research=True, runtime_library=None)
        with patch.object(MODULE.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ValueError, "explicit Runtime library"):
                MODULE.start(args)
        popen.assert_not_called()

    def test_body_capture_requires_probe_before_any_startup(self):
        args = SimpleNamespace(capture_command_bodies=True, probe_library=None)
        with patch.object(MODULE.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(ValueError, "explicit exact-build probe"):
                MODULE.start(args)
        popen.assert_not_called()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux listener semantics")
    def test_restart_accepts_time_wait_but_rejects_active_listener(self):
        with tempfile.TemporaryDirectory() as folder:
            args = self.launch_args(Path(folder))
            args.run_dir.mkdir()  # Stop immediately after the real port check.
            with patch.object(MODULE, "sha256", return_value=MODULE.SHA256), patch.object(
                MODULE.subprocess, "check_output", return_value=f"Build ID: {MODULE.BUILD_ID}\n"
            ), patch.object(MODULE.subprocess, "Popen") as popen:
                with socket.socket() as listener:
                    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    listener.bind(("127.0.0.1", 0)); listener.listen(1)
                    args.port = listener.getsockname()[1]
                    with self.assertRaises(OSError): MODULE.start(args)
                    with socket.create_connection(("127.0.0.1", args.port)) as client:
                        peer, _ = listener.accept()
                        peer.close()  # Server's active close leaves TIME_WAIT.
                        self.assertEqual(client.recv(1), b"")
                with self.assertRaises(FileExistsError): MODULE.start(args)
                popen.assert_not_called()

    def launch_args(self, root: Path, port: int = 43210):
        game = root / "game"
        game.mkdir()
        (game / "stellaris").write_bytes(b"offline fixture")
        library = root / "headless.so"
        library.write_bytes(b"library fixture")
        return SimpleNamespace(
            game=game,
            run_dir=root / "run",
            port=port,
            timeout=30,
            headless_library=library,
            runtime_library=None,
            save=None,
        )

    def test_hash_or_build_id_mismatch_stops_before_process_start(self):
        cases = (("hash", "0" * 64, MODULE.BUILD_ID), ("build", MODULE.SHA256, "0" * 40))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, digest, build_id in cases:
                with self.subTest(name=name):
                    parent = root / name
                    parent.mkdir()
                    args = self.launch_args(parent)
                    with patch.object(MODULE, "sha256", return_value=digest), patch.object(
                        MODULE.subprocess,
                        "check_output",
                        return_value=f"Build ID: {build_id}\n",
                    ), patch.object(MODULE.subprocess, "Popen") as popen:
                        with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
                            MODULE.start(args)
                    self.assertFalse(args.run_dir.exists())
                    popen.assert_not_called()

    def test_existing_run_directory_is_never_reused(self):
        with tempfile.TemporaryDirectory() as folder:
            args = self.launch_args(Path(folder))
            args.run_dir.mkdir()
            marker = args.run_dir / "existing-evidence"
            marker.write_text("keep", encoding="utf8")
            with patch.object(MODULE, "sha256", return_value=MODULE.SHA256), patch.object(
                MODULE.subprocess, "check_output", return_value=f"Build ID: {MODULE.BUILD_ID}\n"
            ), patch.object(MODULE.socket, "socket"), patch.object(
                MODULE.subprocess, "Popen"
            ) as popen:
                with self.assertRaises(FileExistsError):
                    MODULE.start(args)
            self.assertEqual(marker.read_text(encoding="utf8"), "keep")
            popen.assert_not_called()

    def test_write_new_never_replaces_existing_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.json"
            MODULE.write_new(path, {"first": True})
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                MODULE.write_new(path, {"second": True})
            self.assertEqual(path.read_bytes(), before)

    def test_failed_serialization_leaves_no_partial_evidence_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.json"
            with self.assertRaises(TypeError):
                MODULE.write_new(path, {"not_json": object()})
            self.assertFalse(path.exists())


class ProcessIdentityAndCleanupTests(unittest.TestCase):
    def test_wrong_pid_identity_fails_before_control_connection(self):
        expected = {"pid": 123, "start_ticks": 456, "exe": "/game/stellaris"}
        for changed in (
            {"pid": 999, "start_ticks": 456, "exe": "/game/stellaris"},
            {"pid": 123, "start_ticks": 999, "exe": "/game/stellaris"},
            {"pid": 123, "start_ticks": 456, "exe": "/other/stellaris"},
        ):
            with self.subTest(changed=changed), patch.object(
                MODULE, "identity", return_value=changed
            ):
                with self.assertRaisesRegex(RuntimeError, "identity changed"):
                    MODULE.check_process(expected)

    def test_stop_validates_every_owned_pid_before_sending_a_signal(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            session = write_session(root)
            changed_xvfb = dict(session["xvfb"], start_ticks=999)
            with patch.object(
                MODULE, "identity", side_effect=[session["game"], changed_xvfb]
            ), patch.object(MODULE.os, "kill") as kill:
                with self.assertRaisesRegex(RuntimeError, "identity changed"):
                    MODULE.stop(SimpleNamespace(run_dir=root))
            kill.assert_not_called()

    def test_start_failure_reaps_both_owned_processes(self):
        class FakeProcess:
            def __init__(self, pid):
                self.pid = pid
                self.returncode = None
                self.terminate = Mock()
                self.kill = Mock()
                self.wait = Mock()

            def poll(self):
                return None

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = BinaryAndEvidenceBoundaryTests().launch_args(root)
            args.probe_library = args.headless_library
            args.capture_command_bodies = True
            args.serialized_body_research = True
            args.runtime_library = args.headless_library
            binary = args.game.resolve(strict=True) / "stellaris"
            xvfb = FakeProcess(100)
            game = FakeProcess(200)
            identities = {
                100: {"pid": 100, "start_ticks": 10, "exe": "/usr/bin/Xvfb"},
                200: {"pid": 200, "start_ticks": 20, "exe": str(binary)},
            }
            real_resolve = Path.resolve
            real_open = Path.open

            def fake_resolve(path, *values, **keywords):
                normalized = str(path).replace("\\", "/")
                if normalized.startswith("/proc/") and normalized.endswith("/exe"):
                    return binary
                return real_resolve(path, *values, **keywords)

            def fake_open(path, mode="r", *values, **keywords):
                if "b" in mode and Path(path).name in ("xvfb.log", "game.log"):
                    return io.BytesIO()
                return real_open(path, mode, *values, **keywords)

            with patch.object(MODULE, "sha256", return_value=MODULE.SHA256), patch.object(
                MODULE.subprocess, "check_output", return_value=f"Build ID: {MODULE.BUILD_ID}\n"
            ), patch.object(MODULE.socket, "socket"), patch.object(
                MODULE.os, "pipe", return_value=(10, 11)
            ), patch.object(MODULE.os, "close"), patch.object(
                MODULE.select, "select", return_value=([10], [], [])
            ), patch.object(MODULE.os, "read", return_value=b"99\n"), patch.object(
                MODULE, "identity", side_effect=lambda pid: identities[pid]
            ), patch.object(
                MODULE.subprocess, "Popen", side_effect=[xvfb, game]
            ) as popen, patch.object(
                MODULE, "write_new", side_effect=OSError("evidence disk failed")
            ), patch.object(PATH_TYPE, "resolve", fake_resolve), patch.object(Path, "open", fake_open):
                with self.assertRaises(OSError):
                    MODULE.start(args)
            self.assertEqual(game.terminate.call_count, 1)
            self.assertEqual(game.wait.call_count, 1)
            self.assertEqual(xvfb.terminate.call_count, 1)
            self.assertEqual(xvfb.wait.call_count, 1)
            self.assertEqual(popen.call_args_list[1].kwargs["env"]["IAG_COMMAND_PROBE_CAPTURE_BODIES"], "1")
            self.assertNotIn("IAG_COMMAND_PROBE_CAPTURE_BODIES", popen.call_args_list[0].kwargs["env"])
            self.assertEqual(popen.call_args_list[1].kwargs["env"]["IAG_NATIVE_RUNTIME_BODY_RESEARCH"], "1")
            self.assertNotIn("IAG_NATIVE_RUNTIME_BODY_RESEARCH", popen.call_args_list[0].kwargs["env"])

    def test_xvfb_spawn_failure_closes_the_display_pipe(self):
        with tempfile.TemporaryDirectory() as folder:
            args = BinaryAndEvidenceBoundaryTests().launch_args(Path(folder))
            real_open = Path.open

            def fake_open(path, mode="r", *values, **keywords):
                if "b" in mode and Path(path).name == "xvfb.log":
                    return io.BytesIO()
                return real_open(path, mode, *values, **keywords)

            with patch.object(MODULE, "sha256", return_value=MODULE.SHA256), patch.object(
                MODULE.subprocess, "check_output", return_value=f"Build ID: {MODULE.BUILD_ID}\n"
            ), patch.object(MODULE.socket, "socket"), patch.object(
                MODULE.os, "pipe", return_value=(10, 11)
            ), patch.object(MODULE.os, "close") as close, patch.object(
                MODULE.subprocess, "Popen", side_effect=OSError("spawn failed")
            ), patch.object(Path, "open", fake_open):
                with self.assertRaises(OSError):
                    MODULE.start(args)
            closed = sorted(call.args[0] for call in close.call_args_list)
            self.assertEqual(closed, [10, 11])


class ControlFramingTests(unittest.TestCase):
    def test_complete_ok_reply_is_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with reply_server(b"ok state\n") as port:
                write_session(root, port)
                with patch.object(MODULE, "check_process"):
                    with contextlib.redirect_stdout(io.StringIO()):
                        MODULE.command(command_args(root, "state"))
            receipts = list(root.glob("control-*.json"))
            self.assertEqual(len(receipts), 1)
            self.assertEqual(json.loads(receipts[0].read_text())["reply"], "ok state")

    def test_unterminated_reply_is_not_a_complete_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with reply_server(b"ok state") as port:
                write_session(root, port)
                with patch.object(MODULE, "check_process"):
                    with contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaisesRegex(RuntimeError, "unterminated|complete"):
                            MODULE.command(command_args(root, "state"))

    def test_reply_at_read_limit_is_rejected_as_oversized(self):
        payload = b"ok " + b"x" * (4 * 1024 * 1024)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with reply_server(payload) as port:
                write_session(root, port)
                with patch.object(MODULE, "check_process"):
                    with contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaisesRegex(RuntimeError, "limit|oversized|complete"):
                            MODULE.command(command_args(root, "state"))

    def test_ok_reply_requires_a_protocol_word_boundary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with reply_server(b"okay forged\n") as port:
                write_session(root, port)
                with patch.object(MODULE, "check_process"):
                    with contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaisesRegex(RuntimeError, "did not succeed"):
                            MODULE.command(command_args(root, "state"))

    def test_command_must_fit_headless_line_buffer_before_connecting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write_session(root)
            with patch.object(MODULE, "check_process"), patch.object(
                MODULE.socket, "create_connection", side_effect=AssertionError("connected")
            ) as connect:
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(ValueError, "line|length|fit"):
                        # headless.c uses fgets(line, 1024): command plus newline
                        # must leave room for the terminator in 1023 bytes.
                        MODULE.command(command_args(root, "x" * 1023))
            connect.assert_not_called()

    def test_ephemeral_control_port_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            args = BinaryAndEvidenceBoundaryTests().launch_args(Path(folder), 0)
            with patch.object(MODULE, "sha256", return_value=MODULE.SHA256), patch.object(
                MODULE.subprocess,
                "check_output",
                return_value=f"Build ID: {MODULE.BUILD_ID}\n",
            ), patch.object(MODULE.socket, "socket"), patch.object(
                MODULE.os, "pipe", side_effect=AssertionError("launch proceeded")
            ):
                with self.assertRaisesRegex(ValueError, "port"):
                    MODULE.start(args)


if __name__ == "__main__":
    unittest.main()
