"""Bounded 4.6 candidates from one scoped save and its effective rules.

The result is a set of targets worth validating. Script predicates, dynamic
prices and runtime build eligibility still require Native validation.
"""
from functools import cached_property
from itertools import combinations, permutations

from decimal import Decimal

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.department_actions import (
    DEPARTMENT_ACTIONS, WINDOWS_BREADTH_ACTIONS, WINDOWS_SHIP_ACTIONS, WINDOWS_UPGRADE_ACTIONS,
)
from iag.stellaris.execution.expansion_contracts import EXPANSION_ACTIONS
from iag.stellaris.game_knowledge import NUMERIC_RE, normalized_version, parse_clausewitz, species_habitability_rule, SUPPORTED_46_SAVE_RULE_VERSIONS
from iag.stellaris.state.department_action_facts import (
    active_colonization_order, country_actions, marked_killed, owned_colony_construction_queue, owned_colony_planet,
    owned_department_fleet, owned_ship_design_sources, planet_modifier_keys, record_id, saved_stockpile,
)
from iag.stellaris.state.empire_profiles import owned_arkship_halls
from iag.stellaris.state.fleet_profiles import (
    COLONY_SHIP_CLASS, CONSTRUCTION_SHIP_CLASS, MILITARY_SHIP_CLASS, TRANSPORT_SHIP_CLASS,
    direct_bare_scalar, integer_scalar, integer_values, optional_section, quoted_value,
)
from iag.stellaris.state.ship_profiles import _design_profile
from .inline_facts import expand_definition
from .economic_discovery import PRODUCTION, shortage_resources
from .saved_expansion import SavedExpansionCandidates, orbital_deposit_production, resource_prerequisites
from iag.stellaris.state.expansion_order_facts import system_bodies


LIMIT = 16


def members(node, name):
    return {entry.value for block in node.all(name) for entry in block.children or () if entry.key is None and entry.value}


def number(value):
    return float(value) if value and NUMERIC_RE.fullmatch(value) else None


def static_cost(node, field="cost"):
    blocks = [block for resources in node.all("resources") for block in resources.all(field)]
    if not blocks:
        return None
    total = {}
    for block in blocks:
        for entry in block.children or ():
            amount = number(entry.value)
            if amount is None or entry.key is None or amount < 0:
                return None
            total[entry.key] = total.get(entry.key, 0) + amount
    return total


def decision_marker(node):
    modifiers = [x.scalar("modifier") for effect in node.all("effect") for x in effect.all("add_modifier")]
    return modifiers[0] if len(modifiers) == 1 and modifiers[0] else None


def decision_modifiers(node):
    marker = decision_marker(node)
    if marker:
        return (marker,)
    effect = node.one("effect")
    if effect is None:
        return ()
    conditional, otherwise = effect.one("if"), effect.one("else")
    if conditional is None or otherwise is None or conditional.one("limit") is None:
        return ()
    if conditional.one("limit").scalar("has_force_of_will_dlc") not in {"yes", "no"}:
        return ()
    markers = [branch.one("add_modifier") for branch in (conditional, otherwise)]
    if not all(markers):
        return ()
    return tuple(dict.fromkeys(key for item in markers if (key := item.scalar("modifier"))))


def disabled(node):
    return any(block.scalar("always") == "no" for key in ("potential", "allow", "possible", "valid") for block in node.all(key))


def excludes_ideology(node, ideology_type):
    for potential in node.all("potential"):
        scopes = [*potential.all("owner.ideology")]
        for owner in potential.all("owner"):
            scopes.extend(owner.all("ideology"))
        if any(scope.scalar(f"is_{ideology_type}") == "no" for scope in scopes):
            return True
    return False


