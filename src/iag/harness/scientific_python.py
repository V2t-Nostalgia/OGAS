"""Opt-in Linux container executor for model-authored scientific programs.

No local exec fallback, host mounts, credentials, network or Native callbacks.
The configured image must be a locally installed immutable image ID. The model
can choose code and authorized variables, never Docker options or image paths.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path


class ContainerPythonExecutor:
    def __init__(
        self, image: str, *, timeout_seconds: float = 30, output_bytes: int = 32768
    ):
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
            raise ValueError("Scientific image requires a pinned local image ID")
        if not 0 < timeout_seconds <= 60 or not 1024 <= output_bytes <= 65536:
            raise ValueError("Invalid scientific resource bounds")
        self.image, self.timeout_seconds, self.output_bytes = (
            image,
            timeout_seconds,
            output_bytes,
        )

    def create_arguments(self, name):
        return [
            "docker",
            "create",
            "--name",
            name,
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--user=65534:65534",
            "--pids-limit=32",
            "--memory=512m",
            "--memory-swap=512m",
            "--cpus=1",
            "--ulimit=cpu=15:15",
            "--ulimit=nofile=64:64",
            "--ulimit=fsize=8388608:8388608",
            "--tmpfs=/workspace:rw,noexec,nosuid,nodev,size=64m,mode=1777",
            "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
            "--ipc=private",
            "--shm-size=16m",
            "--log-driver=none",
            "--label=ogas.scientific=true",
            "-i",
            self.image,
        ]

    @staticmethod
    def _docker(*args):
        return subprocess.run(
            ["docker", *args], capture_output=True, timeout=15, check=True
        )

    def execute(self, request):
        encoded = json.dumps(request, allow_nan=False).encode()
        if len(encoded) > 8 * 1024 * 1024 or len(request["code"]) > 20000:
            raise ValueError("Scientific input budget exceeded")
        if os.name != "posix":
            raise RuntimeError(
                "Scientific CPython requires the isolated Linux worker; no host fallback"
            )
        name = "ogas-science-" + uuid.uuid4().hex
        start = time.perf_counter()
        process = None
        buffers = {"stdout": bytearray(), "stderr": bytearray()}
        exceeded = threading.Event()
        metrics = {
            "sampled_memory_peak_bytes": 0,
            "sampled_cpu_seconds": 0.0,
            "sampled_rss_peak_bytes": 0,
            "sampled_process_peak": 0,
            "startup_seconds": None,
        }
        reason = None
        try:
            # Docker client proxy settings can otherwise inject host credentials
            # as container environment variables. Creation uses an empty config.
            with tempfile.TemporaryDirectory(prefix="ogas-docker-client-") as config:
                subprocess.run(
                    self.create_arguments(name),
                    capture_output=True,
                    check=True,
                    timeout=30,
                    env={"PATH": os.defpath, "HOME": config, "DOCKER_CONFIG": config},
                )
            process = subprocess.Popen(
                ["docker", "start", "-ai", name],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            def read(pipe, key):
                while chunk := pipe.read1(4096):
                    remaining = self.output_bytes - len(buffers[key])
                    buffers[key].extend(chunk[: max(0, remaining)])
                    if len(chunk) > remaining:
                        exceeded.set()

            def feed():
                try:
                    process.stdin.write(encoded)
                    process.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

            readers = [
                threading.Thread(target=read, args=(process.stdout, "stdout")),
                threading.Thread(target=read, args=(process.stderr, "stderr")),
                threading.Thread(target=feed),
            ]
            for thread in readers:
                thread.start()
            cgroup = None
            while process.poll() is None:
                if exceeded.is_set():
                    reason = "output_limit"
                elif time.perf_counter() - start > self.timeout_seconds:
                    reason = "wall_time_limit"
                if reason:
                    self._docker("kill", name)
                    break
                if cgroup is None:
                    pid = int(
                        self._docker(
                            "inspect", "--format", "{{.State.Pid}}", name
                        ).stdout
                    )
                    if pid:
                        try:
                            relative = next(
                                line[3:]
                                for line in Path(f"/proc/{pid}/cgroup")
                                .read_text()
                                .splitlines()
                                if line.startswith("0::")
                            )
                            cgroup = Path("/sys/fs/cgroup") / relative.lstrip("/")
                            metrics["startup_seconds"] = time.perf_counter() - start
                        except (OSError, StopIteration):
                            pass
                if cgroup is not None:
                    try:
                        metrics["sampled_memory_peak_bytes"] = max(
                            metrics["sampled_memory_peak_bytes"],
                            int((cgroup / "memory.peak").read_text()),
                        )
                        metrics["sampled_process_peak"] = max(
                            metrics["sampled_process_peak"],
                            int((cgroup / "pids.current").read_text()),
                        )
                        cpu = dict(
                            line.split()
                            for line in (cgroup / "cpu.stat").read_text().splitlines()
                        )
                        metrics["sampled_cpu_seconds"] = max(
                            metrics["sampled_cpu_seconds"], int(cpu["usage_usec"]) / 1e6
                        )
                        rss = 0
                        for child in (cgroup / "cgroup.procs").read_text().split():
                            try:
                                for line in (
                                    Path(f"/proc/{int(child)}/status")
                                    .read_text()
                                    .splitlines()
                                ):
                                    if line.startswith("VmRSS:"):
                                        rss += int(line.split()[1]) * 1024
                            except OSError:
                                pass
                        metrics["sampled_rss_peak_bytes"] = max(
                            metrics["sampled_rss_peak_bytes"], rss
                        )
                    except OSError:
                        pass
                time.sleep(0.02)
            process.wait(timeout=10)
            for thread in readers:
                thread.join(timeout=5)
            status = json.loads(
                self._docker("inspect", "--format", "{{json .State}}", name).stdout
            )
            reason = reason or (
                "output_limit"
                if exceeded.is_set()
                else "memory_limit"
                if status.get("OOMKilled")
                else "program_error"
                if status["ExitCode"]
                else "completed"
            )
            return {
                "status": reason,
                "exit_code": status["ExitCode"],
                **{
                    k: bytes(v).decode("utf-8", errors="replace")
                    for k, v in buffers.items()
                },
                "metrics": {
                    **metrics,
                    "wall_seconds": time.perf_counter() - start,
                    "measurement": "Host cgroup and member-process RSS samples; short-lived exit may precede final CPU/RSS sample. Cgroup memory includes page cache; aggregate RSS may double-count shared pages.",
                },
                "image": self.image,
            }
        finally:
            # Remove this exact owned container, including all its descendants.
            # Never match by a user-supplied label or stop unrelated services.
            cleanup = subprocess.run(
                ["docker", "rm", "-f", name],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            if cleanup.returncode and b"No such container" not in cleanup.stderr:
                raise RuntimeError(
                    "Scientific container cleanup failed; operator investigation required"
                )


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    payload = sys.stdin.buffer.read(8 * 1024 * 1024 + 1)
    if len(payload) > 8 * 1024 * 1024:
        raise ValueError("Scientific input budget exceeded")
    print(
        json.dumps(
            ContainerPythonExecutor(args.image).execute(json.loads(payload)),
            allow_nan=False,
        )
    )
