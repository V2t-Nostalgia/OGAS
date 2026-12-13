"""Test-only Clausewitz parser and a tiny 4.5.4-shaped game tree.

Production pre-validation parses through CWTools; this parser exists so the
validator can be exercised against RuleService without the .NET bridge. The
rule snippets are trimmed copies of the Stellaris 4.5.4 definitions they name.
"""

from __future__ import annotations

import re
from pathlib import Path

from iag.rules.parser import Node, ParseError

_TOKEN = re.compile(r'"([^"]*)"|(>=|<=|!=|[{}=<>])|([^\s{}=<>"#]+)|(#[^\n]*)')
_OPERATORS = ("=", ">", "<", ">=", "<=", "!=")


class FixtureParser:
    identity = "t031-fixture-parser"

    def parse(self, text: str, path: str = "fixture.txt") -> tuple[Node, ...]:
        tokens = [m for m in _TOKEN.finditer(text) if m[4] is None]
        position = 0

        def scalar(match: re.Match) -> str:
            return match[3] if match[3] is not None else match[1]

        def block(top: bool) -> tuple[Node, ...]:
            nonlocal position
            nodes = []
            while position < len(tokens):
                token = tokens[position]
                if token[2] == "}":
                    position += 1
                    if top:
                        raise ParseError(f"{path}: unexpected closing brace")
                    return tuple(nodes)
                if token[2] == "{":
                    position += 1
                    nodes.append(Node(None, children=block(False)))
                    continue
                following = tokens[position + 1] if position + 1 < len(tokens) else None
                if following is not None and following[2] in _OPERATORS:
                    position += 2
                    target = tokens[position]
                    position += 1
                    if target[2] == "{":
                        nodes.append(Node(scalar(token), following[2], children=block(False)))
                    else:
                        nodes.append(Node(scalar(token), following[2], scalar(target),
                                          quoted=target[1] is not None))
                else:
                    nodes.append(Node(None, value=scalar(token), quoted=token[1] is not None))
                    position += 1
            if not top:
                raise ParseError(f"{path}: unclosed block")
            return tuple(nodes)

        return block(True)

    def close(self) -> None:
        pass


