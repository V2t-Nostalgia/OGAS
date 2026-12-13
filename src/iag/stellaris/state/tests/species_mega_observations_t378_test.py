"""Prepared parent tests; no Worker test execution is authorized in T-378.38."""
from copy import deepcopy
from string import Template
from types import SimpleNamespace

import pytest

from iag.rules.parser import Node
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution.species_actions_t378 import RIGHT_FIELDS
from iag.stellaris.state.species_mega_observations_t378 import species_mega_observations
from iag.stellaris.state.species_mega_observations_t378_catalog import indexed_catalog

SPECIES = 0x01000011
FOREIGN = 0x02000011
TEMPLATE = 0x03000012
MEGA = 0x04000013


def saved_index(text):
    # The game's numeric-map writer puts each entry's braces on their own
    # lines. Preserve that layout in this synthetic save fixture too.
    return WorldStateIndex(text.replace("{", "\n{\n").replace("}", "\n}\n"))


def world():
    bundle = " ".join(f'{key}="saved_{key}"' for key in RIGHT_FIELDS)
    saved = Template('''
country={
 0={owned_species_refs={$species} species_templates_ref={$template}
 default_species={$species=$template}
 modules={standard_species_rights_module={
 default={species_index=0 $bundle}
 primary={species_index=$species $bundle last_changed_living_standard="2200.01.01"}
 }}
 }
 7={owned_species_refs={$foreign} species_templates_ref={$foreign}}
}
species_db={
 $species={class="HUM" portrait="human" traits={trait="trait_a" trait="trait_b"}
 secret_scope={country=7 raw_text="never_emit"}}
 $template={class="HUM" portrait="human" traits={trait="trait_c"} base_ref=$species}
 $foreign={class="FOREIGN" portrait="secret" traits={trait="foreign_trait"}}
}
colony={134217729={carrier={type=planet reference=167772161} species_refs={$species}}}
planets={planet={167772161={owner=0 colony=134217729}}}
megastructures={
 $mega={owner=0 type="mega_a" construction_progress=4.5 days_done=7 halted=yes
 upgrade={upgrade_to="mega_b" progress=12.5 days_done=3 secret="never_emit"}
 modules={{} {type="module_a" is_active=yes construction_date="2200.01.01" progress=2}}
 foreign_scope={id=$foreign}
 }
 167772179={owner=7 type="foreign_mega" days_done=999}
}
''').substitute(species=SPECIES, template=TEMPLATE, foreign=FOREIGN, mega=MEGA, bundle=bundle)
    return saved_index(saved)


def project(index=None, catalog=None):
    return species_mega_observations(index or world(), 0, snapshot_id="pinned",
                                     game_date="2201.01.01", catalog=catalog)


def test_full_refs_rights_and_templates_do_not_alias_foreign_generation():
    result = project()
    species = [row for row in result["records"] if row["kind"] == "species"]
    assert {row["identity"] for row in species} == {str(SPECIES), str(TEMPLATE)}
    assert all(row["reference_type"] == "CSpecies" for row in species)
    base = next(row for row in species if row["identity"] == str(SPECIES))
    assert base["details"]["rights"]["citizenship"] == "saved_citizenship"
    assert base["details"]["recorded_last_changes"]["last_changed_living_standard"] == "2200.01.01"
    assert base["details"]["cooldown_expiry"] is None
    assert base["details"]["recorded_preferred_species_id"] == TEMPLATE
    assert base["details"]["owned_colony_scopes"] == [
        {"colony_id": 134217729, "planet_id": 167772161}]
    assert "foreign_trait" not in str(result)
    assert "never_emit" not in str(result) and "secret_scope" not in str(result)
    assert all(row["country_id"] == "0" for row in result["records"])


def test_owned_mega_progress_modules_empty_ordinals_and_no_foreign_state():
    result = project()
    rows = [row for row in result["records"] if row["kind"] == "megastructure"]
    assert len(rows) == 1 and rows[0]["identity"] == str(MEGA)
    assert rows[0]["reference_type"] == "CMegaStructure"
    details = rows[0]["details"]
    assert details["upgrade"]["progress_recorded"] == "12.5"
    assert details["days_done_recorded"] == "7"
    assert details["halted_recorded"] is True
    assert details["modules"][0]["slot_index"] == 0 and details["modules"][0]["type_key"] is None
    assert details["modules"][1]["type_key"] == "module_a"
    assert "foreign_mega" not in str(result) and "foreign_scope" not in str(result)
    assert details["estimated_completion_days"] is None
    assert details["eligible_upgrade_keys"] is None and details["eligible_module_keys"] is None


def test_source_backed_upgrade_relation_is_not_a_current_menu_or_quote():
    source = SimpleNamespace(relative_path="common/megastructures/own.txt",
        sha256="a" * 64, line=1, layer_name="base")
    node = Node("mega_b", children=(
        Node("upgrade_from", children=(Node(None, value="mega_a"),)),
        Node("build_time", value="900"), Node("cost", value="999"),
        Node("possible", children=(Node("secret", value="never_emit"),))))
    class Index:
        def effective_roots(self, family):
            return [(source, node)] if family == "megastructures" else []
    catalog = indexed_catalog(Index())
    before = deepcopy(catalog)
    result = project(catalog=catalog)
    assert catalog == before
    row = next(row for row in result["records"] if row["kind"] == "megastructure")
    link = row["details"]["definition_upgrade_links"][0]
    assert link["target_key"] == "mega_b" and link["provenance"]["sha256"] == "a" * 64
    assert row["details"]["eligible_upgrade_keys"] is None
    assert row["current_engine"]["cost"] is None and row["current_engine"]["time"] is None
    assert "999" not in str(result) and "never_emit" not in str(result)


def test_missing_ability_and_missing_modules_are_unknown_not_zero_or_false():
    result = project()
    assert all(row["current_engine"]["eligibility"] is None for row in result["records"])
    species = next(row for row in result["records"] if row["kind"] == "species")
    ability = species["details"]["modification_ability"]
    assert ability["effective_trait_points"] is None and ability["effective_trait_slots"] is None
    assert ability["selectable_trait_keys"] is None
    minimal = saved_index(f'country={{\n0={{marker=yes}}\n}}\nmegastructures={{\n{MEGA}={{owner=0 type="mega_a"}}\n}}')
    mega = next(row for row in project(minimal)["records"] if row["kind"] == "megastructure")
    assert mega["details"]["modules"] is None
    assert mega["details"]["halted_recorded"] is None
    assert mega["details"]["is_dismantling_recorded"] is None


def test_owner_change_drops_mega_instead_of_reusing_low_slot():
    text = world().text.replace("owner=0 type=\"mega_a\"", "owner=7 type=\"mega_a\"")
    assert not any(row["kind"] == "megastructure" for row in project(WorldStateIndex(text))["records"])


@pytest.mark.parametrize("owner", [True, 7, 0xFFFFFFFF])
def test_missing_or_invalid_actor_rejected(owner):
    with pytest.raises(ValueError):
        species_mega_observations(WorldStateIndex("country={0={}}"), owner,
                                 snapshot_id="pinned", game_date="2201.01.01")
