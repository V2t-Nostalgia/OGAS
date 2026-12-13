"""Design fingerprints and their comparison against a generated 4.5.4 save.

``CEmpireDesign::key`` is not persisted and country IDs carry generation bits,
so a configured empire is recognised by the fields the engine copies from the
design into the country, founder species, ruler, home planet and starting
system. Save formats below are the ones observed in T-015 ``e1b``/``e2b``.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from iag.stellaris.state.state_index import WorldStateIndex

from .models import ConfiguredEmpireSpec

SlotRole = Literal["player", "ai"]

_TOKEN_RE = re.compile(r'"([^"]*)"|([{}=])|([^\s{}="]+)')
_CLIMATE_PREFERENCE_RE = re.compile(r"^trait_pc_[a-z0-9_]+_preference$")


def design_fingerprint(spec: ConfiguredEmpireSpec, role: SlotRole) -> dict[str, Any]:
    """Every hard identity field, normalised the way the save is compared."""
    species, flag = spec.species, spec.empire_flag
    return {
        "slot_role": role,
        "name": spec.name,
        "adjective": spec.adjective,
        "ship_prefix": spec.ship_prefix,
        "ethics": sorted(spec.ethics),
        "authority": spec.authority,
        "government": spec.government,
        "civics": sorted(spec.civics),
        "origin": spec.origin,
        "species": [species.name, species.plural, species.adjective,
                    species.species_class, species.portrait, species.name_list,
                    sorted(species.traits)],
        "flag": [flag.icon.category, flag.icon.file, flag.background.category,
                 flag.background.file, list(flag.colors)],
        "home": [spec.planet_name, spec.planet_class, spec.system_name, spec.initializer],
        "ruler": [spec.ruler.name, spec.ruler.gender, spec.ruler.leader_class,
                  spec.ruler.trait],
    }


def design_fingerprint_sha256(spec: ConfiguredEmpireSpec, role: SlotRole) -> str:
    encoded = json.dumps(design_fingerprint(spec, role), ensure_ascii=False,
                         sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _parse_block(text: str) -> dict[str, Any]:
    """Parse one save object body; repeated keys become lists."""
    tokens = [(m[1], m[2], m[3]) for m in _TOKEN_RE.finditer(text)]
    position = 0

    def value() -> Any:
        nonlocal position
        quoted, symbol, atom = tokens[position]
        position += 1
        if symbol == "{":
            return block()
        if symbol:
            raise ValueError(f"Unexpected {symbol!r} in save object")
        return quoted if quoted is not None else atom

    def block() -> Any:
        nonlocal position
        keyed: dict[str, Any] = {}
        bare: list[Any] = []
        while position < len(tokens) and tokens[position][1] != "}":
            if position + 1 < len(tokens) and tokens[position + 1][1] == "=":
                quoted, _, atom = tokens[position]
                key = quoted if quoted is not None else atom
                position += 2
                item = value()
                previous = keyed.get(key, _MISSING)
                if previous is _MISSING:
                    keyed[key] = item
                elif isinstance(previous, _Repeated):
                    previous.append(item)
                else:
                    keyed[key] = _Repeated([previous, item])
            else:
                bare.append(value())
        position += 1
        # Objects such as ``color=hsv { ... }`` mix both forms; identity
        # fields are always keyed, so bare values only matter for lists.
        return keyed if keyed or not bare else bare

    tokens.append((None, "}", None))
    parsed = block()
    if position != len(tokens):
        raise ValueError("Unbalanced save object")
    return parsed if isinstance(parsed, dict) else {}


class _Repeated(list):
    """Values of a key that occurs more than once in one object."""


_MISSING = object()


def _strings(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return tuple(value)
    raise ValueError(f"Expected a string list, got {value!r}")


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _literal_name(value: Any) -> str | None:
    """``CPersistentName`` written by a design: ``{ key="..." literal=yes }``."""
    if isinstance(value, dict) and value.get("literal") == "yes":
        return _text(value.get("key"))
    return None


def _reference(value: Any) -> int | None:
    text = value.get("reference") if isinstance(value, dict) else value
    return int(text) if isinstance(text, str) and text.isdigit() else None


@dataclass(frozen=True)
class CountryProfile:
    """Identity-relevant facts of one country in a save (``None`` = absent)."""

    country_id: int
    slot_role: SlotRole
    name: str | None
    adjective: str | None
    ship_prefix: str | None
    ethics: tuple[str, ...]
    authority: str | None
    government: str | None
    civics: tuple[str, ...]
    origin: str | None
    species: tuple[str | None, ...]
    species_traits: tuple[str, ...]
    flag: tuple[str | None, ...]
    flag_colors: tuple[str, ...]
    planet_name: str | None
    planet_class: str | None
    system_name: str | None
    system_initializer: str | None
    ruler: tuple[str | None, ...]
    ruler_traits: tuple[str, ...]
    graphical_culture: str | None
    city_graphical_culture: str | None
    room: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "country_id": self.country_id, "slot_role": self.slot_role,
            "name": self.name, "adjective": self.adjective, "ship_prefix": self.ship_prefix,
            "ethics": list(self.ethics), "authority": self.authority,
            "government": self.government, "civics": list(self.civics),
            "origin": self.origin,
            "species": dict(zip(("name", "plural", "adjective", "class", "portrait",
                                 "name_list"), self.species)) | {"traits": list(self.species_traits)},
            "flag": dict(zip(("icon_category", "icon_file", "background_category",
                              "background_file"), self.flag)) | {"colors": list(self.flag_colors)},
            "home_planet": {"name": self.planet_name, "planet_class": self.planet_class},
            "starting_system": {"name": self.system_name, "initializer": self.system_initializer},
            "ruler": dict(zip(("name", "gender", "class"), self.ruler)) | {"traits": list(self.ruler_traits)},
            "graphical_culture": self.graphical_culture,
            "city_graphical_culture": self.city_graphical_culture, "room": self.room,
        }


def extract_country_profiles(index: WorldStateIndex) -> tuple[tuple[int, ...], tuple[CountryProfile, ...]]:
    """Profiles of every ``type="default"`` country plus the player countries."""
    players = tuple(index.player_countries())
    species_db = index.numeric_map("species_db")
    leaders = index.numeric_map("leaders")
    planets = index.planets()
    systems = index.numeric_map("galactic_object")

    def lookup(table: dict[int, str | None], ref: int | None) -> dict[str, Any]:
        body = table.get(ref) if ref is not None else None
        return _parse_block(body) if body else {}

    profiles = []
    for country_id, body in sorted(index.numeric_map("country").items()):
        if not body:
            continue
        country = _parse_block(body)
        if country.get("type") != "default" and country_id not in players:
            continue
        government = country.get("government") if isinstance(country.get("government"), dict) else {}
        ethos = country.get("ethos") if isinstance(country.get("ethos"), dict) else {}
        species = lookup(species_db, _reference(country.get("founder_species_ref")))
        traits = species.get("traits") if isinstance(species.get("traits"), dict) else {}
        # 4.5.4: country.capital is a colony ordinal; the founder species'
        # home_planet reference is the planets.planet key (T-015 e1b).
        planet = lookup(planets, _reference(species.get("home_planet")))
        system = lookup(systems, _reference(country.get("starting_system")))
        ruler = lookup(leaders, _reference(country.get("ruler")))
        ruler_name = ruler.get("name") if isinstance(ruler.get("name"), dict) else {}
        flag = country.get("flag") if isinstance(country.get("flag"), dict) else {}
        icon = flag.get("icon") if isinstance(flag.get("icon"), dict) else {}
        background = flag.get("background") if isinstance(flag.get("background"), dict) else {}
        profiles.append(CountryProfile(
            country_id=country_id,
            slot_role="player" if country_id in players else "ai",
            name=_literal_name(country.get("name")),
            adjective=_literal_name(country.get("adjective")),
            ship_prefix=_literal_name(country.get("ship_prefix")),
            ethics=_strings(ethos.get("ethics")),
            authority=_text(government.get("authority")),
            government=_text(government.get("type")),
            civics=_strings(government.get("civics")),
            origin=_text(government.get("origin")),
            species=(_literal_name(species.get("name")), _literal_name(species.get("plural")),
                     _literal_name(species.get("adjective")), _text(species.get("class")),
                     _text(species.get("portrait")), _text(species.get("name_list"))),
            species_traits=_strings(traits.get("trait")),
            flag=(_text(icon.get("category")), _text(icon.get("file")),
                  _text(background.get("category")), _text(background.get("file"))),
            flag_colors=_strings(flag.get("colors")),
            planet_name=_literal_name(planet.get("name")),
            planet_class=_text(planet.get("planet_class")),
            system_name=_literal_name(system.get("name")),
            system_initializer=_text(system.get("initializer")),
            ruler=(_literal_name(ruler_name.get("full_names")), _text(ruler.get("gender")),
                   _text(ruler.get("class"))),
            ruler_traits=_strings(ruler.get("traits")),
            graphical_culture=_text(country.get("graphical_culture")),
            city_graphical_culture=_text(country.get("city_graphical_culture")),
            room=_text(country.get("room")),
        ))
    return players, tuple(profiles)


@dataclass(frozen=True)
class Drift:
    """A difference R-T-015 ruling 5 classifies as matched-with-drift."""

    code: str
    configured: Any
    observed: Any

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "configured": self.configured, "observed": self.observed}


def compare(spec: ConfiguredEmpireSpec, role: SlotRole,
            country: CountryProfile) -> tuple[tuple[str, ...], tuple[Drift, ...]]:
    """Return (hard mismatches, drifts) of one design against one country."""
    mismatches: list[str] = []
    drifts: list[Drift] = []

    def hard(field: str, configured: Any, observed: Any) -> None:
        if configured != observed:
            mismatches.append(f"{field}: configured {configured!r}, observed {observed!r}")

    s, f, r = spec.species, spec.empire_flag, spec.ruler
    hard("slot_role", role, country.slot_role)
    hard("name", spec.name, country.name)
    hard("adjective", spec.adjective, country.adjective)
    hard("ship_prefix", spec.ship_prefix, country.ship_prefix)
    hard("ethics", sorted(spec.ethics), sorted(country.ethics))
    hard("authority", spec.authority, country.authority)
    hard("government", spec.government, country.government)
    hard("civics", sorted(spec.civics), sorted(country.civics))
    hard("origin", spec.origin, country.origin)
    hard("species", (s.name, s.plural, s.adjective, s.species_class, s.portrait, s.name_list),
         country.species)
    observed_traits = [t for t in country.species_traits if t not in s.traits]
    hard("species.traits", sorted(s.traits),
         sorted(t for t in country.species_traits if t in s.traits))
    hard("species.traits.added",
         [], [t for t in observed_traits if not _CLIMATE_PREFERENCE_RE.fullmatch(t)])
    hard("empire_flag", (f.icon.category, f.icon.file, f.background.category, f.background.file),
         country.flag)
    hard("empire_flag.colors", list(f.colors), list(country.flag_colors[:4]))
    hard("empire_flag.colors.padding", [], [c for c in country.flag_colors[4:] if c != "null"])
    hard("planet_name", spec.planet_name, country.planet_name)
    hard("planet_class", spec.planet_class, country.planet_class)
    hard("system_name", spec.system_name, country.system_name)
    if spec.initializer:
        hard("initializer", spec.initializer, country.system_initializer)
    hard("ruler", (r.name, r.gender, r.leader_class), country.ruler)
    if r.trait not in country.ruler_traits:
        mismatches.append(f"ruler.traits: {r.trait!r} missing from {list(country.ruler_traits)!r}")
    if mismatches:
        return tuple(mismatches), ()

    if list(country.ethics) != list(spec.ethics):
        drifts.append(Drift("ethics_reordered", list(spec.ethics), list(country.ethics)))
    if observed_traits:
        drifts.append(Drift("species_climate_preference_added", list(s.traits),
                            list(country.species_traits)))
    if len(country.flag_colors) > 4:
        drifts.append(Drift("flag_colors_padded", list(f.colors), list(country.flag_colors)))
    extra_ruler_traits = [t for t in country.ruler_traits if t != r.trait]
    if extra_ruler_traits:
        drifts.append(Drift("ruler_traits_added", [r.trait], list(country.ruler_traits)))
    for code, configured, observed in (
        ("graphical_culture_fallback", spec.graphical_culture, country.graphical_culture),
        ("city_graphical_culture_fallback", spec.city_graphical_culture,
         country.city_graphical_culture),
        ("room_fallback", spec.room, country.room),
    ):
        if configured != observed:
            drifts.append(Drift(code, configured, observed))
    return (), tuple(drifts)