class SavedDepartmentRules:
    def __init__(self, index):
        self.index = index

    @cached_property
    def families(self):
        families = ("edicts", "policies", "traditions", "tradition_categories", "decisions", "strategic_resources",
                    "buildings", "ideologies", "megastructures", "megastructure_modules", "starbase_modules")
        return {family: {node.key: (source, node) for source, node in self.index.effective_roots(family)}
                for family in families}

    def bind(self, snapshot, visible, game_root, version):
        return SavedDepartmentCandidates(self, snapshot, visible, game_root, version)

    @cached_property
    def agenda_ethics(self):
        ethics = {"is_" + key: key for key in ("egalitarian", "authoritarian", "materialist", "spiritualist",
                                               "pacifist", "militarist", "xenophobe", "xenophile")}
        result = {}
        for source, node in self.index.effective_roots("council_agendas"):
            if (not source.relative_path.startswith("common/council_agendas/") or node.children is None
                    or not node.key or node.key == "inline_script" or node.key.startswith("@")):
                continue
            # Only mandatory tests, never infer requirements from OR, NOT or AI weights.
            result[node.key] = {ethics[test.key] for allow in node.all("allow")
                                for block in (allow, *allow.all("custom_tooltip"))
                                for test in block.children or () if test.key in ethics and test.value == "yes"}
        return result

    @cached_property
    def agenda_conditions(self):
        return {node.key: tuple(test for block in node.children or ()
                                if block.key in ("allow", "potential") for test in block.children or ())
                for _, node in self.index.effective_roots("council_agendas")}

    def agenda_keys_for(self, index, owner):
        country = dict(parse_clausewitz(index.numeric_map("country")[owner], preserve_anonymous=True))
        raw = dict(country.get("ethos") or ()).get("ethics")
        active = {key.removeprefix("ethic_").removeprefix("fanatic_") for _, key in raw or ()}
        from .constraints import Evaluator, Fact, ObjectRef, Scope, Truth, World
        actor = ObjectRef("CCountry", owner)
        government = dict(country.get("government") or ())
        facts = {field: Fact(frozenset(value for _, value in country.get(field, ())), "country")
                 for field in ("traditions", "ascension_perks")}
        if "tech_status" in country:
            facts["technologies"] = Fact(frozenset(value for field, value in country["tech_status"]
                                                   if field == "technology"), "tech_status")
        if "civics" in government:
            facts["civics"] = Fact(frozenset(value for _, value in government["civics"]), "government")
        evaluator = Evaluator(World({actor: facts}))
        scope = Scope(actor, actor)
        return tuple(key for key, required in self.agenda_ethics.items()
                     if (raw is None or required <= active)
                     and evaluator.evaluate(self.agenda_conditions[key], scope).truth != Truth.FALSE)

    @cached_property
    def situation_ends(self):
        ends = {}
        for _, node in self.index.effective_roots("situations"):
            bounds = [value for stages in node.all("stages") for stage in stages.children or ()
                      if (value := stage.scalar("end"))]
            if bounds and bounds[-1].replace(".", "", 1).isdigit():
                ends[node.key] = float(bounds[-1])
        return ends

    @cached_property
    def situation_approaches(self):
        return {node.key: [key for approach in node.all("approach") if (key := approach.scalar("name"))]
                for _, node in self.index.effective_roots("situations")}

    @cached_property
    def revolt_progress(self):
        """Local thresholds from the active progress script, including literal inline rules."""
        result = {}
        for source, definition in self.index.effective_roots("situations"):
            if "revolt" not in definition.key:
                continue
            rows = []
            for progress in definition.all("monthly_progress"):
                expanded, origins = expand_definition(self.index, progress, source)
                for rule in expanded.all("modifier"):
                    # Only project a single direct target condition, never flatten OR or NOT.
                    tests = [n for n in rule.children if n.key not in {"desc", "add", "subtract"}]
                    if len(tests) != 1 or tests[0].key != "target" or len(tests[0].children or ()) != 1:
                        continue
                    test = tests[0].children[0]
                    if test.key not in {"planet_stability", "planet_garrison_strength", "num_unemployed"}:
                        continue
                    threshold = test.value
                    if threshold and threshold.startswith("@"):
                        file = origins[id(test)][0]
                        declarations = self.index.variable_declarations(file, threshold)
                        if len(declarations) == 1:
                            threshold = declarations[0][1].value
                    for operation in ("add", "subtract"):
                        if amount := rule.scalar(operation):
                            rows.append({"condition": test.key, "operator": test.operator, "threshold": threshold,
                                         "monthly_progress": operation, "amount": amount})
            if rows:
                result[definition.key] = rows
        return result

    @cached_property
    def situation_effects(self):
        """Preserve repeated triggers and conditional upkeep from the loaded rules."""
        def clause(node):
            value = node.value if node.children is None else "{" + " ".join(map(clause, node.children)) + "}"
            return f"{node.key}{node.operator}{value}" if node.key else value

        relevant = {"target_modifier", "triggered_target_modifier", "modifier", "triggered_modifier",
                    "country_modifier", "triggered_country_modifier", "resources"}
        return {node.key: {approach.scalar("name"): [clause(item) for item in approach.children or ()
                           if item.key in relevant] for approach in node.all("approach")}
                for _, node in self.index.effective_roots("situations")}

    @cached_property
    def project_requirements(self):
        result = {}
        for _, node in self.index.effective_roots("special_projects"):
            key = node.scalar("key")
            if not key:
                continue
            requirements = {item.key: item.value for block in node.all("requirements")
                            for item in block.children or () if item.key and item.value}
            result[key] = {"event_scope": node.scalar("event_scope"), "requirements": requirements,
                           "days": node.scalar("days_to_research")}
        return result

    @cached_property
    def orbital_deposits(self):
        return orbital_deposit_production(self.index)

    @cached_property
    def mining_technologies(self):
        return resource_prerequisites(self.index)

    @cached_property
    def policy_options(self):
        result = {}
        for key, (source, root) in self.families["policies"].items():
            expanded, _ = expand_definition(self.index, root, source)
            options = [(option.scalar("name"), option) for option in expanded.all("option")]
            keys = [name for name, _ in options]
            if not expanded.all("inline_script") and all(keys) and len(set(keys)) == len(keys) <= 4097:
                result[key] = dict(options)
        return result

    def policy_option_keys(self, group):
        return tuple(self.policy_options.get(group, ()))

    @cached_property
    def tradition_openers(self):
        return {adoption: tree for tree, (_, node) in self.families["tradition_categories"].items()
                if (adoption := node.scalar("adoption_bonus"))}

    @cached_property
    def market_counter_definitions(self):
        """Saved ordinals for the vanilla resource table in definition-file order."""
        plan = self.index.load_plan
        files = [file for file in plan.files if file.relative_path.startswith("common/strategic_resources/")]
        if (normalized_version(plan.game_version) not in SUPPORTED_46_SAVE_RULE_VERSIONS or len(files) != 1
                or any(layer.descriptor_path is not None for layer in plan.layers)):
            # An effective key-sorted index cannot prove database slot stability across overrides.
            return {}
        definitions = sorted(self.index.effective_roots("strategic_resources"), key=lambda entry: entry[0].line)
        if (not definitions or any(source.relative_path != files[0].relative_path for source, _ in definitions)
                or len({source.line for source, _ in definitions}) != len(definitions)):
            return {}
        return {
            node.key: {
                "resource_counter_ordinal": ordinal, "units_per_lot": int(amount),
                "resource_rule_source": f"{source.relative_path}:{source.line}",
            }
            for ordinal, (source, node) in enumerate(definitions)
            if (amount := number(node.scalar("market_amount"))) is not None and amount > 0
            and amount.is_integer()
        }


