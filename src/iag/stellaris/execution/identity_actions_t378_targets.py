"""Literal identity targets. No native addresses, strings-as-pointers or tags."""
from functools import lru_cache
from typing import Annotated
from pydantic import AfterValidator, ConfigDict, Field
from iag.core.contracts import FrozenContract

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
def transport_text(value):
    if "\0" in value or len(value.encode("utf8"))>512:
        raise ValueError("identity text exceeds UTF-8 transport or contains NUL")
    return value


Text = Annotated[str, Field(max_length=512), AfterValidator(transport_text)]
COMMANDS = {
    "rename_fleet":"change_fleet_name_command", "rename_ship":"change_ship_name_command",
    "rename_planet":"change_planet_name_command", "rename_system":"rename_system_command",
    "rename_leader":"change_leader_name_command", "rename_country":"rename_country_command",
    "rename_species":"rename_species_command", "rename_army":"change_army_name_command",
    "rename_sector":"set_sector_name_command", "rename_faction":"change_faction_name_command",
    "rename_ruler_titles":"change_ruler_titles_command",
    "rename_council_titles":"change_council_position_titles_command",
    "rename_waystation_network":"set_waystation_network_name_command",
}
INSPECT_ONLY = {
    "rename_species":"current-player emitter/actor binding without a country field",
    "rename_faction":"current-player emitter/actor binding without a country field",
    "rename_council_titles":"current-player emitter/actor binding without a country field",
    "rename_ruler_titles":"exact country-government ruler/heir title save serializer path",
}
READY_ACTIONS = tuple(a for a in COMMANDS if a not in INSPECT_ONLY)


class IdentityTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

@lru_cache
def target_models(base=IdentityTarget):
    class RenameFleetTargetT378(base):
        fleet_id: Ref
        new_name: Text
    class RenameShipTargetT378(base):
        ship_id: Ref
        new_name: Text
    class RenamePlanetTargetT378(base):
        planet_id: Ref
        new_name: Text
    class RenameSystemTargetT378(base):
        system_id: Ref
        new_name: Text
    class RenameLeaderTargetT378(base):
        leader_id: Ref
        new_name: Text
    class RenameCountryTargetT378(base):
        new_name: Text
    class RenameSpeciesTargetT378(base):
        species_id: Ref
        new_name: Text
        new_plural: Text
        new_adjective: Text
    class RenameArmyTargetT378(base):
        army_id: Ref
        new_name: Text
    class RenameSectorTargetT378(base):
        sector_id: Ref
        new_name: Text
    class RenameFactionTargetT378(base):
        faction_id: Ref
        new_name: Text
    class RenameRulerTitlesTargetT378(base):
        male_title: Text
        female_title: Text
        heir: bool
    class RenameCouncilTitlesTargetT378(base):
        council_position_id: Ref
        male_title: Text
        female_title: Text
    class RenameWaystationNetworkTargetT378(base):
        waystation_network_id: Ref
        new_name: Text
    models=(RenameFleetTargetT378,RenameShipTargetT378,RenamePlanetTargetT378,
            RenameSystemTargetT378,RenameLeaderTargetT378,RenameCountryTargetT378,
            RenameSpeciesTargetT378,RenameArmyTargetT378,RenameSectorTargetT378,
            RenameFactionTargetT378,RenameRulerTitlesTargetT378,RenameCouncilTitlesTargetT378,
            RenameWaystationNetworkTargetT378)
    # A parent SemanticTarget base receives the same strict text validator.
    for model in models:
        model.model_config.update(extra="forbid",strict=True)
    return dict(zip(COMMANDS,models))


def target_data(action,value):
    result=target_models()[action].model_validate(value).model_dump(mode="json")
    for v in result.values():
        if isinstance(v,str):
            transport_text(v)
    return result


def descriptor_rows():
    for action,command in COMMANDS.items():
        label=action.replace("_"," ").capitalize()
        yield {
            "action_type":action,"role":"military" if action in ("rename_fleet","rename_ship","rename_army") else "economy",
            "command":command,"name_en":label,"name_zh":action,
            "description_en":label+" with literal text and the current engine predicate; price unavailable stays unknown.",
            "description_zh":action+"；文字按字面名称处理，由当前引擎判定资格，费用不可求时保持未知。",
            "semantic_model":target_models()[action].__name__,
            "actor_field":"identity.current_player" if action in (
                "rename_species","rename_faction","rename_council_titles") else "country",
            "declared_risk":"state_change",
            **{key:"iag.stellaris.execution.identity_actions_t378:"+method for key,method in (
                ("parameters","parameters"),("candidate_source","candidates"),
                ("binding_builder","bindings"),("effect_basis","basis"),("effect_reader","read_effect"))},
        }
