"""Clausewitz parsing through the optional CWTools bridge.

The bridge protocol and conservative node shape are adapted from
``services/stellaris_native_runtime/tools/script_candidates/syntax.py`` and
``parser/Program.cs`` at repository commit ``c8140fb``.  This module does not
execute game scripts and deliberately provides no regex parser fallback.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Self, runtime_checkable

from iag.core.paths import project_root


class ParseError(ValueError):
    """A document could not be represented by the configured parser."""


class ParserUnavailableError(RuntimeError):
    """No community parser bridge is available for this installation."""


@dataclass(frozen=True)
class Node:
    """Ordered Clausewitz node preserving duplicates and source locations."""

    key: str | None
    operator: str = "="
    value: str | None = None
    children: tuple[Node, ...] | None = None
    line: int = 0
    column: int = 0
    end_line: int = 0
    end_column: int = 0
    quoted: bool = False
    scalar_kind: str | None = None

    @classmethod
    def from_json(cls, row: dict[str, Any]) -> Node:
        children = row.get("children")
        return cls(
            key=row.get("key"),
            operator=str(row.get("operator") or "="),
            value=row.get("value"),
            children=None
            if children is None
            else tuple(cls.from_json(child) for child in children),
            line=int(row.get("line") or 0),
            column=int(row.get("column") or 0),
            end_line=int(row.get("end_line") or row.get("line") or 0),
            end_column=int(row.get("end_column") or row.get("column") or 0),
            quoted=bool(row.get("quoted")),
            scalar_kind=row.get("scalar_kind"),
        )

    def all(self, key: str) -> tuple[Node, ...]:
        return tuple(node for node in self.children or () if node.key == key)

    def one(self, key: str) -> Node | None:
        matches = self.all(key)
        return matches[0] if len(matches) == 1 else None

    def scalar(self, key: str) -> str | None:
        child = self.one(key)
        return child.value if child is not None else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "operator": self.operator,
            "value": self.value,
            "children": None
            if self.children is None
            else [child.to_dict() for child in self.children],
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column,
            "quoted": self.quoted,
            "scalar_kind": self.scalar_kind,
        }


def nodes_to_json(nodes: tuple[Node, ...]) -> str:
    return json.dumps(
        [node.to_dict() for node in nodes],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def nodes_from_json(value: str) -> tuple[Node, ...]:
    rows = json.loads(value)
    if not isinstance(rows, list):
        raise ParseError("Stored AST is not a node list")
    return tuple(Node.from_json(row) for row in rows)


@runtime_checkable
class ScriptParser(Protocol):
    """Minimal parser contract used by indexing and tests."""

    identity: str

    def parse(self, text: str, path: str = "fixture.txt") -> tuple[Node, ...]: ...

    def close(self) -> None: ...


class CwtoolsParser:
    """One isolated CWTools bridge process.

    ``bridge`` may be a built DLL, an executable, or the bridge ``.csproj``.
    Project mode builds an isolated copy before starting the JSON protocol;
    release packaging should ship a prebuilt DLL and pass it explicitly.
    """

    identity = "cwtools-0.6.0-alpha"

    def __init__(
        self,
        bridge: Path,
        *,
        timeout: float = 60.0,
        command: tuple[str, ...] | None = None,
    ) -> None:
        selected = bridge.resolve(strict=True)
        if command is not None:
            invocation = command
        elif selected.suffix.lower() == ".csproj":
            # Keep build diagnostics off the protocol stream and do not rebuild
            # another executor's parser binaries in the shared source tree.
            build_root = Path(tempfile.mkdtemp(prefix="ogas-cwtools-"))
            copied = build_root / "source"
            shutil.copytree(selected.parent, copied, ignore=shutil.ignore_patterns("bin", "obj", ".git"))
            output = build_root / "output"
            built = subprocess.run(
                ["dotnet", "build", str(copied / selected.name), "-o", str(output), "--verbosity", "quiet"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
            )
            if built.returncode:
                raise ParserUnavailableError(f"CWTools build failed ({build_root}): {(built.stdout + built.stderr)[-4000:]}")
            invocation = ("dotnet", str(output / (selected.stem + ".dll")))
        elif selected.suffix.lower() == ".dll":
            dotnet = shutil.which("dotnet")
            if dotnet is None:
                raise ParserUnavailableError("dotnet is required for the CWTools DLL")
            invocation = (dotnet, str(selected))
        else:
            invocation = (str(selected),)
        try:
            self._process = subprocess.Popen(
                list(invocation),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as error:
            raise ParserUnavailableError(
                f"Cannot start CWTools bridge: {error}"
            ) from error
        self.timeout = timeout
        self.bridge = selected
        self._lock = threading.Lock()

    def parse(self, text: str, path: str = "fixture.txt") -> tuple[Node, ...]:
        if len(text.encode("utf-8")) > 16 * 1024 * 1024:
            raise ParseError("Document exceeds parser byte limit")
        with self._lock:
            process = self._process
            if process.poll() is not None:
                raise ParseError("CWTools bridge has exited")
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write(
                json.dumps({"path": path, "text": text}, ensure_ascii=True) + "\n"
            )
            process.stdin.flush()
            timer = threading.Timer(self.timeout, process.kill)
            timer.start()
            try:
                line = process.stdout.readline()
            finally:
                timer.cancel()
            if not line:
                raise ParseError(f"CWTools bridge exited or timed out: {path}")
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ParseError(f"Invalid CWTools bridge response: {path}") from error
            if not row.get("ok"):
                raise ParseError(f"{path}: {row.get('error', 'parse failed')}")
            return tuple(Node.from_json(item) for item in row.get("entries", ()))

    def file(self, path: Path) -> tuple[Node, ...]:
        return self.parse(path.read_text(encoding="utf-8-sig"), str(path))

    def close(self) -> None:
        process = getattr(self, "_process", None)
        if process is None:
            return
        if process.stdin is not None:
            try:
                process.stdin.close()
            except OSError:
                pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        if process.stdout is not None:
            process.stdout.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def default_cwtools_bridge() -> Path | None:
    """Find an explicitly configured or repository-local bridge.

    Release packaging may include a DLL under ``iag/rules/runtime``.  The
    current repository keeps the bridge under services, so installed wheels
    need either that resource at packaging time or ``IAG_CWTOOLS_BRIDGE``.
    """

    configured = os.environ.get("IAG_CWTOOLS_BRIDGE")
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.exists():
            return candidate
    roots = [
        Path(__file__).resolve().parent / "runtime",
        project_root() / "resources" / "rules-parser",
        project_root() / "dist" / "rules-parser",
    ]
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve().parent
        roots.extend(
            (
                executable / "resources" / "rules-parser",
                executable / "rules-parser",
            )
        )
    for root in roots:
        for name in ("CwtoolsBridge.exe", "CwtoolsBridge.dll", "CwtoolsBridge.csproj"):
            packaged = root / name
            if not packaged.is_file():
                continue
            if packaged.suffix.lower() in {".dll", ".csproj"} and not shutil.which(
                "dotnet"
            ):
                continue
            return packaged
    repository = project_root()
    parser_root = (
        repository
        / "services"
        / "stellaris_native_runtime"
        / "tools"
        / "script_candidates"
        / "parser"
    )
    for configuration in ("Debug", "Release"):
        built = parser_root / "bin" / configuration / "net9.0" / "CwtoolsBridge.dll"
        if built.is_file():
            return built
    project = parser_root / "CwtoolsBridge.csproj"
    if project.is_file() and shutil.which("dotnet"):
        return project
    return None


def make_parser(value: ScriptParser | Path | str | None = None) -> ScriptParser:
    """Construct a parser or fail with an actionable installation error."""

    if isinstance(value, str) and value.strip().lower() in {
        "",
        "auto",
        "cwtools",
        "default",
    }:
        value = None
    if value is None:
        path = default_cwtools_bridge()
        if path is None:
            raise ParserUnavailableError(
                "No CWTools bridge found. Set IAG_CWTOOLS_BRIDGE to a built "
                "CwtoolsBridge DLL/project or supply parser=."
            )
        return CwtoolsParser(path)
    if isinstance(value, (str, Path)):
        return CwtoolsParser(Path(value))
    return value