class SavedDepartmentCandidates:
    def __init__(self, rules, snapshot, visible, game_root, version):
        self.rules, self.snapshot, self.visible, self.root = rules, snapshot, visible, game_root
        self.actor = visible["country_id"]
        self.same_version = (normalized_version(visible.get("game_version")) == normalized_version(version)
                             and normalized_version(version) in SUPPORTED_46_SAVE_RULE_VERSIONS)

    def order_domain(self, name):
        if hasattr(self.visible, "order_domain"):
            return self.visible.order_domain(name)
        return self.domains.get(name, {})

    @cached_property
    def domains(self):
        return self.visible["domains"]

    @cached_property
    def stock(self):
        return self.order_domain("economy").get("country", {}).get("stockpile", {})

    @cached_property
    def known(self):
        return set(self.order_domain("research").get("known_technologies", []))

    @cached_property
    def government(self):
        return country_actions(self.snapshot.index.numeric_map("country")[self.actor])

    @cached_property
    def ships(self):
        return self.snapshot.ship_profile(owner=self.actor, game_root=self.root)

    @cached_property
    def expansion(self):
        return self.snapshot.expansion_profile(owner=self.actor, game_root=self.root)

    @cached_property
    def extractable_deposits(self):
        requirements = self.rules.mining_technologies
        result = {}
        for key, (station, yields, source) in self.rules.orbital_deposits.items():
            available = {resource: value for resource, value in yields.items()
                         if all(self.known.intersection(group) for group in requirements.get(resource, ()))}
            if available:
                result[key] = station, available, source
        return result

    @cached_property
    def expansion_orders(self):
        return SavedExpansionCandidates(self.snapshot.index, self.actor, {"military": self.order_domain("military")},
                                        lambda: self.extractable_deposits)

    @property
    def fleets(self):
        return self.order_domain("military").get("fleets", [])

    @property
    def planets(self):
        return self.order_domain("economy").get("planets", [])

    def affordable(self, cost):
        return cost is None or all(self.stock.get(resource, 0) >= amount for resource, amount in cost.items())

    def _definitions(self, family):
        for key, (source, node) in self.rules.families[family].items():
            if not disabled(node) and members(node, "prerequisites") <= self.known:
                yield key, node, f"{source.relative_path}:{node.line}"

    def _edict(self):
        preferred = [PRODUCTION[r][0] for r in shortage_resources(self.order_domain("economy"))]
        definitions = self._definitions("edicts")
        if preferred:
            priority = {key: i for i, key in enumerate(preferred)}
            definitions = sorted(definitions, key=lambda row: priority.get(row[0], len(priority)))
        for key, node, source in definitions:
            cost, upkeep = static_cost(node), static_cost(node, "upkeep")
            if key not in self.government["edicts"] and self.affordable(cost):
                yield {"definition_key": key}, {"rule": source, "base_cost": cost, "base_upkeep": upkeep,
                                               "prerequisites": sorted(members(node, "prerequisites"))}

    def _policy(self):
        current_date = game_date_parts(self.visible["game_date"])
        for key, _, source in self._definitions("policies"):
            selected = self.government["policies"].get(key)
            if not selected:
                continue
            changed = game_date_parts(selected["date"])
            if changed and current_date and (changed[0] + 10, *changed[1:]) > current_date:
                continue  # 4.6.0 POLICY_YEARS. Native also checks current political conditions.
            options = self.rules.policy_options.get(key, {})
            if selected["selected"] not in options:
                continue
            for choice, option in options.items():
                if choice != selected["selected"] and not disabled(option):
                    yield self.policy_target(key, choice), {
                        "rule": source, "current": selected,
                        "rule_load_fingerprint": self.rules.index.load_plan.fingerprint}

    def policy_target(self, group, choice):
        if not self.same_version:
            raise ValueError("Policy index requires matching supported 4.6 save and rule versions")
        ordered = self.rules.policy_option_keys(group)
        if choice not in ordered:
            raise ValueError("Policy option is absent from the effective ordered group")
        return {"policy_group_key": group, "policy_option_key": choice, "policy_option_index": ordered.index(choice)}

    def effect_proof(self, action, target):
        """Freeze rule-backed effect inputs with the same rules as candidate enumeration."""
        if action == "survey_system":
            if self.same_version:
                for candidate, evidence in self.expansion_orders.candidates(action):
                    if candidate == target:
                        return {"survey_required_targets": {
                            "country_id": self.actor, "target": dict(target),
                            "planet_ids": evidence["required_planet_ids"],
                            "snapshot_id": self.visible["snapshot_id"],
                            "game_version": self.visible["game_version"],
                            "eligibility_provider": "SavedExpansionCandidates.targets",
                        }}
            return {}
        if action in {"build_mining_station", "build_research_station"}:
            scope = self._station_scope(action, target)
            return {"station_scope": scope, "save_sha256": scope["snapshot_sha256"]}
        if action == "activate_tradition":
            return {"tradition_tree": self.rules.tradition_openers.get(target["definition_key"])}
        if action == "enact_planet_decision":
            definition = self.rules.families["decisions"].get(target["definition_key"])
            if definition:
                markers = decision_modifiers(definition[1])
                if len(markers) == 1:
                    return {"decision_modifier": markers[0]}
                if markers:
                    return {"decision_modifiers": list(markers)}
        if action in ("market_buy_resource", "market_sell_resource"):
            resource = target["resource_key"]
            definition = self.rules.market_counter_definitions.get(resource)
            if definition and resource != "trade":
                return {**definition, "market_currency": "trade", "market_resource_key": resource}
        return {}

    def _station_scope(self, action, target):
        """Freeze the whole system selection, never infer it from later orders."""
        if self.rules.index is None or self.snapshot is None:
            raise ValueError("station_scope_current_rules_or_snapshot_missing")
        identity = self.snapshot.identity
        plan = self.rules.index.load_plan
        if (not self.same_version or normalized_version(plan.game_version) != normalized_version(self.visible["game_version"])
                or self.visible["snapshot_id"] != identity.sha256
                or not game_date_parts(self.visible["game_date"])
                or game_date_parts(quoted_value(self.snapshot.text, "date")) != game_date_parts(self.visible["game_date"])):
            raise ValueError("station_scope_snapshot_or_rules_identity_mismatch")
        if self.rules.index.parse_errors_for_families("deposits"):
            raise ValueError("station_scope_deposit_rules_incomplete")
        station = EXPANSION_ACTIONS[action].station_class
        selection = next((facts for candidate, facts in self.expansion_orders.candidates(action, target=target)
                          if candidate == target), None)
        system_id = target["system_id"]
        system = self.expansion_orders.systems.get(system_id, {})
        if not selection:
            reason = self.expansion_orders.exclusion(action, target)
            raise ValueError(reason or "station_route_not_available")
        if set(system.get("planet_ids", ())) != set(system_bodies(self.snapshot.index, system_id)):
            raise ValueError("station_scope_current_eligible_set_unavailable")
        ownership = [row for row in self.snapshot.index.starbase_identities().values()
                     if row.get("system_id") == system_id and row.get("owner_country_id") == self.actor]
        if not ownership:
            raise ValueError("station_scope_system_ownership_unproven")
        deposits = self.snapshot.index.optional_numeric_map("deposit")
        planets = self.snapshot.index.planets()
        eligible = []
        for point in selection["eligible_planets"]:
            planet_id = point["planet_id"]
            frozen = []
            for deposit_id in integer_values(planets[planet_id], "deposits"):
                raw = deposits.get(deposit_id) or ""
                holder = dict(parse_clausewitz(optional_section(raw, "deposit_holder")))
                key = quoted_value(raw, "type")
                if not key or holder != {"type": "0", "id": str(planet_id)}:
                    raise ValueError("station_scope_deposit_holder_unproven")
                rule = self.rules.orbital_deposits.get(key)
                frozen.append({"deposit_id": deposit_id, "rule_key": key,
                               "deposit_holder": {"type": 0, "id": planet_id},
                               "station_class": rule[0] if rule else None})
            eligible.append({**point, "deposit_holder": {"type": 0, "id": planet_id},
                             "deposits": frozen})
        return {"schema": "station_effect_scope.v1", "snapshot_sha256": identity.sha256,
                "game_date": self.visible["game_date"], "actor_country_id": self.actor,
                **target, "station_class": station, "rule_load_fingerprint": plan.fingerprint,
                "system_ownership": ownership, "eligible_planets": eligible}

    def _tradition(self):
        picked = self.government["traditions"]
        trees = self.government["tradition_categories"]
        choices = {}
        for tree, node, source in self._definitions("tradition_categories"):
            if tree in trees:
                choices.update((key, tree) for key in members(node, "traditions"))
            elif len(trees) < 7 and (key := node.scalar("adoption_bonus")):
                choices[key] = tree
        for key, node, source in self._definitions("traditions"):
            required = {child.value for block in node.all("possible") for child in block.all("has_tradition")}
            if key in choices and key not in picked and required <= picked:
                yield {"definition_key": key}, {
                    "rule": source, "category": choices[key],
                    "operation": "open_tree" if key in self.rules.tradition_openers else "adopt_tradition",
                    "required_traditions": sorted(required), "unity": self.stock.get("unity"),
                    "runtime_checks": ["current_unity_cost", "scripted_tradition_requirements"],
                }

    def _decision(self):
        for key, node, source in self._definitions("decisions"):
            markers = decision_modifiers(node)
            cost = static_cost(node)
            if node.scalar("owned_planets_only") != "yes" or not markers or not self.affordable(cost):
                continue
            for planet in self.planets:
                colony_id = planet.get("colony_id")
                owned = owned_colony_planet(self.snapshot.index, self.actor, colony_id)
                if owned and set(markers).isdisjoint(planet_modifier_keys(owned[1])):
                    effect = {"expected_saved_modifier": markers[0]} if len(markers) == 1 else {
                        "expected_saved_modifiers": list(markers)}
                    yield {"colony_id": planet["colony_id"], "definition_key": key}, {
                        "rule": source, "base_cost": cost, **effect,
                        "planet_id": owned[0], "carrier_type": 0}

    def _market(self, buying, lots):
        stock = saved_stockpile(self.snapshot.index.numeric_map("country")[self.actor])
        if stock is None:
            return
        trade = stock.get("trade", Decimal(0))
        if buying and trade <= 0:
            return
        if hasattr(self.visible, "order_domain"):
            from iag.stellaris.state.empire_profiles import market_profile
            market = market_profile(self.snapshot.index, self.actor)
        else:
            market = self.domains.get("economy", {}).get("market", {})
        fluctuations = market.get("internal_fluctuations") or {}
        action = "market_buy_resource" if buying else "market_sell_resource"
        for key, node, source in self._definitions("strategic_resources"):
            target = {"resource_key": key, "lots": lots}
            proof = self.effect_proof(action, target)
            if not proof or not (number(node.scalar("market_price")) or 0) > 0:
                continue
            amount = proof["units_per_lot"]
            inventory = stock.get(key, Decimal(0))
            stockpile_max_lots = None if buying else min(0x7FFFFFFF, int(max(inventory, 0) // amount))
            if stockpile_max_lots is not None and lots > stockpile_max_lots:
                continue
            yield target, {
                "rule": source, **proof, "saved_stockpile": float(inventory), "currency_stockpile": float(trade),
                "stockpile_max_lots": stockpile_max_lots,
                "stockpile_max_lots_status": "unknown_requires_current_price" if buying else "observed_stockpile_bound",
                "saved_market_fluctuation": fluctuations.get(key),
                "current_price": None, "current_price_status": "unknown_requires_native_quote",
            }

    @cached_property
    def ship_design_sources(self):
        return owned_ship_design_sources(self.snapshot.index, self.actor)

    @cached_property
    def ship_build_designs(self):
        designs = {row["design_id"]: row for row in self.ships["designs"]}
        raw_designs = self.snapshot.index.numeric_map("ship_design")
        # Civilian source designs can be absent from the player's design collection.
        for design_id in self.ship_design_sources.keys() - designs.keys():
            if raw := raw_designs.get(design_id):
                designs[design_id] = _design_profile(design_id, raw)
        return [design for _, design in sorted(designs.items()) if not design["obsolete"]]

    @staticmethod
    def _ship_hull_matches(design, colony):
        sizes = design["ship_sizes"]
        if colony:
            return sizes == ["colonizer"]
        return design["direct_military_construction_supported"] or sizes in (["science"], ["constructor"])

    def _colony_ship_species(self, sources):
        country = self.snapshot.index.numeric_map("country")[self.actor]
        founder = integer_scalar(country, "founder_species_ref")
        species = {founder: "founder_species"} if founder is not None and 0 <= founder < 0xFFFFFFFF else {}
        ships = self.snapshot.index.optional_numeric_map("ships")
        for source in sources:
            source_species = integer_scalar(optional_section(ships[source], "colonization_data"), "species")
            if source_species is not None and 0 <= source_species < 0xFFFFFFFF:
                species.setdefault(source_species, "owned_colony_ship")
        return species

    def _build_ship(self, colony, target=None):
        designs = [design for design in self.ship_build_designs
                   if not design.get("obsolete") and self._ship_hull_matches(design, colony)]
        if colony:
            pending = [item["item_id"] for yard in self.ships["shipyards"]
                       for item in yard.get("queued_items", ()) if item["kind"] == "colony_ship"]
            available = [fleet["fleet_id"] for fleet in self.fleets
                         if fleet.get("ship_class") == COLONY_SHIP_CLASS and not fleet.get("has_current_order")
                         and not fleet.get("disabled_ship_ids")]
            reserved = self.expansion["active_colonization_target_planet_ids"]
            vacant = [p["planet_id"] for p in self.expansion["colonizable_planets"]
                      if p["planet_id"] not in reserved and p.get("meets_habitability_policy")]
            inventory = {"unassigned_fleet_ids": available, "in_production": pending,
                         "in_transit_to": reserved, "vacant_habitable_planets": vacant,
                         "uncovered_count": max(0, len(vacant) - len(pending) - len(available))}
        for yard in self.ships["shipyards"]:
            if not yard["shipyard_module_count"] or yard["queue_disabled_flag"]:
                continue
            for design in designs:
                design_id = design["design_id"]
                sources = self.ship_design_sources.get(design_id, ())
                source = target.get("source_ship") if target is not None else (sources[0] if sources else None)
                if source is not None and source not in sources:
                    continue
                order = {"shipyard_starbase_id": yard["starbase_index"], "design_id": design_id,
                         "queue": yard["build_queue_id"], **({"source_ship": source} if source is not None else {})}
                proof = {"shipyard_queue_id": yard["build_queue_id"], "ship_sizes": design["ship_sizes"],
                         "queued_items": yard["queue_length"], "source": "default_design_implementation",
                         "owned_source_ship_fallback": source}
                if colony:
                    proof["colonization"] = inventory
                    for species_id, provenance in sorted(self._colony_ship_species(sources).items()):
                        yield {**order, "species_id": species_id}, {**proof, "species_source": provenance}
                else:
                    yield {**order, "quantity": 1}, proof

    def _colonize(self):
        # Expansion already joins surveyed, vacant planets to the actor's owned starbases.
        targets = self.expansion["colonizable_planets"]
        busy = set(self.expansion["active_colonization_target_planet_ids"])
        index = self.snapshot.index
        ships = index.optional_numeric_map("ships")
        species = index.numeric_map("species_db")
        habitability = {}
        idle = []
        for fleet in self.fleets:
            if fleet["ship_class"] != COLONY_SHIP_CLASS or not fleet["player_controllable"]:
                continue
            fleet_id = fleet["fleet_id"]
            raw = owned_department_fleet(index, self.actor, fleet_id)
            if not raw:
                continue
            if (ordered := active_colonization_order(raw)) is not None:
                busy.add(ordered)
            from iag.stellaris.state.expansion_order_facts import expansion_fleet_ready
            if expansion_fleet_ready(index, self.actor, fleet):
                idle.append(fleet)
        for fleet in idle:
            if len(fleet["ship_ids"]) != 1:
                continue
            ship = ships.get(fleet["ship_ids"][0]) or ""
            species_id = record_id(direct_bare_scalar(optional_section(ship, "colonization_data"), "species"))
            if not ship or marked_killed(ship) or species_id not in species:
                continue
            traits = tuple(value for key, value in parse_clausewitz(optional_section(species[species_id], "traits"))
                           if key == "trait")
            for planet in targets:
                if planet["planet_id"] in busy:
                    continue
                planet_class = planet["planet_class"]
                lookup = (species_id, planet_class)
                if lookup not in habitability:
                    habitability[lookup] = species_habitability_rule(self.root, traits, planet_class)
                result = habitability[lookup]
                value = result.get("habitability")
                if isinstance(value, (int, float)) and value >= planet["minimum_habitability"]:
                    yield {"colony_ship_fleet_id": fleet["fleet_id"], "target_planet_id": planet["planet_id"]}, {
                        "system_id": planet["system_id"], "system_owner_country_id": self.actor,
                        "surveyed": True, "vacant": True, "habitability": result,
                        "habitability_species_id": species_id,
                        "runtime_checks": ["transit", "current_colonization_eligibility"],
                    }

    def _starbase(self):
        for base in self.expansion["starbases"]:
            queue = base["build_queue"]
            if queue is None:
                continue
            for item in base["operation_candidates"]:
                if item["action"] == "upgrade_starbase":
                    yield {"starbase_id": base["starbase_index"], "target_level": item["target_level"],
                           "queue": queue["build_queue_id"]}, {"current_level": base["level_id"]}

    def _building(self):
        targets = {key: (node, source) for key, node, source in self._definitions("buildings")}
        for planet in self.planets:
            colony_id = planet.get("colony_id")
            queue = owned_colony_construction_queue(self.snapshot.index, self.actor, colony_id)
            if queue is None:
                continue
            for zone in planet.get("zones", []):
                zone_id = zone.get("zone_id")
                if zone_id is None or zone_id == 0xFFFFFFFF:
                    continue
                for building in zone.get("buildings", []):
                    current = targets.get(building["type"])
                    if not current or building["object_id"] is None:
                        continue
                    for key in sorted(members(current[0], "upgrades") & targets.keys()):
                        node, source = targets[key]
                        cost = static_cost(node)
                        if self.affordable(cost):
                            yield {"colony_id": colony_id, "building_object_id": building["object_id"],
                                   "target_building_id": key, "zone_id": zone_id, "queue": queue}, {"rule": source,
                                   "current_building": building["type"], "base_cost": cost}

    def _fleet(self, merge):
        classes = {MILITARY_SHIP_CLASS, TRANSPORT_SHIP_CLASS} if merge else {MILITARY_SHIP_CLASS}
        fleets = [f for f in self.fleets if f["ship_class"] in classes and f["player_controllable"]
                  and not f["stationary_installation"] and f["movement"]["state"] == "move_idle" and f["ship_ids"]]
        if not merge:
            for fleet in fleets:
                yield {"fleet_id": fleet["fleet_id"]}, {"ship_count": len(fleet["ship_ids"]),
                                                        "system_id": fleet["movement"]["current_system_id"]}
            return
        index = self.snapshot.index
        ships = index.optional_numeric_map("ships")
        eligible = []
        for fleet in sorted(fleets, key=lambda row: row["fleet_id"]):
            hulls = fleet.get("ship_size_evidence") or {}
            if not hulls.get("complete") or len(hulls["sizes"]) != 1:
                continue
            ident = fleet["fleet_id"]
            raw = owned_department_fleet(index, self.actor, ident)
            if not raw or optional_section(raw, "current_order"):
                continue
            if record_id(direct_bare_scalar(optional_section(raw, "mia_from"), "origin")) is not None:
                continue
            if not all((ship := ships.get(ship_id)) and not marked_killed(ship)
                       and integer_scalar(ship, "fleet") == ident for ship_id in fleet["ship_ids"]):
                continue
            eligible.append(fleet)
        for source, destination in combinations(eligible, 2):
            system = source["movement"]["current_system_id"]
            size, = source["ship_size_evidence"]["sizes"]
            if (system is not None and system == destination["movement"]["current_system_id"]
                    and source["ship_class"] == destination["ship_class"]
                    and destination["ship_size_evidence"]["sizes"] == [size]
                    and set(source["ship_ids"]).isdisjoint(destination["ship_ids"])):
                yield {"fleet_id": source["fleet_id"], "other_fleet_id": destination["fleet_id"]}, {
                    "system_id": system, "same_ship_size": size, "ship_class": source["ship_class"],
                    "fleet_ids_in_native_order": [source["fleet_id"], destination["fleet_id"]],
                    "survivor_selection": "engine",
                    "runtime_checks": ["live_object_validity", "winding_down", "effective_command_limit",
                                       "can_change_composition", "native_pair_state", "native_design_validity",
                                       "parent_fleet", "native_first_ship_flags"],
                    "windows_transport_success_observed": True,
                }

    @property
    def willpower(self):
        return self.domains.get("economy", {}).get("ideology", {}).get("willpower") or {}

    def _willpower_rule(self, family, key, *, inline=False):
        row = self.rules.families[family].get(key)
        if not row:
            return None, None
        source, node = row
        if inline:
            node, _ = expand_definition(self.rules.index, node, source)
        return node, f"{source.relative_path}:{node.line}"

    def _adoption(self, abandoning):
        state = self.willpower
        if state.get("galaxy_enabled") is not True:
            return
        key = "action_abandon_ideology" if abandoning else "action_adopt_ideology"
        node, source = self._willpower_rule("ideologies", key)
        cost = static_cost(node) if node else None
        if cost is None or not self.affordable(cost):
            return
        if abandoning:
            active = state.get("active_ideology")
            if active and state["willpower_finances"]["crisis_path"] is None:
                yield {"ideology_id": active["ideology_id"]}, {"rule": source, "base_cost": cost, "adopted_here": True}
        elif state.get("active_ideology_status") == "none":
            for ideology in state.get("local_ideologies") or []:
                yield {"ideology_id": ideology["ideology_id"]}, {"rule": source, "base_cost": cost,
                    "ideology_type": ideology["type"], "last_month_followers_raw": ideology["last_month_followers_raw"]}

    def _pending_tenets(self, reroll):
        state = self.willpower
        active = state.get("active_ideology")
        if not active or not active["local_custodian"]:
            return
        candidates = [row for row in state.get("selectable_tenets") or []
                      if row["type"] in self.rules.families["ideologies"] and row["tier"] in (1, 2, 3)]
        if reroll:
            for tier in sorted({row["tier"] for row in candidates}):
                yield {"ideology_id": active["ideology_id"], "tier": tier}, {
                    "saved_pending_tenet_ids": [row["tenet_id"] for row in candidates if row["tier"] == tier],
                    "reroll_cost_and_cooldown_require_native": True}
        else:
            for row in candidates:
                yield {"ideology_id": active["ideology_id"], "tenet_id": row["tenet_id"]}, {
                    "tenet_key": row["type"], "tier": row["tier"], "saved_pending_choice": True}

    def _hall(self):
        state = self.willpower
        active = state.get("active_ideology")
        if not active or state.get("galactic_halls") != [] or "tech_galactic_halls" not in self.known:
            return
        if owned_arkship_halls(self.snapshot.index, self.actor, include_without_hall=True):
            return
        key = f"galactic_halls_0_{active['type']}"
        node, source = self._willpower_rule("megastructures", key, inline=True)
        cost = static_cost(node) if node else None
        if not cost or not self.affordable(cost):
            return
        systems = {row["system_id"]: row for row in self.domains.get("military", {}).get("systems", [])
                   if row.get("fully_surveyed_by_owner") and row.get("owned_by_owner") and row.get("starbase_indices")}
        occupied = {int(ref) for raw in self.snapshot.index.optional_numeric_map("megastructures").values() if raw
                    if (ref := direct_bare_scalar(raw, "planet")) is not None and ref.isdecimal()}
        for fleet in self.fleets:
            system_id = fleet["movement"]["current_system_id"]
            if (fleet["ship_class"] != CONSTRUCTION_SHIP_CLASS or not fleet["player_controllable"]
                    or fleet["movement"]["state"] != "move_idle" or system_id not in systems):
                continue
            for planet in self.planets:
                if planet["planet_id"] in systems[system_id]["planet_ids"] and planet["planet_id"] not in occupied:
                    yield {"fleet_id": fleet["fleet_id"], "planet_id": planet["planet_id"], "structure_key": key}, {
                        "rule": source, "base_cost": cost, "system_id": system_id, "colonized_site": True}

    def _hall_module(self):
        active = self.willpower.get("active_ideology")
        if not active or "tech_galactic_halls" not in self.known:
            return
        for hall in self.willpower.get("galactic_halls") or []:
            if hall["modules"] is None:
                continue
            definition, source = self._willpower_rule("megastructures", hall["type"], inline=True)
            if definition is None:
                continue
            initial, maximum = (number(definition.scalar(field)) for field in ("initial_module_capacity", "max_module_capacity"))
            occupied = {row["type"] for row in hall["modules"]}
            if maximum is None or len(hall["modules"]) >= maximum:
                continue
            for key in sorted(members(definition, "modules") - occupied):
                node, module_source = self._willpower_rule("megastructure_modules", key)
                cost = static_cost(node) if node else None
                if cost and self.affordable(cost) and not excludes_ideology(node, active["type"]):
                    yield {"megastructure_id": hall["megastructure_id"], "module_key": key}, {
                        "rule": module_source, "structure_rule": source, "base_cost": cost,
                        "occupied_slots": len(hall["modules"]), "maximum_slots": maximum,
                        "slot_confirmed_by_base_capacity": initial is not None and len(hall["modules"]) < initial}

    def _arkship_hall(self):
        state = self.willpower
        key = "arkship_galactic_hall"
        if (state.get("galaxy_enabled") is not True or state.get("arkship_halls") != []
                or "tech_galactic_halls" not in self.known):
            return
        node, source = self._willpower_rule("starbase_modules", key)
        if node is None:
            return
        for base in owned_arkship_halls(self.snapshot.index, self.actor, include_without_hall=True) or []:
            for module in base["module_slots"]:
                if module["type"] == "none":
                    yield {"starbase_id": base["starbase_id"], "slot_index": module["slot_index"], "module_key": key}, {
                        "rule": source, "base_cost": static_cost(node), "slot_semantics": "serialized_zero_based",
                        "slot_fit_and_variables_require_native": True}

    def _convert(self):
        state = self.willpower
        if not state.get("active_ideology") or "tech_cultural_envoys" not in self.known:
            return
        raw_country = self.snapshot.index.numeric_map("country").get(self.actor) or ""
        ethos = dict(parse_clausewitz(raw_country)).get("ethos", [])
        if ("__value__", "ethic_gestalt_consciousness") in dict(ethos).get("ethics", []):
            return
        fleets = {row["fleet_id"]: row for row in self.fleets if row["player_controllable"]
                  and row["movement"]["state"] == "move_idle"}
        for ship in (state.get("cultural_envoys") or {}).get("ships", []):
            fleet = fleets.get(ship["fleet_id"])
            if fleet is None:
                continue
            system_id = fleet["movement"]["current_system_id"]
            system = next((row for row in self.domains.get("military", {}).get("systems", [])
                           if row["system_id"] == system_id and row.get("owned_by_owner")), {})
            for planet in self.planets:
                if planet["planet_id"] in system.get("planet_ids", []):
                    yield {"fleet_id": ship["fleet_id"], "ship_id": ship["ship_id"], "planet_id": planet["planet_id"]}, {
                        "system_id": system_id, "rule": "common/game_rules/00_rules.txt:can_cultural_envoy_convert_colony"}

    def query(self, action, *, limit=8, lots=1, target=None, definition_key=None):
        if action not in DEPARTMENT_ACTIONS or not 1 <= limit <= LIMIT or type(lots) is not int or not 1 <= lots <= 0x7FFFFFFF:
            raise ValueError("Unsupported department candidate request")
        if definition_key is not None:
            if action not in {"activate_tradition", "enact_planet_decision"}:
                raise ValueError("Definition filtering is restricted to traditions and planet decisions")
            from iag.stellaris.execution.department_actions import department_parameters
            next(p for p in department_parameters(action) if p.name == "definition_key").encode(definition_key)
        if target is not None and action in {"market_buy_resource", "market_sell_resource"}:
            target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
            lots = target["lots"]
        if target is not None and action == "merge_fleets":
            target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
        if action == "select_event_option":
            evidence = self.visible.get("player_events")
            return {"schema": "saved_department_candidates.v1", "action_type": action,
                    "status": "current_runtime_query_required", "snapshot_id": self.visible["snapshot_id"],
                    "game_date": self.visible["game_date"], "candidates": [],
                    "saved_event_evidence": {key: evidence[key] for key in
                        ("scheduled", "other_player_event_records", "delayed", "definitions") if key in evidence}
                        if self.same_version and evidence else None}
        if action in {"propose_diplomatic_action", "assign_diplomatic_leader"}:
            from iag.stellaris.execution.player_diplomacy import candidates

            rows = candidates(action, self, limit=limit, target=target) if self.same_version else {
                "candidates": [], "truncated": False}
            return {"schema": "saved_department_candidates.v1", "action_type": action,
                    "status": "current_runtime_query_required" if self.same_version else "rules_version_mismatch",
                    "snapshot_id": self.visible["snapshot_id"], "game_date": self.visible["game_date"],
                    "authority": "saved_candidate_requires_current_native_validation", **rows}
        from iag.stellaris.execution.leader_actions import LEADER_ACTIONS
        from iag.stellaris.state.leader_actions import candidates as leader_candidates
        reader = {
            **{name: lambda name=name: self.expansion_orders.candidates(name) for name in EXPANSION_ACTIONS},
            **{name: (lambda name=name: leader_candidates(self.snapshot.index, self.actor, name))
               for name in LEADER_ACTIONS},
            "enable_edict": self._edict, "set_empire_policy": self._policy, "activate_tradition": self._tradition,
            "enact_planet_decision": self._decision, "market_buy_resource": lambda: self._market(True, lots),
            "market_sell_resource": lambda: self._market(False, lots), "build_ship": lambda: self._build_ship(False, target),
            "build_colony_ship": lambda: self._build_ship(True, target), "colonize_with_existing_ship": self._colonize,
            "upgrade_starbase": self._starbase, "upgrade_building": self._building,
            "disband_fleet": lambda: self._fleet(False), "merge_fleets": lambda: self._fleet(True),
            "adopt_ideology": lambda: self._adoption(False), "abandon_ideology": lambda: self._adoption(True),
            "select_ideology_tenet": lambda: self._pending_tenets(False),
            "reroll_ideology_tenets": lambda: self._pending_tenets(True), "build_galactic_hall": self._hall,
            "build_galactic_hall_module": self._hall_module, "build_arkship_galactic_hall": self._arkship_hall,
            "order_cultural_envoy_conversion": self._convert,
        }[action]
        spec = builtin_action_registry().get(action)
        rows = []
        if self.same_version:
            if target is not None and (action == "set_empire_policy" or action in WINDOWS_UPGRADE_ACTIONS
                                       or action in WINDOWS_SHIP_ACTIONS or action in EXPANSION_ACTIONS):
                target = spec.validate_target(target).model_dump(mode="json")
                if action == "set_empire_policy" and "policy_option_index" not in target:
                    target = self.policy_target(target["policy_group_key"], target["policy_option_key"])
            for candidate, proof in reader():
                if definition_key is not None and candidate.get("definition_key") != definition_key:
                    continue
                if target is not None and candidate != target:
                    continue
                rows.append({"parameters": spec.validate_target(candidate).model_dump(mode="json"), "evidence": proof})
                if len(rows) > limit:
                    break
        verification = (WINDOWS_BREADTH_ACTIONS.get(action) or WINDOWS_UPGRADE_ACTIONS.get(action)
                        or WINDOWS_SHIP_ACTIONS.get(action))
        exclusions = {}
        if self.same_version and target is not None and not rows:
            if action in EXPANSION_ACTIONS:
                exclusions["reason"] = self.expansion_orders.missing_target(action, target)
            if action == "colonize_with_existing_ship":
                fleet = next((f for f in self.fleets if f["fleet_id"] == target["colony_ship_fleet_id"]
                              and f["ship_class"] == COLONY_SHIP_CLASS and f["player_controllable"]), None)
                if not fleet:
                    exclusions["reason"] = "no_controllable_colony_ship"
                elif fleet["movement"]["state"] != "move_idle" or optional_section(
                        owned_department_fleet(self.snapshot.index, self.actor, fleet["fleet_id"]) or "", "current_order"):
                    exclusions["reason"] = "colony_ship_already_under_orders"
                elif target["target_planet_id"] in self.expansion["active_colonization_target_planet_ids"]:
                    exclusions["reason"] = "colonization_already_in_progress"
                else:
                    exclusions["reason"] = "no_vacant_surveyed_target_for_colony_species"
        if action in EXPANSION_ACTIONS:
            verification = spec.verification_state
            if self.same_version and action == "survey_system":
                needs = sorted(self.expansion_orders.unstaffed)
                exclusions["needs_scientist"] = {"fleet_ids": needs[:limit], "total": len(needs)}
        return {"schema": "saved_department_candidates.v1", "action_type": action,
                "status": "observed" if self.same_version else "rules_version_mismatch",
                "snapshot_id": self.visible["snapshot_id"], "game_date": self.visible["game_date"],
                "authority": "saved_candidate_requires_current_native_validation",
                **({"verification_state": verification.value} if verification is not None else {}),
                "truncated": len(rows) > limit, "candidates": rows[:limit], **exclusions}
