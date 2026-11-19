"""The generic operator must observe the exact current build before submitting."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.stellaris.execution import native_operations
from iag.stellaris.execution.native_sdk import catalog_fingerprint
from iag.stellaris.execution.native_world_layout import LAYOUT_452, LAYOUT_454


@pytest.mark.parametrize('layout', [LAYOUT_452, LAYOUT_454])
def test_operator_uses_current_world_root_and_preserves_date_contract(tmp_path, monkeypatch, layout):
    sdk = {'build_id':layout.build_id}
    context = dict(pid=42, start_ticks='100', world_identity=123, instance_id=321,
        binary_sha256=layout.binary_sha256, sdk_fingerprint=catalog_fingerprint(sdk),
        save_root=str(tmp_path/'saves'), command_log=str(tmp_path/'commands.jsonl'),
        control_lock_path=str(tmp_path/'control.lock'))
    catalog = SimpleNamespace(build_id=layout.build_id, process_id=42, instance_id=321,
        sdk_fingerprint=context['sdk_fingerprint'])
    client = Mock()
    client.describe_recovered_commands.return_value = catalog
    observation = Mock()
    monkeypatch.setattr(native_operations, 'ProcessObservation', observation)
    operator = native_operations.PhaseTwoOperator(client, context, sdk, tmp_path/'operator')
    try:
        settings, actual_sdk = observation.call_args.args
        assert settings.world_global_rva == (0x5733568 if layout is LAYOUT_452 else 0x46167e8)
        assert settings.date_offset == 0xc0
        assert settings.binary_sha256 == layout.binary_sha256
        assert actual_sdk is sdk
    finally:
        operator.close()
    observation.return_value.close.assert_called_once()


def test_mixed_sdk_and_image_rejected_before_io(tmp_path, monkeypatch):
    observation = Mock()
    monkeypatch.setattr(native_operations, 'ProcessObservation', observation)
    client = Mock()
    output = tmp_path/'not-created'
    with pytest.raises(ValueError, match='Unreviewed live-state layout'):
        native_operations.PhaseTwoOperator(client, {'binary_sha256':LAYOUT_452.binary_sha256},
            {'build_id':LAYOUT_454.build_id}, output)
    assert not output.exists()
    observation.assert_not_called()
    client.describe_recovered_commands.assert_not_called()
