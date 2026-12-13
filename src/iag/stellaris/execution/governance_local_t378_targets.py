"""Strict local-governance targets; Native fields and offsets stay private."""
from functools import lru_cache
from typing import Annotated
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]


class LocalTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


COMMANDS = {
    "set_colony_automation": "set_automated_development_command",
    "set_pending_colony_designation": "set_pending_colony_designation_command",
    "create_sector": "create_sector_command",
    "add_planet_to_sector": "add_to_sector_command",
    "remove_planet_from_sector": "remove_from_sector_command",
    "set_sector_auto_expand": "toggle_auto_expand_sector_command",
    "move_sector_capital": "move_sector_capital_command",
    "delete_sector": "delete_sector_command",
    "move_capital": "move_capital_command",
}


@lru_cache
def target_models(base=LocalTarget):
    class SetColonyAutomationTarget(base):
        colony_id: Ref
        enabled: bool

    class SetPendingColonyDesignationTarget(base):
        ship_id: Ref
        designation: Key
        automation: bool

    class CreateSectorTarget(base):
        colony_id: Ref

    class AddPlanetToSectorTarget(base):
        colony_id: Ref
        sector_id: Ref

    class RemovePlanetFromSectorTarget(AddPlanetToSectorTarget):
        pass

    class SetSectorAutoExpandTarget(base):
        sector_id: Ref
        enabled: bool

    class MoveSectorCapitalTarget(AddPlanetToSectorTarget):
        pass

    class DeleteSectorTarget(base):
        sector_id: Ref

    class MoveCapitalTarget(CreateSectorTarget):
        pass

    return dict(zip(COMMANDS, (SetColonyAutomationTarget, SetPendingColonyDesignationTarget,
                              CreateSectorTarget, AddPlanetToSectorTarget, RemovePlanetFromSectorTarget,
                              SetSectorAutoExpandTarget, MoveSectorCapitalTarget, DeleteSectorTarget,
                              MoveCapitalTarget)))


def target_data(action, value):
    return target_models()[action].model_validate(value).model_dump(mode="json")


def descriptor_rows():
    labels = (
        ("设置殖民地自动化", "Set colony automation"),
        ("设置待殖民地规划", "Set pending colony designation"),
        ("创建星区", "Create sector"),
        ("将殖民地所在恒星系加入星区", "Add colony system to sector"),
        ("将殖民地所在恒星系移出星区", "Remove colony system from sector"),
        ("设置星区自动扩张", "Set sector auto expansion"),
        ("迁移星区首府", "Move sector capital"),
        ("删除星区", "Delete sector"),
        ("迁移帝国首都", "Move empire capital"),
    )
    for (action, command), (zh, en) in zip(COMMANDS.items(), labels):
        yield {
            "action_type": action, "role": "economy", "command": command,
            "name_zh": zh, "name_en": en,
            "description_zh": zh+"；使用当前自有对象及引擎资格，费用不可求时保持未知。",
            "description_en": en+" using current owned objects and Native eligibility; unavailable prices stay unknown.",
            "semantic_model": target_models()[action].__name__,
            "actor_field": "object_roles.owned.ship" if action == "set_pending_colony_designation" else "country",
            "declared_risk": "destructive_state_change" if action == "delete_sector" else "state_change",
            **{key: "iag.stellaris.execution.governance_local_t378_actions:"+method
               for key, method in (("parameters", "parameters"), ("candidate_source", "candidates"),
                                   ("binding_builder", "bindings"), ("effect_basis", "basis"),
                                   ("effect_reader", "read_effect"))},
        }
