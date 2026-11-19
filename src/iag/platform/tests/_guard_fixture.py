"""Explicit single-player Native provider for non-Native integration fixtures."""
from unittest.mock import Mock


def install_guard_provider(service):
    value = {"single_player": True, "authorized": True, "authorized_country_ids": [0, 1],
             "multiplayer_guard": {"schema": "ogas.multiplayer_guard.v1",
                 "process_id": 456789, "process_start_ticks": "456789",
                 "installed": True, "sticky_locked": False, "write_allowed": True,
                 "reason": "synthetic_single_player_provider"}}
    service.executor.native_status = Mock(return_value=value)
    return value
