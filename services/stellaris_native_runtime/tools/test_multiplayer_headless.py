import pytest

from build_multiplayer_headless import install_fixture
from headless_guard import patch_headless_guard
from test_headless_guard import source


def fixture_source():
    return source() + '\nstatic int menu_command(const char *verb, char *arg) {\n    return 0;\n}\n'


def test_real_fixture_routes_both_menu_and_in_game_dispatchers():
    result = install_fixture(fixture_source(), '#define MP_TEST 1', '/* verified fixture */')
    assert result.count('if (multiplayer_lab_command(verb,arg)) return 1;') == 1
    assert result.count('if (multiplayer_lab_command(verb,arg)) return;') == 1
    guarded = patch_headless_guard(result, multiplayer_lab=True)
    body = guarded.split('static void view_command_engine(void *gs) {')[1].split('\n}')[0]
    assert body.index('multiplayer_guard_write_denied') < body.index('multiplayer_lab_command(verb,arg)')
    assert 'strncmp(verb, "mp_", 3)' in body


def test_fixture_refuses_unknown_in_game_parser():
    changed = fixture_source().replace('static void view_command(void *gs)', 'static void other(void *gs)')
    with pytest.raises(ValueError, match='dispatcher anchor mismatch'):
        install_fixture(changed, '', '')
