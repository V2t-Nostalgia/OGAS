"""Public v0.6.0 action inventory and the desktop release policy."""
from pathlib import Path
import re

import pytest

from iag.platform import native_editions
from iag.platform.service import PlatformService
from iag.stellaris.execution.product_actions import WINDOWS_462, authorization_catalog


def test_release_inventory_and_event_permission():
    guide = Path(__file__).resolve().parents[4] / "docs/releases/v0.6.0.md"
    actions = re.findall(r"\| `([a-z_0-9]+)` \|$", guide.read_text(encoding="utf-8"), re.M)
    assert len(actions) == len(set(actions)) == 160
    selection = {"desktop_acceptance": native_editions.WINDOWS_462_RELEASE,
                 "profile_id": native_editions.WINDOWS_462_PROFILE, "actions": actions}
    supported = PlatformService._release_desktop_actions(selection)
    assert supported == set(actions)
    catalog = authorization_catalog(supported, [], None, False, build_id=WINDOWS_462,
                                    edition_actions=supported)
    individual = {row["action_type"] for row in catalog["actions"] if row["supported"]}
    assert len(individual) == 159
    assert supported - individual == {"select_event_option"}


def test_release_identity_cannot_be_applied_to_a_different_action_list():
    with pytest.raises(ValueError, match="release manifest"):
        native_editions.supported_actions({"desktop_acceptance": native_editions.WINDOWS_462_RELEASE,
                                           "features": [], "evidence": [], "status": "edition"})
