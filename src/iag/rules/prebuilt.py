"""Portable, content-addressed vanilla rules database shipped with an Edition."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import zlib


MANIFEST = "rules-index.json"
ARCHIVE = "rules-index.sqlite3.gz"
SCHEMA = "ogas.rules.prebuilt.v1"
DIGEST = re.compile(r"[0-9a-f]{64}")


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def portable_identity(plan, parser, executable):
    from .store import SCHEMA_VERSION

    if len(plan.layers) != 1:
        return None
    bridge = getattr(parser, "bridge", None)
    parts = {
        "schema": SCHEMA, "database_schema": SCHEMA_VERSION,
        "version": plan.game_version, "game_sha256": file_digest(executable),
        "parser_identity": parser.identity, "parser_sha256": file_digest(bridge) if bridge else None,
        "files": [(file.relative_path, file.sha256, file.size) for file in plan.files],
    }
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def read_bundle(directory):
    directory = Path(directory)
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA
            or any(not isinstance(manifest.get(key), str) or not DIGEST.fullmatch(manifest[key])
                   for key in ("input_sha256", "game_sha256", "archive_sha256", "database_sha256"))
            or any(type(manifest.get(key)) is not int or manifest[key] <= 0
                   for key in ("archive_bytes", "database_bytes"))):
        raise ValueError("Invalid prebuilt rules manifest")
    return directory, manifest


def matching_bundle(root, identity, executable):
    from .store import SCHEMA_VERSION

    if not root.is_dir():
        return
    game_sha256 = file_digest(executable)
    directories = (root,) if (root / MANIFEST).is_file() else sorted(p for p in root.iterdir() if p.is_dir())
    for directory in directories:
        try:
            bundle = read_bundle(directory)
        except (OSError, ValueError):
            continue
        manifest = bundle[1]
        if (manifest["input_sha256"] == identity and manifest["game_sha256"] == game_sha256
                and manifest.get("database_schema") == SCHEMA_VERSION):
            yield bundle


def unpack_bundle(bundle, destination):
    directory, manifest = bundle
    archive = directory / ARCHIVE
    if archive.stat().st_size != manifest["archive_bytes"] or file_digest(archive) != manifest["archive_sha256"]:
        raise ValueError("Prebuilt rule archive checksum differs")
    digest = hashlib.sha256()
    size = 0
    try:
        with gzip.open(archive, "rb") as source, Path(destination).open("wb") as output:
            while block := source.read(1024 * 1024):
                size += len(block)
                if size > manifest["database_bytes"]:
                    raise ValueError("Prebuilt rules exceed the declared size")
                digest.update(block)
                output.write(block)
    except zlib.error as error:
        raise ValueError("Invalid compression in prebuilt rules") from error
    if size != manifest["database_bytes"] or digest.hexdigest() != manifest["database_sha256"]:
        raise ValueError("Prebuilt rule database checksum differs")


def write_bundle(index, output, *, expected_game_sha256):
    """Seal an already built vanilla index and return Edition manifest entries."""
    from .store import SCHEMA_VERSION

    output = Path(output)
    database = index._database_path
    if not index.portable_identity or not database or file_digest(index._cache_executable) != expected_game_sha256:
        raise ValueError("A vanilla index for the exact Edition executable is required")
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output, prefix="rules-release-") as temp:
        staged = Path(temp)
        archive = staged / ARCHIVE
        with database.open("rb") as source, archive.open("wb") as compressed:
            with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, compresslevel=6, mtime=0) as sink:
                shutil.copyfileobj(source, sink, 1024 * 1024)
        manifest = {
            "schema": SCHEMA, "database_schema": SCHEMA_VERSION,
            "input_sha256": index.portable_identity, "game_sha256": expected_game_sha256,
            "archive_bytes": archive.stat().st_size, "archive_sha256": file_digest(archive),
            "database_bytes": database.stat().st_size, "database_sha256": file_digest(database),
        }
        (staged / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        entries = verify_bundle(staged, expected_game_sha256=expected_game_sha256, scratch=staged)
        for name in (ARCHIVE, MANIFEST):
            os.replace(staged / name, output / name)
    return entries


def verify_bundle(directory, *, expected_game_sha256, scratch):
    """Release-time hash, SQLite integrity and schema check, using explicit scratch space."""
    from .store import SCHEMA_VERSION

    directory, manifest = read_bundle(directory)
    if manifest["game_sha256"] != expected_game_sha256 or manifest.get("database_schema") != SCHEMA_VERSION:
        raise ValueError("Prebuilt rules do not match this Edition or index schema")
    with TemporaryDirectory(dir=scratch, prefix="verify-rules-") as temp:
        database = Path(temp) / "rules.sqlite3"
        unpack_bundle((directory, manifest), database)
        connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            metadata = {key: json.loads(value) for key, value in connection.execute("SELECT key,value FROM meta")}
            if (metadata.get("portable_identity") != manifest["input_sha256"]
                    or metadata.get("schema_version") != SCHEMA_VERSION
                    or connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]):
                raise ValueError("Prebuilt rules failed SQLite validation")
        finally:
            connection.close()
    return [{"role": role, "path": name, "sha256": file_digest(directory / name), "source": "release build"}
            for role, name in (("rules_index_manifest", MANIFEST), ("rules_index", ARCHIVE))]


def build_bundle(*, game_root, game_version, game_executable, parser, output, scratch, expected_game_sha256):
    """Entry point for build_desktop.py after matching the Edition's real game root."""
    from .service import RuleService

    if file_digest(game_executable) != expected_game_sha256:
        raise ValueError("Installed game executable differs from the requested Edition")
    with RuleService(game_root=game_root, game_version=game_version, parser=parser,
                     read_launcher_order=False, cache_directory=scratch,
                     game_executable=game_executable) as rules:
        return write_bundle(rules._index, output, expected_game_sha256=expected_game_sha256)
