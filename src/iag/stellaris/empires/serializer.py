"""Stellaris 4.5.4 ``user_empire_designs_v3.4.txt`` and ``settings.txt`` writers.

The layout reproduces the files the T-015 Headless experiments wrote by hand
and that 4.5.4 loaded without parse errors (``e1b``, ``e2b``): tab indentation,
``CPersistentName`` blocks with ``literal=yes`` and the ruler name nested in
``SLeaderName.full_names``. Without ``full_names`` the ruler name stays empty
and the engine silently skips the AI design (T-015 ``e1``/``e2``).
"""

from __future__ import annotations

from collections.abc import Iterable

from .models import ConfiguredCampaignSpec, ConfiguredEmpireSpec, GalaxySetupSpec

USER_EMPIRE_DESIGNS_FILENAME = "user_empire_designs_v3.4.txt"


def _q(value: str) -> str:
    if any(ord(ch) < 32 or ch in '"\\{}\x7f' for ch in value):
        raise ValueError(f"Cannot write {value!r} as a Clausewitz string")
    return f'"{value}"'


def _name(field: str, value: str, indent: str) -> list[str]:
    return [f"{indent}{field}=", f"{indent}{{", f"{indent}\tkey={_q(value)}",
            f"{indent}\tliteral=yes", f"{indent}}}"]


def _texture(field: str, category: str, file: str) -> list[str]:
    return ["\t\t" + field + "=", "\t\t{", f"\t\t\tcategory={_q(category)}",
            f"\t\t\tfile={_q(file)}", "\t\t}"]


def serialize_empire_design(spec: ConfiguredEmpireSpec) -> str:
    species, flag, ruler = spec.species, spec.empire_flag, spec.ruler
    lines = [f"{_q(spec.key)}=", "{", f"\tkey={_q(spec.key)}"]
    lines += _name("ship_prefix", spec.ship_prefix, "\t")
    lines += ["\tspecies=", "\t{", f"\t\tclass={_q(species.species_class)}",
              f"\t\tportrait={_q(species.portrait)}"]
    lines += _name("species_name", species.name, "\t\t")
    lines += _name("species_plural", species.plural, "\t\t")
    lines += _name("species_adjective", species.adjective, "\t\t")
    lines += [f"\t\tname_list={_q(species.name_list)}", f"\t\tgender={species.gender}"]
    lines += [f"\t\ttrait={_q(trait)}" for trait in species.traits]
    lines += ["\t}"]
    lines += _name("name", spec.name, "\t")
    lines += _name("adjective", spec.adjective, "\t")
    lines += [f"\tauthority={_q(spec.authority)}", f"\tgovernment={_q(spec.government)}"]
    lines += _name("planet_name", spec.planet_name, "\t")
    lines += [f"\tplanet_class={_q(spec.planet_class)}"]
    lines += _name("system_name", spec.system_name, "\t")
    lines += [f"\tinitializer={_q(spec.initializer)}",
              f"\tgraphical_culture={_q(spec.graphical_culture)}",
              f"\tcity_graphical_culture={_q(spec.city_graphical_culture)}",
              "\tempire_flag=", "\t{"]
    lines += _texture("icon", flag.icon.category, flag.icon.file)
    lines += _texture("background", flag.background.category, flag.background.file)
    lines += ["\t\tcolors=", "\t\t{", *(f"\t\t\t{_q(c)}" for c in flag.colors), "\t\t}", "\t}"]
    lines += ["\truler=", "\t{", f"\t\tgender={ruler.gender}", "\t\tname=", "\t\t{",
              "\t\t\tfull_names=", "\t\t\t{", f"\t\t\t\tkey={_q(ruler.name)}",
              "\t\t\t\tliteral=yes", "\t\t\t}", "\t\t}",
              f"\t\tportrait={_q(ruler.portrait)}", f"\t\ttexture={ruler.texture}",
              f"\t\tevolution_mask={ruler.evolution_mask}",
              f"\t\tattachment={ruler.attachment}", f"\t\tclothes={ruler.clothes}",
              f"\t\ttrait={_q(ruler.trait)}", f"\t\tleader_class={_q(ruler.leader_class)}",
              "\t}"]
    lines += ["\tspawn_as_fallen=no", "\tignore_portrait_duplication=no",
              f"\troom={_q(spec.room)}", "\tspawn_enabled=always"]
    lines += [f"\tethic={_q(ethic)}" for ethic in spec.ethics]
    lines += ["\tcivics=", "\t{", *(f"\t\t{_q(c)}" for c in spec.civics), "\t}",
              f"\torigin={_q(spec.origin)}", "}"]
    return "\n".join(lines) + "\n"


def serialize_user_empire_designs(
    source: ConfiguredCampaignSpec | Iterable[ConfiguredEmpireSpec],
) -> str:
    empires = tuple(source.empires if isinstance(source, ConfiguredCampaignSpec) else source)
    if not empires:
        raise ValueError("Cannot write an empty design file")
    return "".join(serialize_empire_design(empire) for empire in empires)


def serialize_headless_settings(galaxy: GalaxySetupSpec) -> str:
    """Minimal Headless ``settings.txt``; same lines as ``headless_experiment``."""
    return (
        'language="l_english"\n'
        "autosave=0\n"
        "graphics={size={x=800 y=600} fullScreen=no borderless=no renderer=2 "
        "vsync=no multi_sampling=0}\n"
        f"galaxy_config_sp={{template={_q(galaxy.template)} shape={_q(galaxy.shape)} "
        f"num_empires={galaxy.num_empires} "
        f"num_advanced_empires={galaxy.num_advanced_empires} "
        f"num_fallen_empires={galaxy.num_fallen_empires} "
        f"num_marauder_empires={galaxy.num_marauder_empires}}}\n"
    )
