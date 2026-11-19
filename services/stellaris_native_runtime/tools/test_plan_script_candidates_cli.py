"""The rule compiler must use identity-checked symbols on stripped Linux builds."""
from pathlib import Path
from unittest.mock import patch

import pytest

import plan_script_candidates as cli


@pytest.mark.parametrize('with_map', [False, True])
def test_rule_compiler_passes_explicit_symbol_map_to_exact_elf_loader(tmp_path, with_map):
    sdk = tmp_path/'sdk.json'
    sdk.write_text('{}')
    bridge = tmp_path/'parser.dll'
    bridge.write_bytes(b'test-parser')
    binary, symbols = tmp_path/'stellaris', tmp_path/'symbols.json'
    argv = ['plan_script_candidates', '--sdk', str(sdk), '--elf', str(binary),
            '--parser-bridge', str(bridge), '--game-root', str(tmp_path),
            '--knowledge-only', '--engine-content', str(tmp_path/'content.json'),
            '--output', str(tmp_path/'output')]
    if with_map:
        argv += ['--symbol-map', str(symbols)]
    with patch('sys.argv', argv), patch.object(cli, 'archive_sources'), \
            patch.object(cli, 'ElfImage', side_effect=ValueError('exact_image_identity_rejected')) as load:
        with pytest.raises(ValueError, match='exact_image_identity_rejected'):
            cli.main()
    load.assert_called_once_with(binary, symbols if with_map else None)
    assert not (tmp_path/'output/rule-knowledge.json').exists()
