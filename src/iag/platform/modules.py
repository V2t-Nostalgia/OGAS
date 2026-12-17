"""Verified optional-module installation; activation occurs only at next startup."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from .store import PlatformStore

MODULE_ENTRYPOINTS = {"galaxy_meeting": "ogas_galaxy_meeting"}
MAX_DOWNLOAD = 64 * 1024 * 1024
MAX_EXPANDED = 256 * 1024 * 1024


class ModuleManager:
    def __init__(self, root: Path, store: PlatformStore):
        self.root, self.store = root, store
        self.root.mkdir(parents=True, exist_ok=True)
        self.loaded: dict[str, dict] = {}
        self.errors: dict[str, str] = {}

    def status(self) -> dict:
        return {
            "modules": [
                {
                    "module_id": key,
                    **(self.store.get("modules", key, {}) or self._built_in(entrypoint)),
                    "loaded": key in self.loaded,
                    "error": self.errors.get(key),
                }
                for key, entrypoint in MODULE_ENTRYPOINTS.items()
            ]
        }

    @staticmethod
    def _built_in(entrypoint: str) -> dict:
        """A module that ships inside this release is installed and on, at the release's version."""
        if importlib.util.find_spec(entrypoint) is None:
            return {}
        return {"version": importlib.import_module(entrypoint).__version__, "enabled": True}

    def install(self, module_id: str, url: str, sha256: str) -> dict:
        if module_id not in MODULE_ENTRYPOINTS:
            raise ValueError("Unknown OGAS module.")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
            raise ValueError("A release SHA-256 is required.")
        parsed = urllib.parse.urlparse(url)
        local_file = parsed.scheme == "file" and parsed.netloc in {"", "localhost"}
        if (
            not local_file
            and parsed.scheme != "https"
            and not (
                parsed.scheme == "http"
                and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            )
        ):
            raise ValueError("Choose a local module archive or an HTTPS release URL.")
        with tempfile.TemporaryDirectory(
            prefix="ogas-module-", dir=self.root
        ) as scratch:
            archive = Path(scratch) / "download.zip"
            digest = hashlib.sha256()
            size = 0
            with (
                urllib.request.urlopen(url, timeout=30) as response,
                archive.open("wb") as output,
            ):
                final = urllib.parse.urlparse(response.geturl())
                if (
                    not (local_file and final.scheme == "file")
                    and final.scheme != "https"
                    and not (
                        final.scheme == "http"
                        and final.hostname in {"127.0.0.1", "localhost", "::1"}
                    )
                ):
                    raise ValueError("Module redirect must retain HTTPS.")
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_DOWNLOAD:
                        raise ValueError("Module exceeds the download limit.")
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != sha256.lower():
                raise ValueError("Module checksum mismatch.")
            stage = Path(scratch) / "stage"
            stage.mkdir()
            with zipfile.ZipFile(archive) as package:
                expanded = 0
                for entry in package.infolist():
                    path = PurePosixPath(entry.filename.replace("\\", "/"))
                    if (
                        path.is_absolute()
                        or ".." in path.parts
                        or any(":" in p for p in path.parts)
                    ):
                        raise ValueError("Invalid module archive path.")
                    if (entry.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("Module symlinks are not supported.")
                    expanded += entry.file_size
                    if expanded > MAX_EXPANDED:
                        raise ValueError("Module exceeds the expanded size limit.")
                    destination = stage.joinpath(*path.parts)
                    if entry.is_dir():
                        destination.mkdir(parents=True, exist_ok=True)
                    else:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        with (
                            package.open(entry) as source,
                            destination.open("wb") as output,
                        ):
                            shutil.copyfileobj(source, output)
            manifest = json.loads((stage / "module.json").read_text(encoding="utf-8"))
            if (
                manifest.get("module_id") != module_id
                or manifest.get("api_version") != 1
            ):
                raise ValueError("Incompatible module identity or API.")
            if manifest.get("entrypoint") != MODULE_ENTRYPOINTS[module_id]:
                raise ValueError("Unexpected module entrypoint.")
            version = str(manifest["version"])
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", version):
                raise ValueError("Invalid module version.")
            target = self.root / module_id / (version + "-" + sha256[:12].lower())
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                stage.rename(target)
            record = {
                "version": version,
                "path": str(target),
                "sha256": sha256.lower(),
                "enabled": True,
                "restart_required": True,
                "files": {
                    str(p.relative_to(target)).replace("\\", "/"): hashlib.sha256(
                        p.read_bytes()
                    ).hexdigest()
                    for p in target.rglob("*")
                    if p.is_file()
                },
            }
            self.store.put("modules", module_id, record)
            return record

    def enable(self, module_id: str, enabled: bool) -> dict:
        if module_id not in MODULE_ENTRYPOINTS:
            raise ValueError("Unknown OGAS module.")
        record = self.store.get("modules", module_id) or self._built_in(MODULE_ENTRYPOINTS[module_id])
        if not record:
            raise ValueError("Download this module before enabling it.")
        record.update(enabled=enabled, restart_required=True)
        self.store.put("modules", module_id, record)
        return record

    def activate(self) -> None:
        for module_id, entrypoint in MODULE_ENTRYPOINTS.items():
            record = self.store.get("modules", module_id, {})
            if not record.get("enabled") or "path" not in record:  # a built-in module is already importable
                continue
            try:
                path = Path(record["path"]).resolve()
                if not path.is_relative_to(self.root.resolve()):
                    raise ValueError(
                        "Module path is outside the managed module directory."
                    )
                manifest = json.loads(
                    (path / "module.json").read_text(encoding="utf-8")
                )
                if (
                    manifest.get("module_id") != module_id
                    or manifest.get("entrypoint") != entrypoint
                ):
                    raise ValueError("Installed module identity mismatch.")
                for name, digest in record.get("files", {}).items():
                    installed = (path / name).resolve()
                    if (
                        not installed.is_relative_to(path)
                        or hashlib.sha256(installed.read_bytes()).hexdigest() != digest
                    ):
                        raise ValueError(
                            "Installed module contents changed; reinstall the verified archive."
                        )
                sys.path.insert(0, str(path))
                importlib.invalidate_caches()
                importlib.import_module(entrypoint)
                self.loaded[module_id] = manifest
                record["restart_required"] = False
                self.store.put("modules", module_id, record)
            except Exception as error:  # noqa: BLE001 - optional module must not abort startup
                self.errors[module_id] = f"{type(error).__name__}: {error}"
                sys.modules.pop(entrypoint, None)
                try:
                    sys.path.remove(str(path))
                except ValueError:
                    pass
