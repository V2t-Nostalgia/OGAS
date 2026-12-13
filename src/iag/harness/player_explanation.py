"""Player text from the pinned observation, current offers and checked intent."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

from iag.harness.contracts import AgentRole, PlanNodeState, PlanTask
from iag.stellaris.state.saved_names import resolve_saved_object_name


QUANTIFIERS = re.compile(
    r"唯一|所有|全部|任一|任何|必须|只能|仅有|一律|均不可|不可达|最短|"
    r"\b(?:only|all|any|every|none|must|sole|unique|unreachable|always|never|shortest)\b", re.I
)
SUBJECT = re.compile(r"\[(system|fleet|colony|planet|building|technology):([a-zA-Z0-9_]+)\]")
INTENTS = {
    AgentRole.MILITARY: (
        ("为后续侦察做准备", "Prepare for later reconnaissance"),
        ("为后续部署取得更好的位置", "Stage for later deployment"),
        ("保留主力以便应对变化", "Preserve the main force for contingencies"),
        ("先保留现有部署并复查报价", "Hold the current deployment and review fresh offers"),
        ("优先减少当前调动的承诺", "Limit the commitment of the current move"),
        ("为后续防御调动做准备", "Prepare for later defensive deployment"),
    ),
    AgentRole.ECONOMY: (
        ("优先补充矿物产能", "Prioritize mineral production"),
        ("优先支撑能源供给", "Prioritize energy supply"),
        ("优先提升凝聚力", "Prioritize unity production"),
        ("维持研究进度", "Maintain research progress"),
        ("保留库存并复查建造机会", "Preserve stock and review construction opportunities"),
        ("改善当地的基础设施", "Improve local infrastructure"),
    ),
}

INTENT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "text": {"type": "string", "description": "One supported intent sentence, optionally with an evidenced subject."},
        "evidence_refs": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
    },
    "required": ["text", "evidence_refs"],
}


RESEARCH_TOPICS = {
    "minerals": ("planet_miners_minerals_produces_mult", "planet_jobs_minerals_produces_mult",
                 "starbase_collected_system_minerals_mult", "country_minerals_produces_mult"),
    "energy": ("planet_technician_energy_produces_mult", "planet_jobs_energy_produces_mult",
               "starbase_collected_system_energy_mult", "country_energy_produces_mult"),
    "unity": ("country_unity_produces_mult", "planet_administrators_unity_produces_mult",
              "planet_jobs_unity_produces_mult"),
}


def _positive_modifier(root, metric):
    modifier = root.one("modifier")
    value = modifier.scalar(metric) if modifier else None
    if value is not None:
        try:
            number = Decimal(value)
            if number.is_finite() and number > 0:
                return value
        except InvalidOperation:
            pass
    return None


def _retains_modifier(swap, metric):
    modifiers = swap.all("modifier")
    if any(modifier.all(metric) for modifier in modifiers):
        return bool(_positive_modifier(swap, metric))
    return swap.scalar("inherit_effects") == "yes"


def model_task(raw):
    """Extract scheduling fields. Intent shape never invalidates an action."""
    if not isinstance(raw, dict):
        return PlanTask.model_validate(raw)
    return PlanTask.model_validate({"title": "Department task",
        **{key: value for key, value in raw.items() if key not in {"player_intent", "title", "objective"}}})


def _subjects(parameters):
    kinds = {"fleet_id": "fleet", "source_fleet_id": "fleet", "target_fleet_id": "fleet", "other_fleet_id": "fleet",
             "origin_system_id": "system", "destination_system_id": "system",
             "source_system_id": "system", "target_system_id": "system",
             "from_system_id": "system", "to_system_id": "system", "system_id": "system",
             "colony_id": "colony", "planet_id": "planet", "building_id": "building",
             "building_key": "building", "technology_id": "technology", "technology_key": "technology"}
    return {(kinds[key], str(value)) for key, value in parameters.items()
            if key in kinds and type(value) in (int, str)}


class PlayerNames:
    def __init__(self, observation, rules=None):
        self.observation = observation
        self.zh = observation.state.get("player_language") == "zh-CN"
        self.locale = "zh-CN" if self.zh else "en"
        self.rules = rules
        self.name_audit = {}
        domains = observation.state.get("domains", {})
        military = domains.get("military", {})
        self.fleets = {row["fleet_id"]: row for row in military.get("fleets", [])}
        self.systems = {row["system_id"]: row for row in military.get("systems", [])}
        self.colonies = {row["colony_id"]: row for row in domains.get("economy", {}).get("planets", [])}

    def choose(self, zh, en):
        return zh if self.zh else en

    def _name(self, kind, ident, spec, fallback):
        if not spec:
            return fallback
        key = spec["key"]
        locales = (self.locale, "en") if self.zh else ("en",)
        original = (None, [])
        for locale in locales:
            def lookup(name):
                if self.rules is None:
                    return None
                return (self.rules.event_choices.label(name, locale) or {}).get("text")
            display, leaves = resolve_saved_object_name(spec, lookup)
            if locale == self.locale:
                original = display, leaves
            if display is not None and not leaves:
                if locale != self.locale:
                    self._name_note(kind, ident, key, "english_fallback", [])
                return display
            if locale != self.locale and original[0] is None and display is not None and display != key:
                self._name_note(kind, ident, key, "english_with_raw_saved_name_component", leaves)
                return display
        display, leaves = original
        reason = "raw_saved_name_component" if display is not None and display != key else "raw_key_fallback"
        self._name_note(kind, ident, key, reason, leaves)
        return display or key

    def _name_note(self, kind, ident, key, reason, leaves):
        self.name_audit[(kind, ident)] = {"kind": kind, "object": ident, "key": key,
                                         "reason": reason, "raw_components": leaves}

    def label(self, kind, key, fallback=""):
        return self._name(kind, key, {"key": key} if key else None, fallback)

    def _object_name(self, kind, rows, ident, fallback):
        row = rows.get(ident, {})
        key = row.get("name_key")
        spec = row.get("saved_name") or ({"key": key} if key else None)
        if not spec and ident is not None:
            self._name_note(kind, ident, None, "missing_saved_name", [])
        return self._name(kind, ident, spec, fallback)

    def system(self, ident):
        return self._object_name("system", self.systems, ident, self.choose("未命名星系", "unnamed system"))

    def fleet(self, ident):
        return self._object_name("fleet", self.fleets, ident, self.choose("该舰队", "the fleet"))

    def colony(self, ident):
        return self._object_name("colony", self.colonies, ident, self.choose("该殖民地", "the colony"))

class PlayerExplanation(PlayerNames):
    def __init__(self, role, observation, rules=None):
        super().__init__(observation, rules)
        self.role = role
        self.technology_proofs = {}
        self.results = {}
        self.rows = {"S0": {"kind": "save"}}

    @property
    def guidance(self):
        wait = " | ".join(self.intent_choices(None))
        if self.role == AgentRole.ECONOMY:
            active = ("For research use an exact phrase from the selected offer's supported_research_intents. "
                      "When none is listed, omit player_intent. For construction choose: "
                      + " | ".join(self.intent_choices({"action": "build_building"})) + ".")
        else:
            active = "For movement choose: " + " | ".join(self.intent_choices({"action": "move_fleet"})) + "."
        return (
            "The platform writes all facts and labels. Supply optional player_intent only, per task, "
            "or once at the plan level for tasks=[]. Use exactly one intent phrase. "
            f"{active} " + (f"For a wait choose: {wait}." if wait else
                           "For an empty military decision omit player_intent; the platform reports observed blockers, not an invented hold strategy.")
            + " Cite the matching offer row in evidence_refs (e.g. Q1.1); for a wait cite the "
            "relevant query result Qn, or S0 for the authorized observation with its per-field source/date. To name a subject, append it before the "
            "period as ' — [system:87]' or the equivalent typed fleet/colony/planet/building/technology token. "
            "Use a subject present in the cited row. The platform suppresses unsupported text without changing the action."
        )

    def intent_choices(self, task):
        action = task.get("action") if task else None
        if self.role == AgentRole.MILITARY:
            indices = () if action is None else (2, 3) if action == "recommend_hold" else (0, 1, 2, 4, 5)
        elif action is None:
            indices = ()
        elif action == "conditional_review":
            indices = (3, 4)
        elif action in ("build_building", "recommend_building"):
            indices = (5,)
        elif action == "recommend_research" and task.get("keep_research"):
            indices = (3,)
        elif action in ("start_research", "recommend_research"):
            indices = tuple(i for i, topic in enumerate(RESEARCH_TOPICS) if topic in task.get("research_topics", {}))
        else:
            indices = ()
        return [INTENTS[self.role][i][0 if self.zh else 1] for i in indices]

    def _technology_topics(self, tech):
        if not tech or self.rules is None:
            return {}
        if tech in self.technology_proofs:
            return self.technology_proofs[tech]
        topics = self.technology_proofs[tech] = {}
        roots = self.rules.definition_nodes(tech, "technology")
        if len(roots) == 1:
            root, = roots
            for topic, metrics in RESEARCH_TOPICS.items():
                for metric in metrics:
                    value = _positive_modifier(root, metric)
                    if value and all(_retains_modifier(swap, metric) for swap in root.all("technology_swap")):
                        topics[topic] = {"technology_key": tech, "modifier": metric, "value": value}
                        break
        return topics

    def record(self, ref, name, arguments, envelope):
        payload = envelope.get("result")
        if not isinstance(payload, dict):
            return
        schema = payload.get("schema", "")
        if schema == "automatic_saved_targets.v1" and arguments.get("action_type") == "move_fleet":
            proposals = payload.get("instances", [])
            offers = [row for row in proposals
                      if row.get("current_quote", {}).get("native_validation", {}).get("native_is_valid") is True]
            reports = payload.get("native_quote_reports", [])
            report = reports[-1] if reports else {}
            payload = {**payload, "schema": "native_action_query.v1", "source_schema": schema,
                       "instances": offers, "proposed_target_count": len(proposals),
                       "status": "native_valid" if offers else report.get("status", "saved_targets"),
                       "reason": None if offers else report.get("reason", payload.get("reason"))}
            schema = payload["schema"]
        if schema in {"native_action_query.v1", "market_intent.v1"} or schema.startswith("construction_search."):
            self.results[ref] = payload
            self.rows[ref] = {"kind": "query", "payload": payload, "arguments": arguments}
            offers = payload.get("instances", [])
            for i, offer in enumerate(offers, 1):
                parameters = offer.get("parameters") or {}
                if schema.startswith("construction_search.") and all(k in offer for k in ("colony", "zone", "building")):
                    parameters = {"colony_id": offer["colony"], "zone_id": offer["zone"],
                                  "building_id": offer["building"], "planet_id": offer.get("planet")}
                row = f"{ref}.{i}"
                self.rows[row] = {"kind": "offer", "offer": offer, "parameters": parameters, "page": ref}
                offer["intent_evidence_ref"] = row
                if tech := parameters.get("technology_id"):
                    offer["supported_research_intents"] = self.intent_choices({
                        "action": "start_research", "research_topics": self._technology_topics(tech),
                    })
        elif schema == "military_known_hyperlane_paths.v1":
            self.results[ref] = payload
            for i, route in enumerate(payload.get("paths", []), 1):
                row = f"{ref}.{i}"
                route["intent_evidence_ref"] = row
                self.rows[row] = {"kind": "path", "route": route}
        elif name.endswith("__inspect_fleet_navigation"):
            self.results[ref] = {"navigation": payload.get("fleets", [payload])}

    def _offer(self, task, session):
        handle = task.action.arguments.get("instance_id")
        if task.state == PlanNodeState.UNGROUNDED or not isinstance(handle, str) or session is None:
            return None, None
        current = session.native_offers.get((task.action.action_type, handle))
        if current is None or current.parameters is None:
            return None, None
        return next(((ref, row) for ref, row in self.rows.items() if row["kind"] == "offer"
                     and row["offer"].get("instance_id") == handle), (None, None))

    def _scope_clause(self, rows, task):
        # Complete only for the listed start in the authorized saved graph.
        for row in rows:
            if row["kind"] != "path":
                continue
            route = row["route"]
            neighbors = route.get("direct_neighbors")
            if not isinstance(neighbors, list):
                continue
            origin = route["source_system_id"]
            if task and origin not in task.get("systems", ()):
                continue
            ids = "、".join(map(str, neighbors)) or "无"
            yield ((f"在授权存档图中，星系 {origin} 仅有 {len(neighbors)} 个直连邻居（{ids}）",
                   f"In the authorized save graph, system {origin} has only {len(neighbors)} direct neighbors "
                   f"({', '.join(map(str, neighbors)) or 'none'})"), origin, neighbors)

    def references(self, intent):
        refs = intent.get("evidence_refs") if isinstance(intent, dict) else None
        return [ref for ref in refs[:4] if isinstance(ref, str) and ref in self.rows] if isinstance(refs, list) else []

    def check(self, intent, offer_ref=None, task=None):
        if intent is None:
            return None, "absent"
        if not isinstance(intent, dict) or set(intent) != {"text", "evidence_refs"}:
            return None, "invalid_intent_shape"
        text, refs = intent["text"], intent["evidence_refs"]
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 240:
            return None, "invalid_intent_sentence"
        if (not isinstance(refs, list) or not 1 <= len(refs) <= 4
                or any(not isinstance(ref, str) or ref not in self.rows for ref in refs)):
            return None, "unknown_evidence_reference"
        if offer_ref is not None and not ({offer_ref, offer_ref.split(".")[0]} & set(refs)):
            return None, "missing_selected_offer_reference"
        cited = [self.rows[ref] for ref in refs]
        if offer_ref and offer_ref.split(".")[0] in refs:
            # Page citation supports the selected tuple, not facts from other rows of the page.
            cited.append(self.rows[offer_ref])
        text = text.strip()
        qualifier = ""
        if QUANTIFIERS.search(text):
            matched = next(((separator, clause, origin, neighbors)
                            for clauses, origin, neighbors in self._scope_clause(cited, task)
                            for separator, clause in zip(("；", "; "), clauses, strict=True)
                            if text.rstrip("。 .").endswith(separator + clause)), None)
            if matched is None:
                return None, "quantifier_without_matching_exhaustive_scope"
            separator, clause, origin, neighbors = matched
            text = text.rstrip("。.").removesuffix(separator + clause)
            names = [self.system(neighbor) for neighbor in neighbors]
            qualifier = self.choose(
                f"。存档中，{self.system(origin)}的直连星系为{'、'.join(names)}" if names else
                f"。存档中，{self.system(origin)}没有记录到直连星系",
                f". The save lists {', '.join(names)} as direct neighbors of {self.system(origin)}" if names else
                f". The save lists no direct neighbors of {self.system(origin)}",
            )
        else:
            text = text.rstrip("。 .")
        phrase, separator, named = text.partition(" — ")
        if phrase.casefold() not in {choice.casefold() for choice in self.intent_choices(task)}:
            if task and task["action"] in ("start_research", "recommend_research"):
                return None, "research_intent_unproven"
            if phrase.casefold() in {choice.casefold() for pair in INTENTS[self.role] for choice in pair}:
                return None, "intent_conflicts_with_task_or_wait"
            return None, "unverified_sentence_or_subject"
        ending = self.choose("。", ".")
        if separator:
            token = SUBJECT.fullmatch(named)
            if token is None:
                return None, "unverified_sentence_or_subject"
            kind, ident = token.groups()
            if task and (kind, ident) not in task["subjects"]:
                return None, "subject_outside_selected_task"
            supported = set()
            for row in cited:
                if row["kind"] == "offer":
                    supported.update(_subjects(row["parameters"]))
                elif row["kind"] == "path":
                    supported.update(("system", str(key)) for key in
                                     (row["route"].get("path") or []) + (row["route"].get("direct_neighbors") or []))
                    supported.update(_subjects(row["route"]))
                elif row["kind"] == "save" and task and task.get("save_advice"):
                    supported.update(task["subjects"])
            if (kind, ident) not in supported:
                return None, "uncited_subject"
            # The factual sentence already names the selected subject.
        return phrase + qualifier + ending, "shown"

    def facts(self, task, session):
        ref, row = self._offer(task, session)
        action = task.action.action_type
        suggested = (task.state != PlanNodeState.UNGROUNDED and
                     (task.state == PlanNodeState.SUGGESTED or action.startswith("recommend_")
                      or action == "conditional_review"))
        target = task.action.arguments if suggested else row["parameters"] if row else {}
        proof = {"source_ref": "S0" if suggested else ref, "snapshot_id": self.observation.snapshot_id,
                 "game_date": self.observation.game_date, "action": action, "parameters": dict(target)}
        context = {"systems": [], "subjects": _subjects(target), "action": action, "proof": proof,
                   "save_advice": suggested}
        if task.state == PlanNodeState.UNGROUNDED:
            title = self.choose("未落地", "Evidence required")
            return title, self.choose("这项任务未落地，需要补充证据。", "This task still needs evidence."), None, context
        if not suggested and row is None:
            title = self.choose("任务待核实", "Task awaiting evidence")
            return title, self.choose("这项任务还需要核实。", "This task needs further verification."), None, context

        if action in ("move_fleet", "native_queue_fleet_order_command", "recommend_move"):
            title = self.choose("调动舰队", "Move fleet")
            origin = target.get("from_system_id")
            if not suggested:
                origin = self.fleets.get(target.get("fleet_id"), {}).get("movement", {}).get("current_system_id")
            destination = target.get("destination_system_id", target.get("target_system_id", target.get("to_system_id")))
            fleet = self.fleet(target.get("fleet_id"))
            end = self.system(destination)
            domain = self.observation.state.get("domains", {}).get("military", {})
            runtime = domain.get("runtime_observation")
            movement_source = domain.get("fact_sources", {}).get(str(target.get("fleet_id")), {}).get("movement", {})
            dated_origin = runtime is not None and movement_source.get("source") != "native_runtime"
            if origin is None or dated_origin:
                lines = [self.choose(f"计划将{fleet}调往{end}。", f"The plan is to move {fleet} to {end}.")]
            else:
                start = self.system(origin)
                lines = [self.choose(f"{'建议' if suggested else '计划'}将{fleet}从{start}调往{end}。",
                                     f"{'The recommendation' if suggested else 'The plan'} is to move {fleet} from {start} to {end}.")]
            if dated_origin:
                saved_date = runtime.get("saved_source", {}).get("game_date")
                proof["origin_source"] = {"source": "save", "game_date": saved_date}
                lines.append(self.choose(f"舰队位置来自{saved_date}的存档。",
                                         f"The fleet position comes from the {saved_date} save."))
                if self.observation.state.get("fact_sources", {}).get("game_date", {}).get("source") == "native_runtime":
                    date = self.observation.game_date
                    lines.append(self.choose(f"游戏现在是{date}。", f"The current game date is {date}."))
                offer = row["offer"] if row else {}
                validity = offer.get("native_validation", offer.get("current_quote", {}).get("native_validation", {}))
                if validity.get("native_is_valid") is True:
                    lines.append(self.choose("已向游戏确认这条移动当前合法。",
                                             "The game's current validation permits this movement."))
            context["systems"] = [origin, destination]
            self._movement_evidence(target.get("fleet_id"), origin, destination, proof, lines)
        elif action == "recommend_hold":
            title = self.choose("维持部署", "Hold position")
            fleet = self.fleet(target.get("fleet_id"))
            system = self.system(target.get("system_id"))
            lines = [self.choose(f"建议让{fleet}继续驻留在{system}。", f"The recommendation is to hold {fleet} at {system}.")]
        elif action in ("start_research", "recommend_research"):
            title = self.choose("安排研究", "Plan research")
            technology = target.get("technology_id", target.get("technology_key"))
            tech = self.label("technology", technology, self.choose("所选科技", "the selected technology"))
            area = self.label("research_area", str(target["area"]).upper()) if target.get("area") else ""
            keep = target.get("selection") == "keep"
            area_context = self.choose(f"在{area}领域" if area else "", f" in {area}" if area else "")
            lines = [self.choose(f"{'建议' if suggested else '计划'}{area_context}{'继续研究' if keep else '研究'}「{tech}」。",
                                 f"{'The recommendation' if suggested else 'The plan'} is to "
                                 f"{'continue researching' if keep else 'research'} {tech}{area_context}.")]
            context["keep_research"] = keep
            context["research_topics"] = self._technology_topics(technology)
            proof["research_topics"] = context["research_topics"]
        elif action in ("build_building", "recommend_building"):
            title = self.choose("安排建造", "Plan construction")
            place = self.colony(target.get("colony_id"))
            key = target.get("building_id", target.get("building_key"))
            building = self.label("building", key, self.choose("所选建筑", "the selected building"))
            lines = [self.choose(f"{'建议' if suggested else '计划'}在{place}建造{building}。",
                                 f"{'The recommendation' if suggested else 'The plan'} is to build {building} on {place}.")]
            if row:
                cost = row["offer"].get("cost_assessment", {})
                proof["cost_assessment"] = cost
                lines.extend(self._cost(cost))
            else:
                lines.append(self.choose("建造位置来自存档，实际能否开工需要运行库确认。",
                                         "The placement comes from the save and needs runtime confirmation."))
        else:
            title = self.choose("部门建议" if suggested else "部门任务", "Department recommendation" if suggested else "Department task")
            lines = [self.choose("建议等下一次观测再复查。", "The recommendation is to review this with the next observation.")
                     if suggested else self.choose("本轮已选定一项任务。", "A task was selected this window.")]
        if suggested:
            date = self.observation.game_date
            lines.append(self.choose(f"这项建议依据{date}的存档。", f"This recommendation is based on the {date} save."))
        return title, " ".join(lines), proof["source_ref"], context

    def _movement_evidence(self, fleet, origin, destination, proof, lines):
        proof.update(origin_system_id=origin, destination_system_id=destination)
        path = next(((ref, row["route"]) for ref, row in self.rows.items()
                     if row["kind"] == "path" and row["route"]["source_system_id"] == origin
                     and row["route"]["target_system_id"] == destination
                     and row["route"].get("status") == "observed_path" and row["route"].get("path")), None)
        if path:
            ref, route = path
            ids = route["path"]
            hops = len(ids) - 1
            proof["path"] = {"source_ref": ref, "system_ids": ids, "hops": hops}
            if hops == 1:
                lines.append(self.choose("存档显示两地之间有一条直连航道。", "The save shows a direct hyperlane between them."))
            else:
                intermediate = [self.system(system) for system in ids[1:-1]]
                lines.append(self.choose(f"按存档航道需经{'、'.join(intermediate)}，共{hops}跳。",
                                         f"The saved route goes via {', '.join(intermediate)} in {hops} jumps."))
        nav_ref, nav = next(((ref, nav) for ref, result in self.results.items() for nav in result.get("navigation", [])
                             if nav.get("fleet_id") == fleet and nav.get("origin_system_id") == origin
                             and nav.get("destination_system_id") == destination), (None, {}))
        proof["navigation"] = {"source_ref": nav_ref, "estimated_travel_days": nav.get("estimated_travel_days"),
                               "route_access": nav.get("route_access"), "visibility_after_arrival": None}
        if nav.get("route_access") is False:
            lines.append(self.choose("运行库未确认这条路线可以通行。", "The runtime did not confirm access along this route."))

    def _cost(self, value):
        cost = value.get("definition_cost")
        status = value.get("saved_stock_comparison")
        if not isinstance(cost, dict):
            return [] if not value else [self.choose("当前还无法从存档确定这项建造的造价。",
                                                     "The save does not establish the cost of this construction.")]

        def vector(amounts):
            rows = [(self.label("resource", key), f"{Decimal(str(amount)).normalize():f}")
                    for key, amount in amounts.items()]
            return self.choose("、".join(f"{n} {label}" for label, n in rows),
                               ", ".join(f"{n} {label}" for label, n in rows))

        lines = [self.choose(f"规则造价为{vector(cost)}。", f"The rules list a cost of {vector(cost)}.")]
        if status == "insufficient":
            gap = vector(value.get("shortfall", {}))
            lines.append(self.choose(f"存档库存还差{gap}。", f"The saved stock falls short by {gap}."))
        elif status == "covered":
            lines.append(self.choose("存档库存足以支付这笔造价。", "The saved stock covers that cost."))
        return lines

    def _query_proofs(self):
        for ref, page in self.rows.items():
            if page["kind"] != "query":
                continue
            payload = page["payload"]
            action = page["arguments"].get("action_type")
            if payload["schema"].startswith("construction_search"):
                action = "build_building"
            counts = payload.get("cost_assessment", {}).get("definition_counts")
            if counts or payload.get("status") == "empty" or action == "move_fleet":
                yield {"source_ref": ref, "action": action, "status": payload.get("status"),
                       "definition_counts": counts,
                       **({"reason": payload.get("reason"),
                           "offer_count": len(payload.get("instances", [])),
                           **({"comparison": payload["comparison"]} if "comparison" in payload else {}),
                           **({"source_schema": payload["source_schema"],
                               "proposed_target_count": payload["proposed_target_count"]}
                              if "proposed_target_count" in payload else {})} if action == "move_fleet" else {})}

    def query_facts(self, include_empty=True):
        actions = {"move_fleet": self.choose("舰队调动", "fleet movement"), "start_research": self.choose("研究", "research"),
                   "build_building": self.choose("建造", "construction")}
        lines = []
        queries = list(self._query_proofs())
        last_construction = next((row for row in reversed(queries) if row["definition_counts"]), None)
        for row in queries:
            action = actions.get(row["action"])
            if include_empty and row["status"] == "empty" and action:
                lines.append(self.choose(f"本轮查询没有返回可选的{action}项。",
                                         f"This window's query returned no {action} offers."))
            if row is last_construction:
                counts = row["definition_counts"]
                have, gap, unknown = (counts.get(k, 0) for k in ("covered", "insufficient", "unknown"))
                uncertain = self.choose(f"，另有{unknown}项暂不能判断", f", and leaves {unknown} undetermined") if unknown else ""
                lines.append(self.choose(
                    f"按规则造价和存档库存比较，最近一次建造查询中有{have}项足以支付，{gap}项库存不足{uncertain}。",
                    f"In the latest construction query, saved stock covers {have} listed costs and falls short on {gap}"
                    f"{uncertain}.",
                ))
        return lines

    def wait_facts(self, *, tool_session=None, read_only=False):
        if self.role == AgentRole.MILITARY:
            lines = [self.choose("本轮未形成舰队移动计划。", "No fleet movement plan was formed this window.")]
            if read_only:
                return " ".join([*lines, self.choose(
                    "当前是只读规划模式，不会提交游戏命令。",
                    "This is read-only planning; no game commands will be submitted.")])
            if tool_session is not None:
                actions = {row["action_type"] for row in tool_session.capability_directory()["actions"]}
                if not actions.intersection({"move_fleet", "native_queue_fleet_order_command"}):
                    lines.append(self.choose("本轮未提供军事部门的移动执行入口。",
                                             "No movement execution capability was provided to Military this window."))
                    lines.append(self.choose("请在桌面端的执行授权面板核对舰队移动授权，并检查游戏连接。",
                                             "Check fleet movement permission in the desktop execution-authorization panel and check the game connection."))
            queries = [row for row in self._query_proofs() if row["action"] == "move_fleet"]
            if not queries:
                lines.append(self.choose("本轮未查询当前舰队移动报价，不能据此认定舰队不可移动。",
                                         "No current fleet movement offer was queried; this does not establish immobility."))
            reasons = {
                "authorized_save_fleet_observation_required": (
                    "缺少与当前玩家绑定的存档舰队观测。", "A player-scoped saved fleet observation is missing."),
                "fleet_observation_date_or_actor_differs_from_runtime": (
                    "存档舰队观测的日期或玩家身份与运行库不一致。", "The saved fleet date or actor differs from the runtime."),
                "existing_fleet_movement_awaiting_save": (
                    "该舰队已有移动请求等待存档确认，不会自动重发。", "A movement for this fleet awaits save confirmation and will not be resent."),
                "invocation_path_unavailable": (
                    "当前构建未提供可用的移动执行入口。", "A movement invocation path is unavailable in the current build."),
                "no_native_valid_visible_hyperlane_neighbor": (
                    "在可见相邻航道的查询范围内未取得引擎允许的移动报价。", "No engine-valid movement offer was returned within the visible adjacent-hyperlane query scope."),
                "authorized_saved_fleet_origin_required": (
                    "缺少经授权核对的舰队当前起点。", "The fleet's authorized current origin has not been established."),
            }
            for row in queries:
                if row["offer_count"]:
                    count = row["offer_count"]
                    lines.append(self.choose(f"本轮查询已返回{count}个移动报价，但未选入执行计划。",
                                             f"This query returned {count} movement offers, but none was selected into the execution plan."))
                elif row["reason"] == "fleet_observation_date_or_actor_differs_from_runtime" and row.get("comparison"):
                    comparison = row["comparison"]
                    if comparison["actor_matches"] is False:
                        lines.append(self.choose("当前运行库的玩家身份与舰队观测绑定不一致，没有提交移动。",
                                                 "The runtime actor does not match the fleet observation binding; no movement was submitted."))
                    else:
                        saved_date, runtime_date = comparison["saved_game_date"], comparison["runtime_game_date"]
                        lines.append(self.choose(f"观测未同步：存档日期为{saved_date}，运行库日期为{runtime_date}，没有提交移动。",
                                                 f"Observation is not synchronized: save date {saved_date}, runtime date {runtime_date}; no movement was submitted."))
                elif row["reason"] in reasons:
                    lines.append(self.choose(*reasons[row["reason"]]))
                elif row.get("proposed_target_count"):
                    lines.append(self.choose("已查询到存档候选，但未取得当前报价，不能作为可执行命令。",
                                             "Saved target proposals were queried, but no current quote was obtained; these are not executable orders."))
                elif row["status"] == "empty" and not row["reason"]:
                    lines.append(self.choose("本轮移动查询未返回报价，未记录具体拒绝原因。",
                                             "The movement query returned no offer and recorded no specific refusal reason."))
                else:
                    lines.append(self.choose("本轮移动查询未返回报价，具体原因尚未识别；原始诊断已保留。",
                                             "The movement query returned no offer; its reason is not yet recognized. The original diagnostic is retained."))
            return " ".join(lines)
        return " ".join([self.choose("本轮没有安排新任务。", "No new task was planned this window."),
                         *self.query_facts()])

    def conversation_facts(self, kind, *, tool_session=None, read_only=False, movement_feedback=None):
        if kind == "clarification":
            return self.choose("请明确要调动的舰队和目标星系。这条消息没有提交游戏命令。",
                               "Please identify the fleet and destination system. This message submitted no game command.")
        if kind == "query":
            text = self.wait_facts(tool_session=tool_session, read_only=read_only)
            return text.replace(self.choose("本轮未形成舰队移动计划。", "No fleet movement plan was formed this window."),
                                self.choose("本条是只读查询，没有创建或提交移动计划。", "This is a read-only query; no movement plan was created or submitted."), 1)
        actions = (movement_feedback or {}).get("actions", [])
        prefix = self.choose("本条是执行状态查询，没有提交新的游戏命令。", "This is an execution-status query; no new game command was submitted.")
        if not actions:
            return prefix + self.choose("当前帝国的近期执行记录中没有舰队移动提交。",
                                        " The empire's recent execution records contain no fleet movement submission.")
        latest = actions[0]
        state = latest.get("state")
        arrival = latest.get("arrival") or {}
        if arrival.get("requested_destination_reached") is True:
            text = self.choose("最近的移动已由存档确认抵达请求的目标。", "The latest movement has save evidence confirming arrival at the requested destination.")
        elif state in {"accepted", "dispatched", "submitted"}:
            text = self.choose("最近的移动请求已受理，抵达仍待存档确认。", "The latest movement request was accepted; arrival still awaits save confirmation.")
        elif state in {"failed", "rejected", "cancelled"}:
            text = self.choose(*{
                "failed": ("最近的移动请求失败，没有抵达的确认。", "The latest movement request failed; arrival is unconfirmed."),
                "rejected": ("最近的移动请求被拒绝，没有抵达的确认。", "The latest movement request was rejected; arrival is unconfirmed."),
                "cancelled": ("最近的移动请求已取消，没有抵达的确认。", "The latest movement request was cancelled; arrival is unconfirmed."),
            }[state])
        elif state == "unknown":
            text = self.choose("最近的移动结果未知，不会自动重发。", "The latest movement outcome is unknown and will not be resent automatically.")
        else:
            text = self.choose("已有移动执行记录，但当前证据未确认抵达请求的目标。", "A movement execution record exists, but current evidence does not confirm arrival at the requested destination.")
        return prefix + " " + text

    def audit(self):
        return {"name_fallbacks": list(self.name_audit.values()), "queries": list(self._query_proofs())}

    def render_task(self, task, facts, intent):
        title, text, _, _ = facts
        return task.model_copy(update={"title": title, "objective": self.with_intent(text, intent)})

    def with_intent(self, facts, intent):
        if intent is None:
            return facts
        return facts + self.choose(f" 这项安排旨在{intent}", f" The aim is to {intent[0].lower()}{intent[1:]}")
