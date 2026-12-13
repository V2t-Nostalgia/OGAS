"""Explicit single-player Native provider for non-Native integration fixtures."""
from unittest.mock import Mock


def install_guard_provider(service):
    value = {"single_player": True, "authorized": True, "authorized_country_ids": [0, 1],
             "multiplayer_guard": {"schema": "ogas.multiplayer_guard.v1",
                 "process_id": 456789, "process_start_ticks": "456789",
                 "installed": True, "sticky_locked": False, "write_allowed": True,
                 "reason": "synthetic_single_player_provider"}}
    service.executor.native_status = Mock(return_value=value)
    # Non-launch integration fixtures have no OGAS-launched game process; supply a
    # synthetic confirmed campaign binding so unrelated tests exercise their own target
    # without weakening production's affirmative unverified hold.
    synthetic_binding = {
        "state": "bound",
        "source": "runtime",
        "reason": None,
        "bound": {"campaign": "synthetic_fixture", "campaign_dir": "", "galaxy_uuid": None},
        "actual": {"campaign": "synthetic_fixture", "campaign_dir": "", "save_name": None,
                   "save_path": None, "empire_name": "Synthetic Fixture", "game_date": None,
                   "written_at": None, "galaxy_uuid": None},
    }
    service._update_campaign_binding(synthetic_binding)
    original_refresh = service._refresh_campaign_binding

    def _fixture_refresh(*, saves=None, refresh_runtime=True):
        if service._session_launch is None:
            service._update_campaign_binding(synthetic_binding)
            return synthetic_binding
        return original_refresh(saves=saves, refresh_runtime=refresh_runtime)

    service._refresh_campaign_binding = _fixture_refresh
    return value
