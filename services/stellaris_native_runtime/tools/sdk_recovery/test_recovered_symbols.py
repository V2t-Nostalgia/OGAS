"""A recovered name map does not relax the actual ELF identity or code ranges."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from linux_elf import recovered_symbols


def fixture(path):
    value = {"schema": "ogas.recovered_symbol_map.v1", "sha256": "a" * 64,
             "build_id": "b" * 40,
             "symbols": [{"raw": "verified_function", "rva": 0x1010, "size": 16,
                          "type": "STT_FUNC", "evidence": {"kind": "whole_function"}}]}
    path.write_text(json.dumps(value))
    return value


def load(path, **kw):
    return recovered_symbols(path, image_sha256=kw.get("sha", "a" * 64),
                             build_id=kw.get("build", "b" * 40), ranges=[(0x1000, 256, 5), (0x2000, 256, 6)])


def test_exact_map_keeps_evidence(tmp_path):
    path = tmp_path / "map.json"
    value = fixture(path)
    assert load(path) == value["symbols"]


@pytest.mark.parametrize("change", [{"sha": "c" * 64}, {"build": "c" * 40}])
def test_cross_build_map_rejected(tmp_path, change):
    path = tmp_path / "map.json"
    fixture(path)
    with pytest.raises(ValueError, match="exact ELF identity"):
        load(path, **change)


@pytest.mark.parametrize("change", [{"rva": 0x2000}, {"rva": 0x10ff}, {"size": -1}, {"evidence": {}}])
def test_invalid_code_binding_rejected(tmp_path, change):
    path = tmp_path / "map.json"
    value = fixture(path)
    value["symbols"][0].update(change)
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        load(path)
