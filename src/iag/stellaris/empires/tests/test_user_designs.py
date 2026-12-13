import pytest

from iag.stellaris.empires.user_designs import UserDesigns


@pytest.fixture
def designs(tmp_path):
    store = UserDesigns(tmp_path)
    source = r'''# spawn_enabled=always }
"first"={
  name={ key="NAME_United" variables={ { key="1" value={ key="星海" literal=yes } } } }
  unknown={ name="Nested" spawn_enabled=no extra={ "}" "{" } }
  bio="She said \"# } spawn_enabled=always\""
  spawn_enabled = yes  # note
}
"second \"portrait\""={ name={ key="Player #2" literal=yes } spawn_enabled="no" }
'''
    store.path.write_bytes(source.replace("\n", "\r\n").encode("utf-8-sig"))
    return store


def test_splice_only_immediate_field_and_restore_original_bytes(designs):
    original = designs.path.read_bytes()
    assert designs.list_designs({"NAME_United": "$1$联盟"}) == [
        {"key": "first", "name": "星海联盟", "spawn_enabled": "yes"},
        {"key": 'second "portrait"', "name": "Player #2", "spawn_enabled": "no"},
    ]
    designs.set_spawn("first", "yes")
    assert not designs.backup.exists()
    designs.set_spawn("first", "always")
    changed = original.replace(b"spawn_enabled = yes", b"spawn_enabled = always")
    assert designs.path.read_bytes() == changed
    designs.set_spawn("first", "yes")
    assert designs.path.read_bytes() == original
    designs.set_spawn('second "portrait"', "always")
    assert designs.path.read_bytes() == original.replace(b'spawn_enabled="no"', b'spawn_enabled="always"')
    assert designs.backup.read_bytes() == original
    designs.restore()
    assert designs.path.read_bytes() == original


@pytest.mark.parametrize("key,value", [("first", "sometimes"), ("missing", "always")])
def test_invalid_edit_never_changes_the_file(designs, key, value):
    original = designs.path.read_bytes()
    with pytest.raises(ValueError):
        designs.set_spawn(key, value)
    assert designs.path.read_bytes() == original
    assert not designs.backup.exists()
