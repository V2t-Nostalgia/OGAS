"""Deterministic coverage for the development bridge's cold build."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import threading

import pytest

from iag.rules import parser


@pytest.fixture
def project(tmp_path, monkeypatch):
    path = tmp_path / "source" / "TestBridge.csproj"
    path.parent.mkdir()
    path.write_text("<Project />", encoding="utf-8")
    monkeypatch.setattr(parser, "_PROJECT_BUILDS", {})
    yield path
    for directory, _ in parser._PROJECT_BUILDS.values():
        directory.cleanup()


def test_concurrent_services_share_build_but_not_parser_processes(project, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def build(command, **kwargs):
        calls.append((command, kwargs))
        entered.set()
        assert release.wait(3)
        Path(command[command.index("-o") + 1]).mkdir()
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(parser.subprocess, "run", build)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(parser.CwtoolsParser, project)
        try:
            assert entered.wait(2)
            second = pool.submit(parser.CwtoolsParser, project)
        finally:
            release.set()
        one, two = first.result(), second.result()
    assert len(calls) == 1
    assert one is not two and one._invocation == two._invocation
    assert one._process is two._process is None
    one.close()
    with parser.CwtoolsParser(project) as reused, two.spawn() as spawned:
        assert reused._invocation == spawned._invocation == two._invocation
        assert Path(reused._invocation[1]).parent.is_dir()
    two.close()
    assert len(calls) == 1
    assert calls[0][1]["timeout"] == 60
    assert calls[0][1]["creationflags"] == (subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)


@pytest.mark.parametrize("failure,code", [
    ("timeout", "rules_parser_build_timeout"),
    ("exit", "rules_parser_build_failed"),
    ("missing", "rules_parser_start_failed"),
])
def test_build_failures_are_bounded_identified_and_cleaned(project, monkeypatch, failure, code):
    roots = []

    def build(command, **kwargs):
        roots.append(Path(command[command.index("-o") + 1]).parent)
        assert kwargs["timeout"] == .1
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if failure == "missing":
            raise FileNotFoundError("dotnet fixture missing")
        return subprocess.CompletedProcess(command, 1, "fixture build failure", "")

    monkeypatch.setattr(parser.subprocess, "run", build)
    with pytest.raises(parser.ParserUnavailableError) as raised:
        parser.CwtoolsParser(project, timeout=.1)
    assert raised.value.code == code
    assert not parser._PROJECT_BUILDS
    assert len(roots) == 1 and not roots[0].exists()
