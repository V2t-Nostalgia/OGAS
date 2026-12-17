"""SQLite-backed structured rule index with source and override provenance."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property, lru_cache
from pathlib import Path
from itertools import count
from typing import Any, Self

from .load_order import LoadPlan
from .parser import Node, ParseError, ScriptParser, nodes_from_json, nodes_to_json

SCHEMA_VERSION = "iag.rules.db.v3"
DEFINITION_POLICY = "later_loaded_definition_wins"
CONDITION_CONTAINERS = frozenset(
    {
        "potential",
        "allow",
        "trigger",
        "can_use",
        "possible",
        "show_trigger",
        "visible",
        "is_potential",
        "potential_trigger",
    }
)

# Explicit wrapper identities observed in Stellaris 4.5.2 common/ files. Other
# families retain their top-level key. The KEY spelling occurs in
# 00_projects_federations.txt; scripted_loc uses all three wrapper spellings.
_WRAPPER_IDENTITY_FIELDS: dict[tuple[str, str], tuple[str, ...]] = {
    ("component_templates", "weapon_component_template"): ("key",),
    ("component_templates", "utility_component_template"): ("key",),
    ("component_templates", "strike_craft_component_template"): ("key",),
    ("section_templates", "ship_section_template"): ("key",),
    ("component_sets", "component_set"): ("key",),
    ("special_projects", "special_project"): ("key", "KEY"),
    ("global_ship_designs", "ship_design"): ("name",),
    ("scripted_loc", "defined_text"): ("name",),
    ("scripted_loc", "define_text"): ("name",),
    ("scripted_loc", "defined_txt"): ("name",),
    ("message_types", "message_type"): ("key",),
}

# These families consist of wrappers whose identities are supplied by their
# children. A top-level key such as inline_script does not identify the
# definitions it expands to, so it must remain unresolved rather than merge
# unrelated declarations under one invented identity.
_WRAPPER_ONLY_FAMILIES = frozenset(
    family for family, _wrapper in _WRAPPER_IDENTITY_FIELDS
)

_PARAMETER_MARKERS = ("$", "@", "[", "]")


class RuleIndexError(RuntimeError):
    """An index is unavailable, stale or structurally invalid."""


class SourceChangedError(RuleIndexError):
    """A file changed after it was indexed."""


@dataclass(frozen=True)
class SourceRef:
    layer_ordinal: int
    layer_name: str
    relative_path: str
    absolute_path: str
    sha256: str
    line: int
    column: int
    end_line: int
    end_column: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "layer_ordinal": self.layer_ordinal,
            "layer_name": self.layer_name,
            "relative_path": self.relative_path,
            "absolute_path": self.absolute_path,
            "sha256": self.sha256,
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column,
        }


@dataclass(frozen=True)
class DefinitionView:
    definition_id: int
    family: str
    key: str
    definition_type: str
    source: SourceRef
    ast_sha256: str
    effective: bool
    shadowed_by: tuple[int, ...]
    override_certainty: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "definition_id": self.definition_id,
            "family": self.family,
            "key": self.key,
            "definition_type": self.definition_type,
            "source": self.source.as_dict(),
            "ast_sha256": self.ast_sha256,
            "effective": self.effective,
            "shadowed_by": list(self.shadowed_by),
            "override_certainty": self.override_certainty,
        }


@dataclass(frozen=True)
class ConditionView:
    name: str
    path: tuple[str, ...]
    nodes: tuple[Node, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": list(self.path),
            "ast": [node.to_dict() for node in self.nodes],
        }


@dataclass(frozen=True)
class NodeMatch:
    role: str
    definition_id: int
    family: str
    definition_key: str
    path: str
    key: str | None
    operator: str
    value: str | None
    line: int
    column: int
    source: SourceRef

    def as_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "definition_id": self.definition_id,
            "family": self.family,
            "definition_key": self.definition_key,
            "path": self.path,
            "key": self.key,
            "operator": self.operator,
            "value": self.value,
            "line": self.line,
            "column": self.column,
            "source": self.source.as_dict(),
        }


@dataclass(frozen=True)
class SearchHit:
    definition_id: int
    family: str
    key: str
    score: float
    snippet: str
    source: SourceRef

    def as_dict(self) -> dict[str, Any]:
        return {
            "definition_id": self.definition_id,
            "family": self.family,
            "key": self.key,
            "score": self.score,
            "snippet": self.snippet,
            "source": self.source.as_dict(),
        }


@dataclass(frozen=True)
class RulePackage:
    fingerprint: str
    ast_fingerprint: str
    game_version: str
    order_source: str
    parser_identity: str
    indexed_at: str
    definitions: int
    effective_definitions: int
    shadowed_definitions: int
    files: int
    parse_errors: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...]
    status: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "fingerprint": self.fingerprint,
            "ast_fingerprint": self.ast_fingerprint,
            "game_version": self.game_version,
            "order_source": self.order_source,
            "parser_identity": self.parser_identity,
            "indexed_at": self.indexed_at,
            "definitions": self.definitions,
            "effective_definitions": self.effective_definitions,
            "shadowed_definitions": self.shadowed_definitions,
            "files": self.files,
            "parse_errors": list(self.parse_errors),
            "warnings": list(self.warnings),
            "status": self.status,
            "definition_override_policy": DEFINITION_POLICY,
            "engine_loaded": False,
        }


def _family(relative_path: str) -> str:
    parts = relative_path.replace("\\", "/").split("/")
    if parts and parts[0] == "common" and len(parts) > 1:
        return parts[1]
    return parts[0] if parts else "unknown"


def _walk_nodes(
    nodes: Sequence[Node], path: tuple[str, ...] = ()
) -> Iterable[tuple[tuple[str, ...], Node]]:
    for node in nodes:
        current = path + (node.key or "[]",)
        yield current, node
        if node.children:
            yield from _walk_nodes(node.children, current)


def _flat_text(nodes: Sequence[Node]) -> str:
    values: list[str] = []
    for _path, node in _walk_nodes(nodes):
        if node.key:
            values.append(node.key)
        if node.value:
            values.append(node.value)
    return " ".join(values)


def condition_sections(node: Node) -> tuple[ConditionView, ...]:
    sections: list[ConditionView] = []
    for child in node.children or ():
        if child.key in CONDITION_CONTAINERS and child.children is not None:
            sections.append(
                ConditionView(name=child.key, path=(child.key,), nodes=child.children)
            )
    return tuple(sections)


def _create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA foreign_keys = ON;
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE layers (
          ordinal INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          root TEXT NOT NULL,
          descriptor_path TEXT,
          descriptor_sha256 TEXT,
          replace_paths TEXT NOT NULL,
          dependencies TEXT NOT NULL,
          source TEXT NOT NULL,
          supported_version TEXT
        );
        CREATE TABLE files (
          file_id INTEGER PRIMARY KEY,
          layer_ordinal INTEGER NOT NULL REFERENCES layers(ordinal),
          layer_name TEXT NOT NULL,
          relative_path TEXT NOT NULL,
          absolute_path TEXT NOT NULL,
          sha256 TEXT NOT NULL,
          size INTEGER NOT NULL,
          UNIQUE(layer_ordinal, relative_path)
        );
        CREATE TABLE file_ast (file_id INTEGER PRIMARY KEY REFERENCES files(file_id), nodes_json TEXT NOT NULL);
        CREATE TABLE definitions (
          definition_id INTEGER PRIMARY KEY,
          family TEXT NOT NULL,
          key TEXT NOT NULL,
          definition_type TEXT NOT NULL,
          file_id INTEGER NOT NULL REFERENCES files(file_id),
          node_ordinal INTEGER NOT NULL,
          ast_json TEXT NOT NULL,
          body_text TEXT NOT NULL,
          ast_sha256 TEXT NOT NULL,
          effective INTEGER NOT NULL CHECK(effective IN (0,1)),
          override_certainty TEXT NOT NULL
        );
        CREATE TABLE nodes (
          node_id INTEGER PRIMARY KEY,
          definition_id INTEGER NOT NULL REFERENCES definitions(definition_id),
          parent_id INTEGER,
          path TEXT NOT NULL,
          key TEXT,
          operator TEXT NOT NULL,
          value TEXT,
          line INTEGER NOT NULL,
          column INTEGER NOT NULL
        );
        CREATE TABLE overrides (
          winner_id INTEGER NOT NULL REFERENCES definitions(definition_id),
          shadowed_id INTEGER NOT NULL REFERENCES definitions(definition_id),
          family TEXT NOT NULL,
          key TEXT NOT NULL,
          reason TEXT NOT NULL,
          certainty TEXT NOT NULL,
          PRIMARY KEY(winner_id, shadowed_id)
        );
        CREATE TABLE file_shadows (
          shadowed_layer INTEGER NOT NULL,
          shadowed_path TEXT NOT NULL,
          by_layer INTEGER NOT NULL,
          reason TEXT NOT NULL,
          replacement_path TEXT
        );
        CREATE TABLE parse_errors (
          layer_ordinal INTEGER NOT NULL,
          relative_path TEXT NOT NULL,
          sha256 TEXT NOT NULL,
          error TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE definitions_fts USING fts5(
          key, family, body_text, source_path, content=''
        );
        """
    )


