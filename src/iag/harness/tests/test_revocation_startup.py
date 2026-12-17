"""A diplomacy worker can read a session veto as the first harness starts."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from iag.harness.storage import HarnessStore


def test_revocation_reader_waits_for_schema(tmp_path, monkeypatch):
    path = tmp_path / "harness.sqlite3"
    opened, release, reading = Event(), Event(), Event()
    initialize = HarnessStore._initialize

    def slow_initialize(store):
        store.path.touch()
        opened.set()
        assert release.wait(5)
        initialize(store)

    def read():
        reading.set()
        return HarnessStore.pending_multiplayer_revocation(path, "game")

    monkeypatch.setattr(HarnessStore, "_initialize", slow_initialize)
    with ThreadPoolExecutor(max_workers=2) as workers:
        writer = workers.submit(HarnessStore, path)
        try:
            assert opened.wait(3)
            reader = workers.submit(read)
            assert reading.wait(3)
            assert not reader.done()
        finally:
            release.set()
        writer.result(timeout=3)
        assert reader.result(timeout=3) is None


def test_revocation_reader_keeps_invalid_database_errors(tmp_path):
    path = tmp_path / "harness.sqlite3"
    assert HarnessStore.pending_multiplayer_revocation(path, "game") is None
    assert not path.exists()
    path.touch()
    with pytest.raises(sqlite3.OperationalError):
        HarnessStore.pending_multiplayer_revocation(path, "game")
