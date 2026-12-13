"""Campaign fixtures built from the T-015 designs that 4.5.4 Headless spawned."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from iag.stellaris.empires.models import ConfiguredCampaignSpec

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def t015(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"t015_{name}_campaign.json").read_text(encoding="utf-8"))


def designs() -> dict[str, dict[str, Any]]:
    """``alpha``/``beta``/``invalid`` from e1b and ``player`` from e2b."""
    found = {e["spec_id"]: e for e in t015("e1b")["empires"]}
    found["player"] = t015("e2b")["empires"][0]
    return copy.deepcopy(found)


def campaign(*empires: dict[str, Any], player: str | None = "player",
             num_empires: int = 2, **extra: Any) -> ConfiguredCampaignSpec:
    return ConfiguredCampaignSpec.model_validate({
        "campaign_id": "t031_test",
        "player_spec_id": player,
        "galaxy": {"template": "tiny", "shape": "elliptical", "num_empires": num_empires},
        "empires": list(empires),
        **extra,
    })
