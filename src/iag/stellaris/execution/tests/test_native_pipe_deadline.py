"""The Windows pipe client must not wait forever for a runtime that stopped answering."""
import ctypes
import os
import threading
import time
import uuid

import pytest

from iag.stellaris.execution.native_runtime import NativeRuntimeBusy, NativeRuntimeClient, NativeRuntimeError

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows named pipes")


class PipeServer:
    """One-client-at-a-time byte pipe, like the runtime's own server."""

    def __init__(self, reply, *, hold=0.0):
        from ctypes import wintypes

        self.name = r"\\.\pipe\ogas-test-" + uuid.uuid4().hex
        self.reply, self.hold = reply, hold
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.CreateNamedPipeW.restype = wintypes.HANDLE
        self.k.CreateNamedPipeW.argtypes = (wintypes.LPCWSTR, *[wintypes.DWORD] * 6, wintypes.LPVOID)
        for call in (self.k.ConnectNamedPipe, self.k.ReadFile, self.k.WriteFile):
            call.argtypes = None
        self.release = threading.Event()
        self.pipe = self._instance()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _instance(self):
        handle = self.k.CreateNamedPipeW(self.name, 3, 0, 1, 65536, 8192, 1000, None)
        assert handle not in (None, ctypes.c_void_p(-1).value)
        return ctypes.c_void_p(handle)

    def _serve(self):
        from ctypes import wintypes

        while not self.release.is_set():
            self.k.ConnectNamedPipe(self.pipe, None)
            buffer, count = ctypes.create_string_buffer(4096), wintypes.DWORD()
            self.k.ReadFile(self.pipe, buffer, 4096, ctypes.byref(count), None)
            if self.reply is None:
                self.release.wait()
            else:
                time.sleep(self.hold)
                self.k.WriteFile(self.pipe, self.reply, len(self.reply), ctypes.byref(count), None)
                self.k.FlushFileBuffers(self.pipe)
            self.k.DisconnectNamedPipe(self.pipe)

    def close(self):
        self.release.set()
        try:
            open(self.name, "r+b", buffering=0).close()
        except OSError:
            pass
        self.thread.join(2)
        self.k.CloseHandle(self.pipe)


@pytest.fixture
def server(request):
    made = []

    def make(reply, **options):
        made.append(PipeServer(reply, **options))
        return made[-1]

    yield make
    for item in made:
        item.close()


def test_reply_is_read_to_the_newline(server):
    pipe = server(b"one\ttwo\n")
    assert NativeRuntimeClient(pipe.name, timeout_seconds=2)._exchange(b"ask\n") == "one\ttwo"


def test_multichunk_reply_keeps_the_entire_object(server):
    message = "x" * (2 * 65536 + 1)
    pipe = server((message + "\n").encode())
    assert NativeRuntimeClient(pipe.name)._exchange(b"IAG1\ttest\tinspect_native_objects\t0\n") == message


def test_silent_runtime_ends_at_the_response_deadline(server):
    pipe = server(None)
    client = NativeRuntimeClient(pipe.name, timeout_seconds=1, response_seconds=1)
    started = time.monotonic()
    with pytest.raises(NativeRuntimeBusy):
        client._exchange(b"ask\n")
    assert 0.9 <= time.monotonic() - started < 3


def test_pipe_held_by_another_request_is_busy_not_broken(server):
    pipe = server(b"late\n", hold=2.5)
    first = threading.Thread(target=lambda: NativeRuntimeClient(pipe.name, timeout_seconds=5)._exchange(b"a\n"))
    first.start()
    time.sleep(0.3)
    with pytest.raises(NativeRuntimeBusy):
        NativeRuntimeClient(pipe.name, timeout_seconds=1)._exchange(b"b\n")
    first.join()


def test_missing_pipe_is_a_plain_failure():
    with pytest.raises(NativeRuntimeError) as failure:
        NativeRuntimeClient(r"\\.\pipe\ogas-test-missing-" + uuid.uuid4().hex, timeout_seconds=1)._exchange(b"a\n")
    assert not isinstance(failure.value, NativeRuntimeBusy)


def test_default_deadline_outlasts_the_runtime_budget():
    assert NativeRuntimeClient("x").response_seconds == 30
    assert NativeRuntimeClient("x", timeout_seconds=60).response_seconds == 70
    assert NativeRuntimeClient("x", timeout_seconds=5, response_seconds=5).response_seconds == 5
