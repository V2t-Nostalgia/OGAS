"""Synthetic Stellaris user directory, Steam libraries and Launcher database for tests.

The Launcher schema mirrors the columns OGAS reads from ``launcher-v2.sqlite``
(verified read-only against a real database's ``sqlite_master``; no user content).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

LAUNCHER_SCHEMA = """
CREATE TABLE `mods` (`id` char(36) not null, `pdxId` varchar(255), `steamId` varchar(255),
  `gameRegistryId` text, `name` varchar(255), `displayName` varchar(255), `version` varchar(255),
  `requiredVersion` varchar(255), `dirPath` text, `status` text not null, `source` text not null,
  primary key (`id`));
CREATE TABLE playsets (id char(36) not null, name varchar(255) not null, isActive boolean,
  loadOrder varchar(255), createdOn datetime not null, isRemoved boolean not null default false,
  primary key (id));
CREATE TABLE `playsets_mods` (`playsetId` char(36) not null, `modId` char(36) not null,
  `enabled` boolean default '1', `position` integer,
  foreign key(`playsetId`) references `playsets`(`id`) on delete CASCADE,
  foreign key(`modId`) references `mods`(`id`) on delete CASCADE);
CREATE TABLE `playsets_dlcs` (`playsetId` char(36) not null, `dlcId` text not null,
  `enabled` boolean not null default '0', primary key (`playsetId`, `dlcId`));
"""


def descriptor_text(name: str, *, path: str | None = None, supported: str | None = "4.5.*",
                    remote_file_id: str | None = None, extra: str = "") -> str:
    text = f'version="1.0"\ntags={{\n\t"Gameplay"\n}}\nname="{name}"\n'
    if supported:
        text += f'supported_version="{supported}"\n'
    if path is not None:
        text += f'path="{path}"\n'
    if remote_file_id is not None:
        text += f'remote_file_id="{remote_file_id}"\n'
    return text + extra


@dataclass
class ModWorld:
    root: Path

    def __post_init__(self):
        self.user = self.root / "user"
        (self.user / "mod").mkdir(parents=True)
        self.steam = self.root / "steam"
        self.library2 = self.root / "library2"
        (self.steam / "steamapps").mkdir(parents=True)
        (self.library2 / "steamapps").mkdir(parents=True)
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n'
            '\t\t"apps"\n\t\t{\n\t\t\t"281990"\t\t"1"\n\t\t}\n\t}\n}\n'
            % (str(self.steam).replace("\\", "\\\\"), str(self.library2).replace("\\", "\\\\")),
            encoding="utf-8")

    @property
    def libraries(self) -> tuple[Path, ...]:
        from iag.stellaris.mods import steam_libraries

        return steam_libraries(self.steam)

    def local_mod(self, file_stem: str, name: str, *, supported: str | None = "4.5.*",
                  files: dict[str, str] | None = None) -> Path:
        content = self.user / "mod" / file_stem
        content.mkdir(parents=True)
        (content / "descriptor.mod").write_text(descriptor_text(name, supported=supported), encoding="utf-8")
        for relative, body in (files or {"common/x/x.txt": "x = yes\n"}).items():
            (content / relative).parent.mkdir(parents=True, exist_ok=True)
            (content / relative).write_text(body, encoding="utf-8")
        registry = self.user / "mod" / f"{file_stem}.mod"
        registry.write_text(descriptor_text(name, path=content.as_posix(), supported=supported), encoding="utf-8")
        return registry

    def workshop_mod(self, steam_id: str, name: str, *, library: Path | None = None, registry: bool = True,
                     supported: str | None = "4.5.*") -> Path:
        content = (library or self.steam) / "steamapps" / "workshop" / "content" / "281990" / steam_id
        (content / "common" / "y").mkdir(parents=True)
        (content / "common" / "y" / "y.txt").write_text("y = yes\n", encoding="utf-8")
        (content / "descriptor.mod").write_text(
            descriptor_text(name, supported=supported, remote_file_id=steam_id), encoding="utf-8")
        if registry:
            (self.user / "mod" / f"ugc_{steam_id}.mod").write_text(
                descriptor_text(name, path=content.as_posix(), supported=supported, remote_file_id=steam_id),
                encoding="utf-8")
        return content

    def launcher_db(self, mods: list[tuple], playsets: list[tuple]) -> Path:
        """mods: (uuid, steam_id|None, registry, display, source); playsets: (id, name, active, [(uuid, enabled, pos)])."""
        path = self.user / "launcher-v2.sqlite"
        connection = sqlite3.connect(path)
        connection.executescript(LAUNCHER_SCHEMA)
        for uuid, steam_id, registry, display, source in mods:
            connection.execute(
                "INSERT INTO mods (id, steamId, gameRegistryId, displayName, status, source) VALUES (?,?,?,?,?,?)",
                (uuid, steam_id, registry, display, "ready_to_play", source))
        for playset_id, name, active, entries in playsets:
            connection.execute("INSERT INTO playsets (id, name, isActive, createdOn) VALUES (?,?,?,0)",
                               (playset_id, name, int(active)))
            for uuid, enabled, position in entries:
                connection.execute("INSERT INTO playsets_mods VALUES (?,?,?,?)", (playset_id, uuid, int(enabled), position))
        connection.commit()
        connection.close()
        return path