FILES = {
    "common/defines/00_defines.txt": """
NGameplay = {
	ETHOS_MAX_POINTS					= 3		# Number of points which you can spend on a country's ethos.
	GOVERNMENT_CIVIC_POINTS_BASE		= 2
}
NSpecies = {
	MIN_ETHIC_POINTS = 3
}
""",
    "common/ethics/00_ethics.txt": """
ethic_fanatic_authoritarian = { cost = 2 category = "col" category_value = 0 }
ethic_authoritarian = { cost = 1 category = "col" category_value = 1 }
ethic_egalitarian = { cost = 1 category = "col" category_value = 3 }
ethic_fanatic_egalitarian = { cost = 2 category = "col" category_value = 4 }
ethic_fanatic_materialist = { cost = 2 category = "mat" }
ethic_materialist = { cost = 1 category = "mat" }
ethic_spiritualist = { cost = 1 category = "mat" }
ethic_fanatic_spiritualist = { cost = 2 category = "mat" }
ethic_xenophile = { cost = 1 category = "xen" }
ethic_xenophobe = { cost = 1 category = "xen" }
ethic_fanatic_xenophobe = { cost = 2 category = "xen" }
ethic_gestalt_consciousness = { cost = 3 category = "hive" }
""",
    "common/governments/authorities/00_authorities.txt": """
auth_democratic = {
	possible = {
		origin = { NOR = { text = origin_legendary_leader_no_gov_change value = origin_legendary_leader_dictatorial value = origin_legendary_leader_imperial } }
		ethics = { NOR = { value = ethic_gestalt_consciousness value = ethic_authoritarian value = ethic_fanatic_authoritarian } }
	}
}
auth_oligarchic = {
	possible = {
		ethics = { NOR = { value = ethic_gestalt_consciousness value = ethic_fanatic_egalitarian value = ethic_fanatic_authoritarian } }
	}
}
auth_imperial = {
	possible = {
		origin = { NOT = { text = origin_legendary_leader_no_gov_change value = origin_legendary_leader_dictatorial } }
		ethics = { NOR = { value = ethic_gestalt_consciousness value = ethic_egalitarian value = ethic_fanatic_egalitarian } }
	}
}
""",
    "common/governments/01_authority_governments.txt": """
gov_representative_democracy = { possible = { is_democratic_authority = yes } }
""",
    "common/governments/03_civic_governments.txt": """
gov_divine_empire = { possible = { is_imperial_authority = yes has_valid_civic = civic_imperial_cult } }
gov_science_directorate = { possible = { is_oligarchic_authority = yes has_valid_civic = civic_technocracy } }
""",
    "common/governments/99_README_GOVERNMENT.txt": "Government types: { unbalanced\n",
    "common/scripted_triggers/00_scripted_triggers.txt": """
is_democratic_authority = { has_authority = auth_democratic }
is_oligarchic_authority = { has_authority = auth_oligarchic }
is_imperial_authority = { has_authority = auth_imperial }
""",
    "common/governments/civics/00_civics.txt": """
civic_imperial_cult = {
	potential = { ethics = { NOT = { value = ethic_gestalt_consciousness } } authority = { NOT = { value = auth_corporate } } }
	possible = {
		authority = { value = auth_imperial }
		ethics = {
			OR = { text = civic_tooltip_authoritarian value = ethic_authoritarian value = ethic_fanatic_authoritarian }
			OR = { text = civic_tooltip_spiritualist value = ethic_spiritualist value = ethic_fanatic_spiritualist }
		}
	}
}
civic_technocracy = {
	possible = {
		ethics = { OR = { text = civic_tooltip_materialist value = ethic_materialist value = ethic_fanatic_materialist } }
		civics = { NOT = { value = civic_shared_burden } }
	}
}
civic_meritocracy = {
	potential = { ethics = { NOT = { value = ethic_gestalt_consciousness } } authority = { NOT = { value = auth_corporate } } }
	possible = { authority = { OR = { text = civic_tooltip_dem_oli value = auth_democratic value = auth_oligarchic } } }
}
civic_aristocratic_elite = {
	possible = {
		ethics = { NOR = { text = civic_tooltip_not_egalitarian value = ethic_egalitarian value = ethic_fanatic_egalitarian } }
		authority = { OR = { text = civic_tooltip_oli_imp value = auth_oligarchic value = auth_imperial } }
		origin = { NOT = { value = origin_unplugged } }
	}
}
civic_beacon_of_liberty = {
	potential = { ethics = { NOT = { value = ethic_gestalt_consciousness } } authority = { NOT = { value = auth_corporate } } }
	possible = {
		authority = { value = auth_democratic }
		ethics = {
			OR = { text = civic_tooltip_egalitarian value = ethic_egalitarian value = ethic_fanatic_egalitarian }
			NOR = { text = civic_tooltip_not_xenophobe value = ethic_xenophobe value = ethic_fanatic_xenophobe }
		}
		civics = { NOT = { value = civic_crusader_spirit } }
	}
}
civic_idealistic_foundation = {
	potential = { ethics = { NOT = { value = ethic_gestalt_consciousness } } authority = { NOT = { value = auth_corporate } } }
	possible = { ethics = { OR = { text = civic_tooltip_egalitarian value = ethic_egalitarian value = ethic_fanatic_egalitarian } } }
}
civic_retired_example = { pickable_at_start = no }
""",
    "common/governments/civics/00_origins.txt": """
origin_default = { is_origin = yes playable = { always = yes } }
origin_mechanists = {
	is_origin = yes
	possible = {
		ethics = { NOT = { value = ethic_gestalt_consciousness } OR = { text = civic_tooltip_materialist value = ethic_materialist value = ethic_fanatic_materialist } }
		civics = { NOT = { value = civic_permanent_employment } }
		species_archetype = { NOT = { value = MACHINE } }
	}
}
origin_galactic_doorstep = { is_origin = yes max_once_global = yes playable = { always = yes } possible = { is_nomadic = no } }
""",
    "common/species_classes/00_species_classes.txt": """
HUM = { archetype = BIOLOGICAL possible = { authority = { NOT = { value = auth_machine_intelligence } } } }
REP = { archetype = BIOLOGICAL }
AVI = { archetype = BIOLOGICAL }
FUN = { archetype = BIOLOGICAL }
MAM = { archetype = BIOLOGICAL }
""",
    "map/setup_scenarios/tiny.txt": """
setup_scenario = {
	name = "tiny"
	num_stars = 200
	num_empires = { min = 0 max = 6 }	#limits player customization
	num_empire_default = 3
}
""",
    "prescripted_countries/00_top_countries.txt": """
humans1_1 = {
	key = "humans1_1"
	name = "NAME_United_Nations_of_Earth"
	initializer = "sol_system_initializer"
	spawn_enabled = no
}
""",
}


def write_game(root: Path) -> Path:
    for relative, text in FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root
