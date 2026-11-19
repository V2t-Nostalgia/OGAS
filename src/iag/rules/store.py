"""SQLite-backed structured rule index with source and override provenance."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from .load_order import LoadPlan
from .parser import Node, ParseError, ScriptParser, nodes_from_json, nodes_to_json

SCHEMA_VERSION = "iag.rules.db.v2"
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
        CREATE INDEX definitions_key ON definitions(family, key, effective);
        CREATE INDEX definitions_file ON definitions(file_id);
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
        CREATE INDEX nodes_key ON nodes(key, value);
        CREATE INDEX nodes_path ON nodes(path);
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
    parent_id: int | None = None,
    parent_path: tuple[str, ...] = (),
    root_component: str | None = None,
) -> None:
    for index, node in enumerate(nodes):
        component = (
            root_component if index == 0 and root_component else node.key or "[]"
        )
        path = parent_path + (component,)
        cursor = connection.execute(
            """INSERT INTO nodes(
              definition_id,parent_id,path,key,operator,value,line,column
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (
                definition_id,
                parent_id,
                ".".join(path),
                node.key,
                node.operator,
                node.value,
                node.line,
                node.column,
            ),
        )
        if node.children:
            _insert_nodes(
                connection,
                definition_id,
                node.children,
                parent_id=int(cursor.lastrowid),
                parent_path=path,
            )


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
    ) -> None:
        self.load_plan = load_plan
        self.parser_identity = parser.identity
        self._variables = []
        self._file_nodes = {}
        self._lock = threading.RLock()
        self._database_path = Path(database_path) if database_path is not None else None
        self._temporary: Path | None = None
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
            except sqlite3.Error:
                pass
            raise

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

    def _build(self, parser: ScriptParser) -> None:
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
                    str(layer.root),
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
                    str(file.absolute_path),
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
        for file in self.load_plan.files:
            try:
                text = file.absolute_path.read_text(encoding="utf-8-sig")
                nodes = parser.parse(text, str(file.absolute_path))
            except (OSError, UnicodeError, ParseError) as error:
                parse_errors.append(
                    {
                        "layer_ordinal": file.layer_ordinal,
                        "relative_path": file.relative_path,
                        "sha256": file.sha256,
                        "error": str(error),
                    }
                )
                connection.execute(
                    """INSERT INTO parse_errors(
                      layer_ordinal,relative_path,sha256,error
                    ) VALUES (?,?,?,?)""",
                    (file.layer_ordinal, file.relative_path, file.sha256, str(error)),
                )
                continue
            family = _family(file.relative_path)
            self._file_nodes[file.relative_path] = (file, nodes)
            self._variables.extend(
                (file, node) for node in nodes
                if node.key and node.key.startswith("@")
            )
            file_id = file_ids[(file.layer_ordinal, file.relative_path)]
            for ordinal, node in enumerate(nodes):
                if not node.key or node.key.startswith("@") or node.children is None:
                    continue
                ast_json = nodes_to_json((node,))
                ast_sha = hashlib.sha256(ast_json.encode("utf-8")).hexdigest()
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
                        _flat_text((node,)),
                        ast_sha,
                        1,
                        "identity_unresolved"
                        if identity_error is not None
                        else "winner_unresolved",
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
                    root_component=definition_key,
                )
                connection.execute(
                    "INSERT INTO definitions_fts(rowid,key,family,body_text,source_path) "
                    "VALUES (?,?,?,?,?)",
                    (
                        definition_id,
                        definition_key,
                        family,
                        _flat_text((node,)),
                        file.relative_path,
                    ),
                )

        for (family, key), ids in by_identity.items():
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
        connection.commit()
        if self._temporary is not None:
            connection.close()
            assert self._database_path is not None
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

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def parse_errors_for_families(self, *families: str) -> tuple[dict[str, Any], ...]:
        """Failures that can hide declarations in these engine file namespaces."""
        return tuple(row for row in self._parse_errors
                     if not row.get("relative_path") or _family(row["relative_path"]) in families)

    @property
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
        return SourceRef(
            layer_ordinal=int(row["layer_ordinal"]),
            layer_name=str(row["layer_name"]),
            relative_path=str(row["relative_path"]),
            absolute_path=str(row["absolute_path"]),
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
        clauses = ["d.key=?"]
        params: list[Any] = [key]
        if family is not None:
            clauses.append("d.family=?")
            params.append(family)
        if not include_shadowed:
            clauses.append("d.effective=1")
        sql = self._definition_select() + " WHERE " + " AND ".join(clauses)
        with self._lock:
            rows = self._connection.execute(
                sql + " ORDER BY f.layer_ordinal, f.relative_path, d.node_ordinal",
                params,
            ).fetchall()
            return tuple(self._definition_view(row) for row in rows)

    def _definition_view(self, row: sqlite3.Row) -> DefinitionView:
        ast = nodes_from_json(str(row["ast_json"]))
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

    def variable_declarations(self, source: SourceRef, name: str):
        """Exact file-local declarations, otherwise the configured global layer.

        Multiple same-layer declarations remain ambiguous. The caller resolves
        literals only; this method does not execute script expressions.
        """
        local = tuple((file, node) for file, node in self._variables
                      if node.key == name and file.layer_ordinal == source.layer_ordinal
                      and file.relative_path == source.relative_path)
        if local:
            return local
        global_rows = tuple((file, node) for file, node in self._variables
                            if node.key == name and _family(file.relative_path) == "scripted_variables")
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
        return nodes_from_json(str(row[0]))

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
        root = nodes_from_json(str(row["ast_json"]))[0]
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
                   wl.name winner_layer,sl.name shadowed_layer
            FROM overrides o
            JOIN definitions d ON d.definition_id=o.winner_id
            JOIN files wf ON wf.file_id=(SELECT file_id FROM definitions WHERE definition_id=o.winner_id)
            JOIN files sf ON sf.file_id=(SELECT file_id FROM definitions WHERE definition_id=o.shadowed_id)
            JOIN layers wl ON wl.ordinal=wf.layer_ordinal
            JOIN layers sl ON sl.ordinal=sf.layer_ordinal
            WHERE """
            + " AND ".join(clauses)
            + " ORDER BY o.family,o.key,o.shadowed_id",
            params,
        ).fetchall()
        return tuple(dict(row) for row in rows)
