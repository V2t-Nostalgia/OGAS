"""Offline pre-validation of a configured campaign against the game's own rules.

Rules come from ``iag.rules.RuleService`` (``common/ethics``,
``common/governments``, ``common/species_classes``, ``common/defines``); the two
inputs RuleService does not index (``map/setup_scenarios`` and
``prescripted_countries``) are read from the same load-plan layers with the
same CWTools parser. No rule table is copied into this module.

The engine skips an invalid ``always`` design silently (T-015 ``e1b``), so a
campaign that fails here must not be generated. What cannot be decided offline
is returned in ``unchecked`` and left to post-generation resolution, which
fails the run if a configured empire did not appear.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iag.rules.constraints import Truth, conjunction, disjunction
from iag.rules.parser import Node, ScriptParser
from iag.rules.service import RuleService

from .fingerprint import SlotRole, design_fingerprint_sha256
from .models import ConfiguredCampaignSpec, ConfiguredEmpireSpec

PREVALIDATION_SCHEMA_VERSION = "ogas.configured_campaign_prevalidation.v1"

CHECKED = (
    "structure",
    "ethics_exist_points_and_axis_exclusivity",
    "authority_government_civic_origin_triggers",
    "civic_count",
    "global_unique_origins",
    "nonempty_initializer_uniqueness_including_player",
    "design_key_not_shadowed_by_prescripted",
    "forced_ai_count_within_num_empires_and_template",
    "batch_fingerprint_uniqueness",
)

STATIC_UNCHECKED = (
    ("species_traits", ("Trait existence, points, picks, opposites, species-class "
                        "allowance and origin-forced traits are not evaluated")),
    ("dlc_ownership", ("DLC gates are not evaluated; Headless enables every DLC unless "
                       "HEADLESS_DLCS is set, the desktop game uses the DLCs it reports "
                       "as owned")),
    ("assets", ("Portraits, name lists, flag textures and colours, rooms and graphical "
                "cultures are not checked to exist")),
    ("ruler", "Ruler trait legality for its leader class and origin is not evaluated"),
    ("government_derivation", ("The engine may derive a different government type when "
                               "several are possible; only the configured type's own "
                               "triggers are evaluated")),
    ("other_galaxy_counts", ("Advanced, fallen and marauder empire counts are not "
                             "checked against template maxima")),
)

RULE_DIRECTORIES = ("common/ethics/", "common/governments/", "common/species_classes/",
                   "common/defines/")
_SELECTORS = ("authority", "ethics", "civics", "origin", "species_class",
              "species_archetype", "country_type")
_LOGIC = ("AND", "OR", "NOT", "NOR", "NAND")


class PrevalidationError(ValueError):
    def __init__(self, report: PrevalidationReport) -> None:
        self.report = report
        super().__init__("Configured campaign pre-validation failed: " + "; ".join(
            f"{i.code}[{i.spec_id or '*'}]: {i.message}" for i in report.errors))


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    spec_id: str | None = None
    source: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "spec_id": self.spec_id,
                "source": self.source}


@dataclass(frozen=True)
class PrevalidationReport:
    campaign_id: str
    campaign_sha256: str
    rule_package_fingerprint: str
    load_plan_fingerprint: str
    errors: tuple[Issue, ...]
    unchecked: tuple[Issue, ...]

    @property
    def ok(self) -> bool:
        return not self.errors

    def raise_for_errors(self) -> None:
        if self.errors:
            raise PrevalidationError(self)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": PREVALIDATION_SCHEMA_VERSION,
            "ok": self.ok,
            "campaign_id": self.campaign_id,
            "campaign_sha256": self.campaign_sha256,
            "rule_package_fingerprint": self.rule_package_fingerprint,
            "load_plan_fingerprint": self.load_plan_fingerprint,
            "checked": list(CHECKED),
            "errors": [i.as_dict() for i in self.errors],
            "unchecked": [i.as_dict() for i in self.unchecked],
        }


_COUNTRY_TRIGGERS = {"has_authority": "authority", "has_ethic": "ethics",
                     "has_civic": "civics", "has_valid_civic": "civics",
                     "has_origin": "origin"}


@dataclass
class _Facts:
    """The design facts government triggers may select on."""

    values: dict[str, frozenset[str] | None]
    role: SlotRole
    scripted_trigger: Callable[[str], Node | None]


def _evaluate(nodes: Sequence[Node], facts: _Facts, unknown: list[str],
              combine: Callable[[Any], Truth] = conjunction, depth: int = 0) -> Truth:
    """Three-valued evaluation of a ``potential``/``possible`` block.

    Selector blocks (``ethics = { ... }``), the country-scope triggers in
    ``_COUNTRY_TRIGGERS``, ``is_ai`` and parameterless scripted triggers are
    decided from the design; anything else is UNKNOWN and reported.
    """
    results = []
    for node in nodes:
        if node.key == "text":
            continue
        boolean = node.value in ("yes", "no") and node.children is None
        if node.key == "always" and boolean:
            results.append(Truth.TRUE if node.value == "yes" else Truth.FALSE)
        elif node.key in _SELECTORS and node.children is not None:
            actual = facts.values[node.key]
            if actual is None:
                unknown.append(f"{node.key}(unresolved)")
                results.append(Truth.UNKNOWN)
            else:
                results.append(_values(node.children, actual, node.key, unknown))
        elif node.key in _COUNTRY_TRIGGERS and node.value and node.children is None:
            actual = facts.values[_COUNTRY_TRIGGERS[node.key]] or frozenset()
            results.append(Truth.TRUE if node.value in actual else Truth.FALSE)
        elif node.key == "is_ai" and boolean:
            results.append(Truth.TRUE if (facts.role == "ai") == (node.value == "yes")
                           else Truth.FALSE)
        elif node.key in _LOGIC and node.children is not None:
            results.append(_logic(node.key, node.children, unknown,
                                  lambda children, comb: _evaluate(children, facts, unknown,
                                                                   comb, depth)))
        elif boolean and depth < 8 and (body := facts.scripted_trigger(str(node.key))) is not None:
            truth = _evaluate(body.children or (), facts, unknown, conjunction, depth + 1)
            results.append(truth if node.value == "yes" else truth.negate())
        else:
            unknown.append(str(node.key))
            results.append(Truth.UNKNOWN)
    return combine(results)


def _values(nodes: Sequence[Node], actual: frozenset[str], selector: str,
            unknown: list[str], combine: Callable[[Any], Truth] = conjunction) -> Truth:
    """``ethics = { value = x OR = { ... } NOT = { ... } }`` style value lists."""
    results = []
    for node in nodes:
        if node.key == "text":
            continue
        if node.key == "value" and node.value is not None and node.children is None:
            results.append(Truth.TRUE if node.value in actual else Truth.FALSE)
        elif node.key in _LOGIC and node.children is not None:
            results.append(_logic(node.key, node.children, unknown,
                                  lambda children, comb: _values(children, actual, selector, unknown, comb)))
        else:
            unknown.append(f"{selector}.{node.key}")
            results.append(Truth.UNKNOWN)
    return combine(results)


def _logic(key: str, children: Sequence[Node], unknown: list[str],
           inner: Callable[[Sequence[Node], Callable[[Any], Truth]], Truth]) -> Truth:
    if key == "AND":
        return inner(children, conjunction)
    if key == "OR":
        return inner(children, disjunction)
    if key == "NAND":
        return inner(children, conjunction).negate()
    # Paradox script treats a multi-child NOT like NOR: none may hold.
    return inner(children, disjunction).negate()


def _layer_texts(rule_service: RuleService, directory: str) -> list[tuple[str, Path]]:
    """Effective ``*.txt`` files of a non-indexed directory across load-plan layers."""
    effective: dict[str, Path] = {}
    for layer in sorted(rule_service.load_plan.layers, key=lambda item: item.ordinal):
        if any(directory == p.strip("/") or directory.startswith(p.strip("/") + "/")
               for p in layer.replace_paths):
            effective.clear()
        root = layer.root / directory
        if root.is_dir():
            for path in sorted(root.glob("*.txt")):
                effective[path.name] = path
    return sorted(effective.items())


class _Rules:
    def __init__(self, rule_service: RuleService, parser: ScriptParser) -> None:
        self.service = rule_service
        self.parser = parser

    def definition(self, key: str, family: str, directory: str) -> tuple[Node, str] | None:
        found = self.service.lookup(key, family=family)
        if len(found) != 1 or found[0].source.relative_path.rsplit("/", 1)[0] != directory:
            return None
        (node,) = self.service.definition_nodes(key, family)
        return node, f"{found[0].source.relative_path}:{found[0].source.line}"

    def scripted_trigger(self, key: str) -> Node | None:
        """A parameterless scripted trigger; parameterised ones stay unknown."""
        found = self.definition(key, "scripted_triggers", "common/scripted_triggers")
        if found is None or "$" in json.dumps(found[0].to_dict()):
            return None
        return found[0]

    def define(self, namespace: str, name: str) -> int:
        found = self.definition(namespace, "defines", "common/defines")
        value = found[0].scalar(name) if found else None
        if value is None or not value.lstrip("-").isdigit():
            raise ValueError(f"RuleService has no integer define {namespace}.{name}")
        return int(value)

    def parsed(self, directory: str) -> list[tuple[str, tuple[Node, ...]]]:
        return [(f"{directory}/{name}", self.parser.parse(path.read_text(encoding="utf-8-sig"),
                                                          str(path)))
                for name, path in _layer_texts(self.service, directory)]


def _scenarios(rules: _Rules) -> dict[str, tuple[Node, str]]:
    scenarios: dict[str, tuple[Node, str]] = {}
    for source, nodes in rules.parsed("map/setup_scenarios"):
        for node in nodes:
            if node.key == "setup_scenario" and node.children is not None:
                name = node.scalar("name")
                if name:
                    scenarios[name] = (node, f"{source}:{node.line}")
    return scenarios


def _prescripted(rules: _Rules) -> dict[str, tuple[str, str]]:
    """Prescripted design key -> (initializer, source)."""
    designs: dict[str, tuple[str, str]] = {}
    for source, nodes in rules.parsed("prescripted_countries"):
        for node in nodes:
            if node.children is not None and node.key:
                key = node.scalar("key") or node.key
                designs[key] = (node.scalar("initializer") or "", f"{source}:{node.line}")
    return designs


def _int(node: Node | None, key: str) -> int | None:
    value = node.scalar(key) if node is not None else None
    return int(value) if value is not None and value.lstrip("-").isdigit() else None


@dataclass
class _Collector:
    errors: list[Issue] = field(default_factory=list)
    unchecked: list[Issue] = field(default_factory=list)

    def error(self, code: str, message: str, spec_id: str | None = None,
              source: str | None = None) -> None:
        self.errors.append(Issue(code, message, spec_id, source))

    def note(self, code: str, message: str, spec_id: str | None = None,
             source: str | None = None) -> None:
        self.unchecked.append(Issue(code, message, spec_id, source))


def _check_triggers(out: _Collector, node: Node, label: str, source: str,
                    spec: ConfiguredEmpireSpec, facts: _Facts, role: SlotRole) -> None:
    sections = ["potential", "possible", "playable"] + (["ai_playable"] if role == "ai" else [])
    for section in sections:
        block = node.one(section)
        if block is None or block.children is None:
            continue
        unknown: list[str] = []
        truth = _evaluate(block.children, facts, unknown)
        if truth is Truth.FALSE:
            out.error("trigger_failed", f"{label}.{section} is not satisfied", spec.spec_id, source)
        elif truth is Truth.UNKNOWN:
            out.note("trigger_not_evaluated",
                     f"{label}.{section} depends on {sorted(set(unknown))}", spec.spec_id, source)


def _check_empire(out: _Collector, rules: _Rules, spec: ConfiguredEmpireSpec,
                  role: SlotRole, ethos_points: int, civic_slots: int,
                  unique_origins: dict[str, list[str]]) -> None:
    sid = spec.spec_id
    cost: int | None = 0
    axes: dict[str, list[str]] = {}
    for ethic in spec.ethics:
        found = rules.definition(ethic, "ethics", "common/ethics")
        if found is None:
            out.error("unknown_ethic", f"{ethic!r} is not an ethic", sid)
            continue
        node, _ = found
        value = _int(node, "cost")
        if value is None:
            out.note("ethic_cost_unresolved", f"{ethic!r} has no literal cost", sid)
            cost = None
        elif cost is not None:
            cost += value
        if node.scalar("category"):
            axes.setdefault(node.scalar("category"), []).append(ethic)
    for axis, members in sorted(axes.items()):
        if len(members) > 1:
            out.error("mutually_exclusive_ethics",
                      f"{members} share ethic axis {axis!r}", sid)
    if cost is not None and cost != ethos_points:
        out.error("ethic_points", f"ethics cost {cost}, NGameplay.ETHOS_MAX_POINTS is "
                  f"{ethos_points} and must be spent exactly", sid)

    archetype = None
    species_class = rules.definition(spec.species.species_class, "species_classes",
                                     "common/species_classes")
    if species_class is None:
        out.error("unknown_species_class", f"{spec.species.species_class!r} is not a species class", sid)
    else:
        archetype = species_class[0].scalar("archetype")
    facts = _Facts({
        "authority": frozenset({spec.authority}),
        "ethics": frozenset(spec.ethics),
        "civics": frozenset(spec.civics),
        "origin": frozenset({spec.origin}),
        "species_class": frozenset({spec.species.species_class}),
        "species_archetype": frozenset({archetype}) if archetype else None,
        "country_type": frozenset({"default"}),
    }, role, rules.scripted_trigger)

    if species_class is not None:
        _check_triggers(out, species_class[0], spec.species.species_class, species_class[1],
                        spec, facts, role)

    authority = rules.definition(spec.authority, "governments", "common/governments/authorities")
    if authority is None:
        out.error("unknown_authority", f"{spec.authority!r} is not an authority", sid)
    else:
        _check_triggers(out, authority[0], spec.authority, authority[1], spec, facts, role)

    government = rules.definition(spec.government, "governments", "common/governments")
    if government is None:
        out.error("unknown_government", f"{spec.government!r} is not a government type", sid)
    else:
        _check_triggers(out, government[0], spec.government, government[1], spec, facts, role)

    if len(spec.civics) > civic_slots:
        out.error("civic_count", f"{len(spec.civics)} civics exceed "
                  f"NGameplay.GOVERNMENT_CIVIC_POINTS_BASE ({civic_slots})", sid)
    for civic in spec.civics:
        found = rules.definition(civic, "governments", "common/governments/civics")
        if found is None:
            out.error("unknown_civic", f"{civic!r} is not a civic", sid)
            continue
        node, source = found
        if node.scalar("is_origin") == "yes":
            out.error("origin_as_civic", f"{civic!r} is an origin", sid, source)
        if node.scalar("pickable_at_start") == "no":
            out.error("civic_not_pickable_at_start", f"{civic!r} has pickable_at_start = no",
                      sid, source)
        _check_triggers(out, node, civic, source, spec, facts, role)

    origin = rules.definition(spec.origin, "governments", "common/governments/civics")
    if origin is None or origin[0].scalar("is_origin") != "yes":
        out.error("unknown_origin", f"{spec.origin!r} is not an origin", sid)
    else:
        node, source = origin
        if node.scalar("max_once_global") == "yes":
            unique_origins.setdefault(spec.origin, []).append(sid)
        _check_triggers(out, node, spec.origin, source, spec, facts, role)


def validate_campaign(campaign: ConfiguredCampaignSpec, rule_service: RuleService,
                      parser: ScriptParser) -> PrevalidationReport:
    """Validate offline; ``parser`` must be the CWTools parser RuleService uses."""
    rules = _Rules(rule_service, parser)
    out = _Collector()
    for code, message in STATIC_UNCHECKED:
        out.note(code, message)
    # A rule file that does not parse contributes no definitions, so anything
    # it defines is reported unknown (an error) rather than silently accepted.
    for error in rule_service.package.parse_errors:
        if error["relative_path"].startswith(RULE_DIRECTORIES):
            out.note("rule_file_unparsed", "definitions in this file are unavailable",
                     source=error["relative_path"])
    ethos_points = rules.define("NGameplay", "ETHOS_MAX_POINTS")
    civic_slots = rules.define("NGameplay", "GOVERNMENT_CIVIC_POINTS_BASE")
    prescripted = _prescripted(rules)
    if not prescripted:
        raise ValueError("No prescripted_countries designs found in the load plan")

    unique_origins: dict[str, list[str]] = {}
    initializers: dict[str, list[str]] = {}
    fingerprints: dict[str, list[str]] = {}
    if campaign.player_spec_id is None:
        if campaign.default_player_empire not in prescripted:
            out.error("unknown_default_player_empire",
                      f"{campaign.default_player_empire!r} is not a prescripted design")
        elif prescripted[campaign.default_player_empire][0]:
            initializers.setdefault(prescripted[campaign.default_player_empire][0], []).append(
                f"player:{campaign.default_player_empire}")
    for spec in campaign.empires:
        role = campaign.slot_role(spec.spec_id)
        if spec.key in prescripted:
            out.error("design_key_shadowed", f"design key {spec.key!r} is also a prescripted "
                      "design, which GetDesignByKey finds first", spec.spec_id,
                      prescripted[spec.key][1])
        if spec.initializer:
            initializers.setdefault(spec.initializer, []).append(spec.spec_id)
        fingerprints.setdefault(design_fingerprint_sha256(spec, role), []).append(spec.spec_id)
        _check_empire(out, rules, spec, role, ethos_points, civic_slots, unique_origins)

    for origin, owners in unique_origins.items():
        if len(owners) > 1:
            out.error("duplicate_unique_origin",
                      f"{origin!r} has max_once_global = yes but is used by {owners}")
    for initializer, owners in initializers.items():
        if len(owners) > 1:
            out.error("duplicate_initializer", f"initializer {initializer!r} is used by "
                      f"{owners}; the engine skips every later design that reuses it")
    for digest, owners in fingerprints.items():
        if len(owners) > 1:
            out.error("duplicate_fingerprint", f"{owners} share fingerprint {digest[:16]} and "
                      "could not be told apart in the save")

    galaxy = campaign.galaxy
    forced = len(campaign.ai_empires())
    if forced > galaxy.num_empires:
        out.error("forced_spawn_exceeds_num_empires",
                  f"{forced} forced AI empires but galaxy.num_empires is {galaxy.num_empires}; "
                  "the engine would randomly drop the excess")
    scenario = _scenarios(rules).get(galaxy.template)
    if scenario is None:
        out.error("unknown_galaxy_template", f"{galaxy.template!r} is not a setup scenario")
    else:
        node, source = scenario
        limits = node.one("num_empires")
        low, high = _int(limits, "min"), _int(limits, "max")
        if low is None or high is None:
            raise ValueError(f"{source} has no num_empires min/max")
        if not low <= galaxy.num_empires <= high:
            out.error("num_empires_outside_template",
                      f"galaxy.num_empires {galaxy.num_empires} outside {galaxy.template!r} "
                      f"range {low}..{high}; the engine resets it to the default", source=source)
        shapes = [child.value for child in node.all("supports_shape") if child.value]
        if shapes and galaxy.shape not in shapes:
            out.error("unsupported_galaxy_shape",
                      f"{galaxy.shape!r} not in {shapes}", source=source)

    return PrevalidationReport(
        campaign_id=campaign.campaign_id,
        campaign_sha256=campaign.sha256(),
        rule_package_fingerprint=rule_service.package.fingerprint,
        load_plan_fingerprint=rule_service.load_plan.fingerprint,
        errors=tuple(out.errors),
        unchecked=tuple(out.unchecked),
    )