def _insert_meta(connection: sqlite3.Connection, key: str, value: Any) -> None:
    connection.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?)",
        (key, json.dumps(value, ensure_ascii=False, sort_keys=True)),
    )


def _insert_nodes(
    connection: sqlite3.Connection,
    definition_id: int,
    nodes: Sequence[Node],
    *,
    node_ids,
    root_component: str | None = None,
) -> None:
    def rows(branch, parent_id, parent_path):
        for index, node in enumerate(branch):
            component = root_component if parent_id is None and index == 0 and root_component else node.key or "[]"
            path = parent_path + (component,)
            node_id = next(node_ids)
            yield node_id, definition_id, parent_id, ".".join(path), node.key, node.operator, node.value, node.line, node.column
            if node.children:
                yield from rows(node.children, node_id, path)

    connection.executemany(
        """INSERT INTO nodes(node_id,definition_id,parent_id,path,key,operator,value,line,column)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        rows(nodes, None, ()),
    )


def _parse_file(parser, file):
    try:
        raw = file.absolute_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != file.sha256:
            raise SourceChangedError(f"Indexed source changed: {file.relative_path}")
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        return file, parser.parse(text, file.relative_path), None
    except (OSError, UnicodeError, ParseError) as error:
        return file, (), str(error)


def _parse_files(files, parser, workers):
    workers = min(workers, len(files))
    if workers <= 1 or not hasattr(parser, "spawn"):
        yield from (_parse_file(parser, file) for file in files)
        return
    with ExitStack() as resources:
        parsers = [parser] + [resources.enter_context(parser.spawn()) for _ in range(workers - 1)]
        pool = resources.enter_context(ThreadPoolExecutor(max_workers=workers))
        inputs = iter(files)
        queue = deque((worker, pool.submit(_parse_file, worker, next(inputs))) for worker in parsers)
        while queue:
            worker, future = queue.popleft()
            result = future.result()
            file = next(inputs, None)
            if file is not None:
                queue.append((worker, pool.submit(_parse_file, worker, file)))
            yield result


def _definition_identity(
    node: Node, family: str, ordinal: int, source_path: str
) -> tuple[str, str | None]:
    """Return the script identity and an explicit unresolved-identity reason."""

    if family in _WRAPPER_ONLY_FAMILIES:
        fields = _WRAPPER_IDENTITY_FIELDS.get((family, str(node.key)))
        if fields is None:
            unresolved_id = (
                f"@unresolved-wrapper:{family}:{node.key}:{source_path}:"
                f"{node.line}:{ordinal}"
            )
            return (
                unresolved_id,
                f"{family} has no identity rule for top-level wrapper {node.key!r}",
            )
        identifiers = tuple(
            child for child in node.children or () if child.key in fields
        )
        if (
            len(identifiers) == 1
            and identifiers[0].value
            and identifiers[0].value.strip()
            and identifiers[0].children is None
            and identifiers[0].operator == "="
            and not any(marker in identifiers[0].value for marker in _PARAMETER_MARKERS)
        ):
            return identifiers[0].value, None
        # Missing fields may live in an inline_script. Preserve the invocation
        # without guessing its expansion or merging it with another template.
        return (
            f"@unresolved-wrapper:{family}:{node.key}:{source_path}:{node.line}:{ordinal}",
            f"{family} wrapper {node.key!r} has no unique literal {'/'.join(fields)}",
        )

    is_event_wrapper = str(node.key) == "event" or str(node.key).endswith("_event")
    if not is_event_wrapper:
        return str(node.key), None
    identifiers = node.all("id")
    if not identifiers:
        return str(node.key), None
    if (
        len(identifiers) == 1
        and identifiers[0].value
        and identifiers[0].children is None
        and "$" not in identifiers[0].value
        and "@" not in identifiers[0].value
    ):
        return identifiers[0].value, None
    return (
        f"@unresolved-event:{node.key}:{source_path}:{node.line}:{ordinal}",
        f"event wrapper {node.key!r} has no unique scalar id",
    )


class RuleIndex:
    """Read model over one immutable package build."""

    def __init__(
        self,
        *,
        load_plan: LoadPlan,
        parser: ScriptParser,
        database_path: str | Path | None = None,
        cache_directory: str | Path | None = None,
        game_executable: str | Path | None = None,
        prebuilt_directory: str | Path | None = None,
        parser_workers: int = 3,
        progress=None,
    ) -> None:
        self.load_plan = load_plan
        self.parser_identity = parser.identity
        self._variables = []
        self._file_nodes = {}
        self._files = {file.relative_path: file for file in load_plan.files}
        self._progress = progress
        self._parser_workers = parser_workers
        self._lock = threading.RLock()
        # Lookup and parameter resolution read the same immutable definition.
        # Keep decoded trees local to this index, including prebuilt indexes.
        self._decode_definition = lru_cache(maxsize=256)(nodes_from_json)
        self._lookup = lru_cache(maxsize=512)(self._lookup_uncached)
        self._database_path = Path(database_path) if database_path is not None else None
        self._temporary: Path | None = None
        self._cache_executable = Path(game_executable) if game_executable else None
        self._report("checking_cache")
        self.cache_key = self._cache_key(parser, self._cache_executable) if cache_directory and game_executable else None
        self.cache_hit = False
        self.cache_source = "built"
        self.portable_identity = None
        if self.cache_key:
            from .prebuilt import portable_identity

            self.portable_identity = portable_identity(self.load_plan, parser, self._cache_executable)
            self._database_path = Path(cache_directory) / (self.cache_key + ".sqlite3")
            shared = os.environ.get("IAG_RULES_SHARED_CACHE")
            if shared and not self._database_path.is_file():
                name = self.cache_key
                if self.portable_identity:
                    from .prebuilt import file_digest

                    # Vanilla can travel between installations. Modded plans
                    # keep their full local identity, including provenance.
                    manifest = self.load_plan.layers[0].root / "checksum_manifest.txt"
                    name = f"{self.portable_identity}-{file_digest(manifest)}"
                self._database_path = Path(shared) / (name + ".sqlite3")
                if not self._database_path.is_file():
                    self._database_path.parent.mkdir(parents=True, exist_ok=True)
                    # SQLite releases this per-content writer lock on process exit.
                    lock = sqlite3.connect(self._database_path.with_suffix(".lock"), timeout=1800)
                    try:
                        lock.execute("BEGIN IMMEDIATE")
                        self._load_or_build(parser, prebuilt_directory)
                    finally:
                        lock.close()
                    return
        self._load_or_build(parser, prebuilt_directory)

    def _load_or_build(self, parser, prebuilt_directory):
        if self.cache_key:
            if self._database_path.is_file():
                self._open_cached()
                self.cache_hit = True
                self.cache_source = "local"
                return
            if prebuilt_directory and self.portable_identity and self._install_prebuilt(Path(prebuilt_directory)):
                self.cache_hit = True
                self.cache_source = "prebuilt"
                return
        target = self._build_target()
        try:
            self._connection = sqlite3.connect(
                str(target), check_same_thread=False, timeout=30
            )
            self._connection.row_factory = sqlite3.Row
            self._build(parser)
        except BaseException:
            try:
                self._connection.close()
            except (AttributeError, sqlite3.Error):
                pass
            if self._temporary is not None:
                self._temporary.unlink(missing_ok=True)
            raise

    def _report(self, stage, processed=None, eta=None):
        if self._progress is not None:
            self._progress(stage, processed, len(self.load_plan.files), eta)

    def _install_prebuilt(self, directory):
        from .prebuilt import matching_bundle, unpack_bundle

        for bundle in matching_bundle(directory, self.portable_identity, self._cache_executable):
            self._report("loading_prebuilt")
            target = self._build_target()
            try:
                unpack_bundle(bundle, target)
                self._open_cached(target, require_portable=True)
                self._connection.close()
            except (OSError, ValueError, KeyError, TypeError, EOFError, sqlite3.Error, RuleIndexError):
                target.unlink(missing_ok=True)
                self._temporary = None
                self._variables.clear()
                self._file_nodes.clear()
                continue
            self._publish_cached()
            self._open_cached()
            return True
        return False

    def _cache_key(self, parser, executable):
        manifest = self.load_plan.layers[0].root / "checksum_manifest.txt"
        if not executable.is_file() or not manifest.is_file():
            return None

        def digest(path):
            with Path(path).open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()

        bridge = getattr(parser, "bridge", None)
        identity = (SCHEMA_VERSION, self.load_plan.fingerprint, self.parser_identity,
                    digest(executable), digest(manifest), digest(bridge) if bridge else None)
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def _open_cached(self, path=None, *, require_portable=False):
        self._variables.clear()
        self._file_nodes.clear()
        connection = sqlite3.connect((path or self._database_path).resolve().as_uri() + "?mode=ro",
                                     uri=True, check_same_thread=False, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            metadata = {row["key"]: json.loads(row["value"]) for row in connection.execute("SELECT * FROM meta")}
            portable = self.portable_identity and metadata.get("portable_identity") == self.portable_identity
            if (metadata["schema_version"] != SCHEMA_VERSION
                    or ((require_portable or metadata["cache_key"] != self.cache_key) and not portable)):
                raise RuleIndexError("Rules cache identity differs from its file name")
            files = {row["relative_path"]: (row["layer_ordinal"], row["sha256"], row["size"])
                     for row in connection.execute("SELECT relative_path,layer_ordinal,sha256,size FROM files")}
            if files != {p: (f.layer_ordinal, f.sha256, f.size) for p, f in self._files.items()}:
                raise RuleIndexError("Indexed files differ from the effective load plan")
            self._fingerprint = self.load_plan.fingerprint
            self._ast_fingerprint = metadata["ast_fingerprint"]
            self._warnings = tuple(dict.fromkeys((*metadata["warnings"], *self.load_plan.warnings)))
            connection.execute("SELECT 1 FROM definitions LIMIT 1").fetchone()
            connection.execute("SELECT 1 FROM nodes LIMIT 1").fetchone()
            self._parse_errors = tuple(dict(row) for row in connection.execute(
                "SELECT * FROM parse_errors ORDER BY rowid"))
            for row in connection.execute("SELECT relative_path,nodes_json FROM file_ast JOIN files USING(file_id)"):
                file = self._files[row["relative_path"]]
                nodes = nodes_from_json(row["nodes_json"])
                if _family(file.relative_path) == "inline_scripts":
                    self._file_nodes[file.relative_path] = file, nodes
                self._variables.extend((file, node) for node in nodes if node.key and node.key.startswith("@"))
        except BaseException:
            connection.close()
            raise
        self._connection = connection

    def _build_target(self) -> Path | str:
        if self._database_path is None:
            return ":memory:"
        parent = self._database_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            prefix=self._database_path.name + ".building-",
            suffix=".sqlite",
            dir=parent,
            delete=False,
        ) as handle:
            self._temporary = Path(handle.name)
        return self._temporary

    def _publish_cached(self):
        try:
            os.link(self._temporary, self._database_path)
        except FileExistsError:
            # Another builder published the same content-addressed index.
            pass
        self._temporary.unlink()
        self._temporary = None

    def _build(self, parser: ScriptParser) -> None:
        self._report("building", 0)
        with closing(_parse_files(self.load_plan.files, parser, self._parser_workers)) as parsed:
            self._write_index(parser, parsed)

    def _write_index(self, parser, parsed):
        connection = self._connection
        _create_schema(connection)
        for layer in self.load_plan.layers:
            connection.execute(
                """INSERT INTO layers(
                  ordinal,name,root,descriptor_path,descriptor_sha256,
                  replace_paths,dependencies,source,supported_version
                ) VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    layer.ordinal,
                    layer.name,
                    "" if self.portable_identity else str(layer.root),
                    str(layer.descriptor_path) if layer.descriptor_path else None,
                    layer.descriptor_sha256,
                    json.dumps(layer.replace_paths),
                    json.dumps(layer.dependencies),
                    layer.source,
                    layer.supported_version,
                ),
            )
        file_ids: dict[tuple[int, str], int] = {}
        for file in self.load_plan.files:
            cursor = connection.execute(
                """INSERT INTO files(
                  layer_ordinal,layer_name,relative_path,absolute_path,sha256,size
                ) VALUES (?,?,?,?,?,?)""",
                (
                    file.layer_ordinal,
                    file.layer_name,
                    file.relative_path,
                    file.relative_path if self.portable_identity else str(file.absolute_path),
                    file.sha256,
                    file.size,
                ),
            )
            file_ids[(file.layer_ordinal, file.relative_path)] = int(cursor.lastrowid)
        for shadow in self.load_plan.shadows:
            connection.execute(
                """INSERT INTO file_shadows(
                  shadowed_layer,shadowed_path,by_layer,reason,replacement_path
                ) VALUES (?,?,?,?,?)""",
                (
                    shadow.shadowed.layer_ordinal,
                    shadow.shadowed.relative_path,
                    shadow.by_layer_ordinal,
                    shadow.reason,
                    shadow.replacement_path,
                ),
            )

        parse_errors: list[dict[str, Any]] = []
        identity_warnings: list[str] = []
        by_identity: dict[tuple[str, str], list[int]] = {}
        definition_rows: dict[int, dict[str, Any]] = {}
        ast_digest = hashlib.sha256()
        node_ids = count(1)
        # The later event files are much larger than most entries in common.
        # Weight bytes and a fixed per-file cost for parsing and writing.
        work_total = sum(file.size + 4096 for file in self.load_plan.files)
        work_done = 0
        started = time.monotonic()
        for i, (file, nodes, error) in enumerate(parsed):
            eta = round((time.monotonic() - started) * (work_total - work_done) / work_done) if work_done else None
            self._report("building", i, eta)
            work_done += file.size + 4096
            if error is not None:
                parse_errors.append(
                    {
                        "layer_ordinal": file.layer_ordinal,
                        "relative_path": file.relative_path,
                        "sha256": file.sha256,
                        "error": error,
                    }
                )
                connection.execute(
                    """INSERT INTO parse_errors(
                      layer_ordinal,relative_path,sha256,error
                    ) VALUES (?,?,?,?)""",
                    (file.layer_ordinal, file.relative_path, file.sha256, error),
                )
                continue
            family = _family(file.relative_path)
            variables = tuple(node for node in nodes if node.key and node.key.startswith("@"))
            self._variables.extend((file, node) for node in variables)
            file_id = file_ids[(file.layer_ordinal, file.relative_path)]
            inline = family == "inline_scripts"
            if inline:
                self._file_nodes[file.relative_path] = file, nodes
            if self.cache_key and (inline or variables):
                connection.execute("INSERT INTO file_ast VALUES(?,?)",
                                   (file_id, nodes_to_json(nodes if inline else variables)))
            for ordinal, node in enumerate(nodes):
                if not node.key or node.key.startswith("@") or node.children is None:
                    continue
                ast_json = nodes_to_json((node,))
                ast_sha = hashlib.sha256(ast_json.encode("utf-8")).hexdigest()
                body = _flat_text((node,))
                definition_key, identity_error = _definition_identity(
                    node, family, ordinal, file.relative_path
                )
                if identity_error is not None:
                    identity_warnings.append(
                        f"Unresolved definition identity in {file.relative_path} "
                        f"line {node.line}: {identity_error}"
                    )
                ast_digest.update(file.relative_path.encode("utf-8"))
                ast_digest.update(ast_sha.encode("ascii"))
                cursor = connection.execute(
                    """INSERT INTO definitions(
                      family,key,definition_type,file_id,node_ordinal,ast_json,body_text,
                      ast_sha256,effective,override_certainty
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        family,
                        definition_key,
                        str(node.key),
                        file_id,
                        ordinal,
                        ast_json,
                        body,
                        ast_sha,
                        1,
                        "identity_unresolved"
                        if identity_error is not None
                        else "winner",
                    ),
                )
                definition_id = int(cursor.lastrowid)
                definition_rows[definition_id] = {
                    "family": family,
                    "key": definition_key,
                    "layer": file.layer_ordinal,
                    "path": file.relative_path,
                    "ordinal": ordinal,
                    "ast_sha": ast_sha,
                }
                if identity_error is None:
                    by_identity.setdefault((family, definition_key), []).append(
                        definition_id
                    )
                _insert_nodes(
                    connection,
                    definition_id,
                    (node,),
                    node_ids=node_ids,
                    root_component=definition_key,
                )
                connection.execute(
                    "INSERT INTO definitions_fts(rowid,key,family,body_text,source_path) "
                    "VALUES (?,?,?,?,?)",
                    (
                        definition_id,
                        definition_key,
                        family,
                        body,
                        file.relative_path,
                    ),
                )

        self._report("indexing", len(self.load_plan.files))
        # Build secondary trees after bulk inserts. The indexes and row identities
        # are identical to those used by the query path.
        for statement in (
            "CREATE INDEX definitions_key ON definitions(family, key, effective)",
            "CREATE INDEX definitions_file ON definitions(file_id)",
            "CREATE INDEX nodes_key ON nodes(key, value)",
            "CREATE INDEX nodes_value ON nodes(value) WHERE value IS NOT NULL",
            "CREATE INDEX nodes_path ON nodes(path)",
        ):
            connection.execute(statement)
        for (family, key), ids in by_identity.items():
            if len(ids) == 1:
                continue
            ids.sort(
                key=lambda definition_id: (
                    definition_rows[definition_id]["layer"],
                    definition_rows[definition_id]["path"],
                    definition_rows[definition_id]["ordinal"],
                )
            )
            winner = ids[-1]
            winner_row = definition_rows[winner]
            same_layer_other_file = any(
                definition_rows[item]["path"] != winner_row["path"]
                for item in ids[:-1]
                if definition_rows[item]["layer"] == winner_row["layer"]
            )
            certainty = (
                "lexical_within_layer_uncertain"
                if same_layer_other_file
                else "load_order"
            )
            connection.execute(
                "UPDATE definitions SET effective=0, override_certainty=? "
                "WHERE family=? AND key=? AND definition_id<>?",
                (certainty, family, key, winner),
            )
            connection.execute(
                "UPDATE definitions SET effective=1, override_certainty='winner' "
                "WHERE definition_id=?",
                (winner,),
            )
            for shadowed in ids[:-1]:
                connection.execute(
                    """INSERT INTO overrides(
                      winner_id,shadowed_id,family,key,reason,certainty
                    ) VALUES (?,?,?,?,?,?)""",
                    (
                        winner,
                        shadowed,
                        family,
                        key,
                        "later_load_order_or_lexical_file",
                        certainty,
                    ),
                )

        self._fingerprint = self.load_plan.fingerprint
        self._ast_fingerprint = ast_digest.hexdigest()
        self._parse_errors = tuple(parse_errors)
        self._warnings = tuple(
            {
                *self.load_plan.warnings,
                *identity_warnings,
                *(
                    [
                        (
                            "Definition key collisions within one layer use lexical file "
                            "order because the engine file enumeration is not available."
                        )
                    ]
                    if any(
                        row[0] == "lexical_within_layer_uncertain"
                        for row in connection.execute(
                            "SELECT DISTINCT override_certainty FROM definitions"
                        )
                    )
                    else ()
                ),
                *(
                    [
                        "One or more files failed parsing; their rules are explicitly absent."
                    ]
                    if parse_errors
                    else ()
                ),
            }
        )
        _insert_meta(connection, "schema_version", SCHEMA_VERSION)
        _insert_meta(connection, "package_fingerprint", self._fingerprint)
        _insert_meta(connection, "ast_fingerprint", self._ast_fingerprint)
        _insert_meta(connection, "game_version", self.load_plan.game_version)
        _insert_meta(connection, "order_source", self.load_plan.order_source)
        _insert_meta(connection, "parser_identity", self.parser_identity)
        _insert_meta(connection, "definition_policy", DEFINITION_POLICY)
        _insert_meta(
            connection,
            "indexed_at",
            datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        )
        if self.cache_key:
            if self._cache_key(parser, self._cache_executable) != self.cache_key:
                raise SourceChangedError("Game executable, checksum manifest or parser changed during rule indexing")
            _insert_meta(connection, "cache_key", self.cache_key)
            _insert_meta(connection, "warnings", self._warnings)
            if self.portable_identity:
                _insert_meta(connection, "portable_identity", self.portable_identity)
        self._report("writing", len(self.load_plan.files))
        connection.commit()
        if self._temporary is not None:
            connection.close()
            assert self._database_path is not None
            if self.cache_key:
                self._publish_cached()
                self._open_cached()
                return
            os.replace(self._temporary, self._database_path)
            self._temporary = None
            self._connection = sqlite3.connect(
                str(self._database_path), check_same_thread=False, timeout=30
            )
            self._connection.row_factory = sqlite3.Row

    def close(self) -> None:
        with self._lock:
            connection = getattr(self, "_connection", None)
            if connection is not None:
                connection.close()
                self._connection = None
                self._decode_definition.cache_clear()
                self._lookup.cache_clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def parse_errors_for_families(self, *families: str) -> tuple[dict[str, Any], ...]:
        """Failures that can hide declarations in these engine file namespaces."""
        return tuple(row for row in self._parse_errors
                     if not row.get("relative_path") or _family(row["relative_path"]) in families)

    @cached_property
    def package(self) -> RulePackage:
        connection = self._connection
        counts = connection.execute(
            "SELECT COUNT(*) total, SUM(effective) effective FROM definitions"
        ).fetchone()
        total = int(counts["total"] or 0)
        effective = int(counts["effective"] or 0)
        return RulePackage(
            fingerprint=self._fingerprint,
            ast_fingerprint=self._ast_fingerprint,
            game_version=self.load_plan.game_version,
            order_source=self.load_plan.order_source,
            parser_identity=self.parser_identity,
            indexed_at=str(
                connection.execute(
                    "SELECT value FROM meta WHERE key='indexed_at'"
                ).fetchone()[0]
            ).strip('"'),
            definitions=total,
            effective_definitions=effective,
            shadowed_definitions=total - effective,
            files=len(self.load_plan.files),
            parse_errors=self._parse_errors,
            warnings=self._warnings,
            status="degraded" if self._parse_errors else "ready",
        )

    def _source(self, row: sqlite3.Row) -> SourceRef:
        # Definition rows are joined with file/layer columns by callers.
        file = self._files[str(row["relative_path"])]
        return SourceRef(
            layer_ordinal=int(row["layer_ordinal"]),
            layer_name=file.layer_name,
            relative_path=str(row["relative_path"]),
            absolute_path=str(file.absolute_path),
            sha256=str(row["sha256"]),
            line=int(row["line"] or 0),
            column=int(row["column"] or 0),
            end_line=int(row["end_line"] or row["line"] or 0),
            end_column=int(row["end_column"] or row["column"] or 0),
        )

    @staticmethod
    def _definition_select() -> str:
        return """
          SELECT d.*, f.layer_ordinal, f.layer_name, f.relative_path,
                 f.absolute_path, f.sha256
          FROM definitions d JOIN files f ON f.file_id=d.file_id
        """

    def lookup(
        self,
        key: str,
        *,
        family: str | None = None,
        include_shadowed: bool = False,
    ) -> tuple[DefinitionView, ...]:
        with self._lock:
            return self._lookup(key, family, include_shadowed)

    def _lookup_uncached(self, key, family, include_shadowed):
        clauses = ["d.key=?"]
        params: list[Any] = [key]
        if family is not None:
            clauses.append("d.family=?")
            params.append(family)
        if not include_shadowed:
            clauses.append("d.effective=1")
        sql = self._definition_select() + " WHERE " + " AND ".join(clauses)
        rows = self._connection.execute(
            sql + " ORDER BY f.layer_ordinal, f.relative_path, d.node_ordinal",
            params,
        ).fetchall()
        return tuple(self._definition_view(row) for row in rows)

    def _definition_view(self, row: sqlite3.Row) -> DefinitionView:
        ast = self._decode_definition(str(row["ast_json"]))
        root = ast[0]
        shadowed = tuple(
            int(item[0])
            for item in self._connection.execute(
                "SELECT shadowed_id FROM overrides WHERE winner_id=? ORDER BY shadowed_id",
                (row["definition_id"],),
            )
        )
        return DefinitionView(
            definition_id=int(row["definition_id"]),
            family=str(row["family"]),
            key=str(row["key"]),
            definition_type=str(row["definition_type"]),
            source=self._source(
                {
                    **dict(row),
                    "line": root.line,
                    "column": root.column,
                    "end_line": root.end_line,
                    "end_column": root.end_column,
                }
            ),
            ast_sha256=str(row["ast_sha256"]),
            effective=bool(row["effective"]),
            shadowed_by=shadowed,
            override_certainty=str(row["override_certainty"]),
        )

    @cached_property
    def _variables_by_name(self):
        declarations = defaultdict(list)
        for file, node in self._variables:
            declarations[node.key].append((file, node))
        return declarations

    def variable_declarations(self, source: SourceRef, name: str):
        """Exact file-local declarations, otherwise the configured global layer.

        Multiple same-layer declarations remain ambiguous. The caller resolves
        literals only; this method does not execute script expressions.
        """
        declarations = self._variables_by_name.get(name, ())
        local = tuple((file, node) for file, node in declarations
                      if file.layer_ordinal == source.layer_ordinal
                      and file.relative_path == source.relative_path)
        if local:
            return local
        global_rows = tuple((file, node) for file, node in declarations
                            if _family(file.relative_path) == "scripted_variables")
        if not global_rows:
            return ()
        layer = max(file.layer_ordinal for file, _ in global_rows)
        return tuple(row for row in global_rows if row[0].layer_ordinal == layer)

    def inline_nodes(self, script: str):
        """Immutable AST from the existing effective-file load plan, not a second loader."""
        if not isinstance(script, str) or any(x in script for x in ("..", "\\", "$", "@")):
            return None
        return self._file_nodes.get(f"common/inline_scripts/{script}.txt")

    def definition_nodes(self, definition_id: int) -> tuple[Node, ...]:
        with self._lock:
            row = self._connection.execute(
                "SELECT ast_json FROM definitions WHERE definition_id=?",
                (definition_id,),
            ).fetchone()
        if row is None:
            raise KeyError(f"Unknown definition id: {definition_id}")
        return self._decode_definition(str(row[0]))

    def catalog(self, *, family=None, prefix="", after=None, limit=16):
        """Seek through the active families or the keys of one family."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        column = "family" if family is None else "key"
        clauses = ["effective=1", f"{column}>?"]
        params = [after or ""]
        if prefix:
            clauses.append(f"substr({column}, 1, length(?))=?")
            params.extend((prefix, prefix))
        if family is not None:
            clauses.append("family=?")
            params.append(family)
        with self._lock:
            rows = self._connection.execute(
                f"SELECT {column}, COUNT(DISTINCT key) FROM definitions WHERE "
                + " AND ".join(clauses) + f" GROUP BY {column} ORDER BY {column} LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        cursor = rows[limit - 1][0] if len(rows) > limit else None
        if family is None:
            return {"families": dict(rows[:limit]), "next": cursor}
        return {"family": family, "keys": [r[0] for r in rows[:limit]], "next": cursor}

    def references(self, *, field=None, value=None, family=None, after=0, limit=8):
        """Match exact script tokens, including values inside unnamed lists."""
        if not field and not value:
            raise ValueError("Supply a field or a value")
        if not 1 <= limit <= 32:
            raise ValueError("limit must be between 1 and 32")
        clauses = ["n.node_id>?", "n.parent_id IS NOT NULL", "d.effective=1"]
        params = [after]
        for column, token in (("n.key", field), ("n.value", value), ("d.family", family)):
            if token is not None:
                clauses.append(f"{column}=?")
                params.append(token)
        with self._lock:
            rows = self._connection.execute(
                "SELECT n.node_id,d.family,d.key,n.path,n.operator,n.value,n.line "
                "FROM nodes n JOIN definitions d ON d.definition_id=n.definition_id WHERE "
                + " AND ".join(clauses) + " ORDER BY n.node_id LIMIT ?",
                (*params, limit + 1),
            ).fetchall()
        return {
            "matches": [dict(row) for row in rows[:limit]],
            "next": rows[limit - 1]["node_id"] if len(rows) > limit else None,
        }

    def effective_roots(self, family: str) -> tuple[tuple[SourceRef, Node], ...]:
        """Parsed roots of effective definitions in one family, with their sources."""
        with self._lock:
            rows = self._connection.execute(
                self._definition_select() + " WHERE d.family=? AND d.effective=1 ORDER BY d.key",
                (family,),
            ).fetchall()
        roots = []
        for row in rows:
            root = nodes_from_json(str(row["ast_json"]))[0]
            source = self._source({**dict(row), "line": root.line, "column": root.column,
                                   "end_line": root.end_line, "end_column": root.end_column})
            roots.append((source, root))
        return tuple(roots)

    def conditions(
        self, key: str, *, family: str | None = None
    ) -> tuple[ConditionView, ...]:
        definitions = self.lookup(key, family=family)
        if len(definitions) != 1:
            return ()
        nodes = self.definition_nodes(definitions[0].definition_id)
        return condition_sections(nodes[0]) if nodes else ()

    def query_nodes(
        self,
        *,
        key: str | None = None,
        definition_key: str | None = None,
        family: str | None = None,
        value: str | None = None,
        operator: str | None = None,
        path_contains: str | None = None,
        limit: int = 100,
        include_shadowed: bool = False,
    ) -> tuple[NodeMatch, ...]:
        if not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        clauses: list[str] = []
        params: list[Any] = []
        for column, value_item in (
            ("n.key", key),
            ("d.key", definition_key),
            ("d.family", family),
            ("n.value", value),
            ("n.operator", operator),
        ):
            if value_item is not None:
                clauses.append(f"{column}=?")
                params.append(value_item)
        if path_contains is not None:
            clauses.append("n.path LIKE ?")
            params.append("%" + path_contains.replace("%", "\\%") + "%")
        if not include_shadowed:
            clauses.append("d.effective=1")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = (
            "SELECT d.definition_id,d.family,d.key,d.ast_sha256,d.effective,"
            "f.layer_ordinal,f.layer_name,f.relative_path,f.absolute_path,f.sha256,"
            "n.path AS node_path,n.key AS node_key,n.operator AS node_operator,"
            "n.value AS node_value,n.line AS node_line,n.column AS node_column "
            "FROM definitions d JOIN files f ON f.file_id=d.file_id "
            "JOIN nodes n ON n.definition_id=d.definition_id"
            + where
            + " ORDER BY f.layer_ordinal, f.relative_path, d.node_ordinal, n.node_id LIMIT ?"
        )
        with self._lock:
            rows = self._connection.execute(sql, (*params, limit)).fetchall()
        results: list[NodeMatch] = []
        for row in rows:
            source = self._source(
                {
                    **dict(row),
                    "line": row["node_line"],
                    "column": row["node_column"],
                    "end_line": row["node_line"],
                    "end_column": row["node_column"],
                }
            )
            results.append(
                NodeMatch(
                    role="effective" if row["effective"] else "shadowed",
                    definition_id=int(row["definition_id"]),
                    family=str(row["family"]),
                    definition_key=str(row["key"]),
                    path=str(row["node_path"]),
                    key=row["node_key"],
                    operator=str(row["node_operator"]),
                    value=row["node_value"],
                    line=int(row["node_line"]),
                    column=int(row["node_column"]),
                    source=source,
                )
            )
        return tuple(results)

    @staticmethod
    def _fts_query(text: str) -> str:
        tokens = re.findall(r"[\w.-]+", text, flags=re.UNICODE)
        if not tokens:
            raise ValueError("search text has no indexable tokens")
        return " OR ".join(
            '"' + token.replace('"', '""') + '"*' for token in tokens[:32]
        )

    def search(
        self, text: str, *, family: str | None = None, limit: int = 20
    ) -> tuple[SearchHit, ...]:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        query = self._fts_query(text)
        clauses = ["definitions_fts MATCH ?", "d.effective=1"]
        params: list[Any] = [query]
        if family is not None:
            clauses.append("d.family=?")
            params.append(family)
        selected = self._definition_select().replace(
            "FROM definitions d",
            ",bm25(definitions_fts, 8.0, 1.5, 1.0, 1.0) AS rank FROM definitions d",
            1,
        )
        sql = (
            selected
            + " JOIN definitions_fts ON definitions_fts.rowid=d.definition_id "
            + " WHERE "
            + " AND ".join(clauses)
            + " ORDER BY CASE WHEN d.key=? THEN 0 ELSE 1 END, "
            + "bm25(definitions_fts, 8.0, 1.5, 1.0, 1.0), d.family, d.key LIMIT ?"
        )
        with self._lock:
            rows = self._connection.execute(sql, (*params, text, limit)).fetchall()
        hits: list[SearchHit] = []
        lowered = tuple(token.lower() for token in re.findall(r"\w+", text))
        for row in rows:
            body = str(row["body_text"])
            positions = [body.lower().find(token) for token in lowered]
            valid = [position for position in positions if position >= 0]
            start = max(0, min(valid) - 80) if valid else 0
            snippet = body[start : start + 280]
            hits.append(
                SearchHit(
                    definition_id=int(row["definition_id"]),
                    family=str(row["family"]),
                    key=str(row["key"]),
                    score=round(float(row["rank"]), 6),
                    snippet=snippet,
                    source=self._source(
                        {
                            **dict(row),
                            "line": 0,
                            "column": 0,
                            "end_line": 0,
                            "end_column": 0,
                        }
                    ),
                )
            )
        return tuple(hits)

    def source_excerpt(
        self,
        key: str,
        *,
        family: str | None = None,
        context_lines: int = 0,
    ) -> dict[str, Any]:
        definitions = self.lookup(key, family=family)
        if len(definitions) != 1:
            raise KeyError(
                f"Expected one effective definition for {key!r}; found {len(definitions)}"
            )
        definition = definitions[0]
        with self._lock:
            row = self._connection.execute(
                "SELECT ast_json FROM definitions WHERE definition_id=?",
                (definition.definition_id,),
            ).fetchone()
        assert row is not None
        path = Path(definition.source.absolute_path)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != definition.source.sha256:
            raise SourceChangedError(f"Indexed source changed: {path}")
        lines = raw.decode("utf-8-sig").splitlines()
        root = self._decode_definition(str(row["ast_json"]))[0]
        start = max(0, int(root.line) - 1 - max(0, context_lines))
        end = min(
            len(lines),
            int(root.end_line or root.line) + max(0, context_lines),
        )
        return {
            "key": definition.key,
            "family": definition.family,
            "source": definition.source.as_dict(),
            "text": "\n".join(lines[start:end]),
            "start_line": start + 1,
            "end_line": end,
            "ast": root.to_dict(),
            "stale": False,
        }

    def overrides(
        self, key: str | None = None, *, family: str | None = None
    ) -> tuple[dict[str, Any], ...]:
        clauses: list[str] = ["d.effective=1"]
        params: list[Any] = []
        if key is not None:
            clauses.append("d.key=?")
            params.append(key)
        if family is not None:
            clauses.append("d.family=?")
            params.append(family)
        rows = self._connection.execute(
            """
            SELECT o.family,o.key,o.reason,o.certainty,o.winner_id,o.shadowed_id,
                   wf.relative_path winner_path,sf.relative_path shadowed_path,
                   wf.sha256 winner_sha256,sf.sha256 shadowed_sha256,
                   wf.layer_ordinal winner_ordinal,sf.layer_ordinal shadowed_ordinal
            FROM overrides o
            JOIN definitions d ON d.definition_id=o.winner_id
            JOIN files wf ON wf.file_id=(SELECT file_id FROM definitions WHERE definition_id=o.winner_id)
            JOIN files sf ON sf.file_id=(SELECT file_id FROM definitions WHERE definition_id=o.shadowed_id)
            WHERE """
            + " AND ".join(clauses)
            + " ORDER BY o.family,o.key,o.shadowed_id",
            params,
        ).fetchall()
        output = []
        for row in rows:
            record = dict(row)
            record["winner_layer"] = self.load_plan.layers[record.pop("winner_ordinal")].name
            record["shadowed_layer"] = self.load_plan.layers[record.pop("shadowed_ordinal")].name
            output.append(record)
        return tuple(output)
