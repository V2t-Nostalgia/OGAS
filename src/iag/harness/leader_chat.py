"""Scoped evidence and sentence checks for conversational Supreme Leader replies."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import json
import re

from iag.harness.context_policy import leader_chat_excerpt, leader_evidence_view
from iag.harness.economic_query import EconomicStateQueryProvider, QUERY
from iag.harness.leader_reply import numeric
from iag.harness.military_state import HyperlanePair, known_hyperlane_paths, military_tables
from iag.harness.player_explanation import PlayerNames, QUANTIFIERS
from iag.harness.player_language import PROSE_LABELS

SENTENCE_KINDS = ("fact", "judgment", "unknown", "proposal", "acknowledgment", "social")
ROLES = ("economy", "military", "diplomacy")
NUMBER = re.compile(r"(?<![\w.,]|[A-Z])[-+]?\d+(?:,\d{3})*(?:\.\d+)?".replace(r"\w", "a-zA-Z0-9_"))
CHINESE_NUMBER = re.compile(r"[零〇一二三四五六七八九十百两]+(?=\s*(?:支|艘|处|个|项|座|条|名|种|年|个月|月|跳))")
ENGLISH_NUMBER = re.compile(r"\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten)\b(?=\s+(?:[\w-]+\s+){0,3}(?:fleets?|ships?|colonies|colony|years?|months?|contacts?|starbases?|slots?|pacts?|jumps?))", re.I)
CN_DIGIT = dict(zip("零〇一二三四五六七八九两", (0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 2), strict=True))
EN_DIGIT = {word: i for i, word in enumerate("zero one two three four five six seven eight nine ten".split())}
DISPLAY_LEAK = re.compile(
    r"(?<![A-Za-z0-9_])(?:NAME_|tech_|building_|district_|zone_|shipclass_|SPEC_|PRESCRIPTED_)[A-Za-z0-9_.-]+"
    r"|(?<![A-Za-z0-9_])(?:[SQ]\d+(?:\.\d+)?|[\w]+_FLEET|[A-Fa-f\d]{24,})(?![A-Za-z0-9_])"
    r"|%[A-Z_]+%|\$[\w.-]+\$|\[(?:system|fleet|planet|colony|country):"
    r"|(?<![A-Za-z_])(?:[a-z]+_){1,}[a-z0-9]+(?![A-Za-z_])"
    r"|(?:\b(?:ID|ID:|planet|system|colony|country|zone)\s+|(?:编号|对象号|区域编号)\s*)\d{2,}",
    re.I,
)
TREND = re.compile(r"持续(?:增长|上升|下降|下滑)|逐月|同比|年年|去年以来|\b(?:trending|month over month|year over year|has been rising|has been falling)\b", re.I)
ABSOLUTE = re.compile(r"必将|注定|一定会|肯定会|保证能|\b(?:inevitably|guaranteed to|certain to|will definitely)\b", re.I)
CAUSE = re.compile(r"造成了|直接导致|直接降低|正是由于|必然导致|\b(?:was caused by|proved that|caused the|directly lowers)\b", re.I)
RANK = re.compile(r"最高|最低|最少|最多|最薄|最紧|最强|最弱|排名|\b(?:highest|lowest|largest|smallest|strongest|weakest|thinnest|least room|ranked)\b", re.I)
HOPS = re.compile(r"[0-9一二三四五六七八九十两]+\s*跳|\b(?:[0-9]+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:hyperlane\s+)?jumps?\b", re.I)
JUDGMENT = re.compile(
    r"我的(?:判断|建议|看法|取向|优先(?:事项|目标)|战略(?:方向|重点))|"
    r"我(?:会|倾向|认为|建议|看|暂|不主张)|优先|可以|值得|更稳妥|风险"
    r"|\b(?:my (?:assessment|judgment|priority|recommendation|direction|view|strategic (?:judgment|priority|direction|aim))"
    r"|i (?:would|think|judge|assess|intend|favor|prioriti[sz]e|suggest|recommend|expect|see|propose|consider|aim to)"
    r"|priority (?:is|remains|must be|should be)"
    r"|risk|could|may|should)\b", re.I,
)
SUFFICIENCY = re.compile(r"没有(?:紧迫|迫在眉睫的)(?:威胁|短缺|风险)|问题不在于当下的匮乏|(?:肯定|足以)守住|(?:不会遭到|不会受到)攻击|\b(?:no imminent (?:threat|shortage|risk)|enough to hold|safe from attack)\b", re.I)
SCOPE = re.compile(r"存档|这份记录|可见|观测|按目前|现有资料|\b(?:recorded|visible|current observation|this save|available evidence)\b", re.I)
LIMIT = re.compile(r"仍|未知|看不到|还需|待核|无法|不能|\b(?:unknown|unobserved|still need|cannot|no evidence)\b", re.I)
PROPOSAL_HORIZON = re.compile(r"(?:未来|接下来)\s*[\d零〇一二三四五六七八九十两]+\s*(?:个?月|年)|\b(?:over|in|for) the next (?:\d+|one|two|three|four|five|six|seven|eight|nine|ten) (?:years?|months?)\b", re.I)
CROSS_LEVEL = re.compile(r"(?:盈余|赤字|净额).{0,20}(?:来自|由.+(?:填补|弥补|覆盖|抵消))|\b(?:surplus|shortfall|deficit)\b.{0,50}\b(?:is (?:carried|covered|funded) by|comes from)\b", re.I)
ALL_MONTHLY_BALANCES = re.compile(
    r"\b(?:all|every)(?:\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten))?"
    r"(?:\s+(?:tracked|empire|resource|monthly|saved)){0,4}\s+(?:resources?|balances?)\s+"
    r"(?:have|has|are|is|run|runs|show|shows|remain|remains|stay|stays)\s+"
    r"(?:(?:saved|monthly|net|balances?)\s+)*(non[- ]?negative|positive|in surplus)\b"
    r"|(?:全部|所有|每种)\s*(?:[0-9一二三四五六七八九十]+种)?(?:跟踪的|帝国)?资源"
    r"(?:的)?(?:月净额|月度收支|净收入)(?:均|都)?(?:为|是)(非负|正值|盈余)", re.I,
)
FLEETS_WITH_KNOWN_LOCATION = re.compile(
    r"(?<!at least )(?<!at most )\b(\d+)(?:\s+of\s+(?:the\s+)?\d+)?"
    r"(?:\s+(?:controllable|mobile|military)){0,3}\s+fleets?\s+(?:have|has|with|are at)\s+"
    r"(?:a\s+)?(?:known|observed|recorded)\s+(?:system\s+)?locations?\b"
    r"|([0-9]+)\s*支(?:可调动的|机动)?舰队(?:的)?位置(?:已知|有记录)", re.I,
)
FLEET_REMAINDER_SYSTEMS = re.compile(
    r"\b(?:the )?(?:rest|remainder) of (?:the )?(?:mobile )?fleets?\b[^.;:]{0,90}"
    r"\bacross\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:observed\s+)?systems\b", re.I,
)
FLEETS_AT_SYSTEM = re.compile(
    r"\b(\d+)(?:\s+of\s+(?:the\s+)?\d+)?(?:\s+(?:controllable|mobile|military)){0,3}\s+fleets?\s+"
    r"(?:(?:are|is)\s+)?(?:concentrated|clustered|stationed|grouped|sit|reside)\s+(?:in|at)\s+", re.I,
)
CLOSED_BORDERS_WITH_NEIGHBORS = re.compile(
    r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:recorded\s+)?closed borders?\s+"
    r"(?:among|within)\s+(?:the\s+)?(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:contacts?|countries|empires)\s+(?:sharing borders|that (?:share|border))\b", re.I,
)


@dataclass(frozen=True)
class EvidenceRow:
    domain: str
    values: dict
    names: tuple[str, ...]
    complete: bool = False


def _records(content):
    """Each line is an independent response record. A corrupt line owns no text."""
    for line in str(content or "").splitlines():
        if not line.strip().startswith("{"):
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            yield value


def decode_draft(content):
    sentences, controls = [], {}
    for row in _records(content):
        if "text" in row:
            sentences.append(row)
        elif "direction" in row or "queries" in row:
            controls = row
    return {"sentences": sentences, "direction": controls.get("direction"), "queries": controls.get("queries")}


def decode_review(content):
    verdicts, extras, confirmed = {}, [], False
    for row in _records(content):
        if type(row.get("index")) is int:
            verdicts[str(row["index"])] = row
        elif isinstance(row.get("additional_sentence"), dict):
            extras.append(row["additional_sentence"])
        elif "confirm_direction" in row:
            confirmed = row["confirm_direction"] is True
    return {"verdicts": verdicts, "additional_sentences": extras, "confirm_direction": confirmed}


def decode_repairs(content):
    return {row["index"]: row.get("sentence") for row in _records(content) if type(row.get("index")) is int}

ORPHANED_CONTRAST = re.compile(
    r"^(?:不过|但是|然而|可是|尽管如此|话虽如此|但(?!凡|愿))\s*[,，、:：]?\s*"
    r"|^(?:however|but|nevertheless|nonetheless|that said|on the other hand)\b\s*[,;:]?\s*"
    r"|^still,\s*", re.I,
)
GENERAL_LIMIT = re.compile(
    r"^(?:需要说明|需要强调|这个判断(?:的边界|的局限)|以上只|这(?:份|个)存档只|"
    r"这(?:些|里)只是|这(?:并)?不代表|仅凭(?:这份|这次)|目前的观测范围有限)"
    r"|^(?:this (?:is (?:only|just)|does not|alone does not)|these (?:are (?:only|just)|do not)|"
    r"the evidence limits|the usual caveat|as a reminder|keep in mind)\b", re.I,
)


def render_reviewed_chat(names, approved, audited):
    """Repair transitions that pointed to a removed sentence."""
    dropped = {row["index"] for row in audited if row["status"] == "suppressed"}
    paragraphs = []
    for index, sentence in approved:
        text = sentence["text"].strip()
        if index - 1 in dropped:
            text, removed = ORPHANED_CONTRAST.subn("", text, count=1)
            if removed and not names.zh:
                text = text[:1].upper() + text[1:]
        if text:
            paragraphs.append(text)
    if not paragraphs or (dropped and len(paragraphs) <= 2
                          and all(GENERAL_LIMIT.match(text) for text in paragraphs)):
        return names.choose("根据目前的观测，我还看不到足够的信息来回答这个问题。",
                            "I can't see enough in the current observation to answer that question.")
    return ("" if names.zh else " ").join(paragraphs)


def chinese_number(text):
    if "百" in text:
        left, _, right = text.partition("百")
        return 100 * CN_DIGIT[left or "一"] + (chinese_number(right.lstrip("零〇")) if right.lstrip("零〇") else 0)
    if "十" in text:
        left, _, right = text.partition("十")
        return 10 * CN_DIGIT[left or "一"] + (CN_DIGIT[right] if right else 0)
    return int("".join(str(CN_DIGIT[char]) for char in text))


def quantities(text):
    yield from (Decimal(value.replace(",", "")) for value in NUMBER.findall(text))
    for match in CHINESE_NUMBER.finditer(text):
        value = match[0]
        if re.fullmatch(r"[一二三四五六七八九两]?百(?:[零〇]?[一二三四五六七八九]?(?:十[一二三四五六七八九]?)?)?|[一二三四五六七八九两]?十[一二三四五六七八九]?|[零〇一二三四五六七八九两]+", value):
            yield Decimal(chinese_number(value))
    yield from (Decimal(EN_DIGIT[word.lower()]) for word in ENGLISH_NUMBER.findall(text))


def values_in(value):
    if numeric(value):
        yield Decimal(str(value))
    elif isinstance(value, dict):
        for child in value.values():
            yield from values_in(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from values_in(child)


def rounded_match(shown, saved):
    """Round to the literal precision, including an integer if displayed without decimals."""
    scale = Decimal(1).scaleb(shown.as_tuple().exponent)
    if shown == 0 or saved == 0:
        return shown == saved
    # A deficit or decrease can be reported as a positive magnitude. The
    # evidence reviewer still checks sign, unit, scope and the subject of the clause.
    return abs(abs(shown) - abs(saved)) <= scale / 2


def has_name(text, name):
    flexible = r"\s*".join(re.escape(part) for part in name.split())
    if name.isascii():
        return re.search(rf"(?<![A-Za-z]){flexible}(?![A-Za-z])", text, re.I) is not None
    # Mixed-script saved names such as 科研-I and 科研-II are distinct.
    suffix = r"(?![A-Za-z0-9])" if name and name[-1].isascii() and name[-1].isalnum() else ""
    return re.search(flexible + suffix, text, re.I) is not None


class LeaderChatEvidence:
    def __init__(self, observation, rules, question, directives, registry=None, *, strategic=None, department_reports=None):
        self.observation = observation
        self.rules = rules
        self.names = PlayerNames(observation, rules)
        self.registry = registry
        self.rows = {}
        self._next_ref = 1
        self._add("operator", {"question": question, "standing_instructions": directives,
                               "quoted_quantities": [float(n) for n in quantities(question)]})
        self._add("coverage", {
            "date": observation.game_date, "snapshot_count": 1,
            "limits": ["No prior construction or fleet-order history, ruler reasoning, foreign internal employment, "
                       "future event outcomes or complete enemy forces and approach routes in this save projection.",
                       "Observed absence of sensor contacts is not safety. Budget reports a saved monthly flow, "
                       "not future trend or adequacy for unspecified spending.",
                       "Colony crime and stability are saved scores, not percentage rates. "
                       "Amenities balance means 舒适度结余 in Chinese, never 宜居度. No habitability is supplied. "
                       "Local and empire-level net balances do not explain the source of an empire surplus. "
                       "A saved hyperlane route gives topology, not passage or travel time.",
                       "A fleet display ordinal belongs to its name, not its ID. Never infer adjacency from contact."]})
        self._add("governance", {
            "economy": "The Economy Department decides research choices, production, reserves and construction. "
                       "There is no independent Research Department.",
            "military": "The Military Department decides fleet deployment and defense operations.",
            "diplomacy": "The Diplomacy Department decides diplomatic actions.",
            "operator_and_leader": "An authenticated player's confirmed directive becomes standing guidance for the "
            "named department. It informs its next review. The Leader sets priorities and does not execute game orders.",
        })
        self._build(observation.state.get("domains", {}))
        strategic = strategic or {}
        domains = strategic.get("domains", {})
        if colonies := domains.get("economy", {}).get("colony_conditions"):
            self._add("colony_conditions", colonies, complete=True)
        if military := domains.get("military"):
            locations = [{"system": self.names.system(row["system_id"]), "fleet_count": row["fleet_count"],
                          "sum_of_observed_power": row["sum_of_observed_power"]}
                         for row in military.get("fleet_locations", []) if row["system_id"] in self.names.systems]
            overview = {key: value for key, value in military.items() if key != "fleet_locations"}
            total, unlocated = overview.get("controllable_mobile_fleets"), overview.get("fleet_locations_unknown")
            if numeric(total) and numeric(unlocated):
                overview["fleets_with_recorded_location"] = total - unlocated
            self._add("military_overview", {**overview, "locations_by_observed_power": locations},
                      [row["system"] for row in locations], complete=True)
        if war_and_contacts := domains.get("diplomacy"):
            overview = {key: value for key, value in war_and_contacts.items()
                        if key not in {"salient_contacts", "contact_evidence", "contacts_omitted_from_named_sample"}}
            contacts = observation.state.get("domains", {}).get("diplomacy", {}).get("contacts")
            if isinstance(contacts, list):
                overview["observed_closed_borders_with_neighbors"] = sum(
                    row.get("borders") is True and row.get("closed_borders") is True for row in contacts)
            self._add("diplomatic_overview", overview, complete=True)
        if records := strategic.get("decision_records"):
            self._add("decision_records", records)
        if trends := strategic.get("endpoint_changes"):
            self._add("endpoint_changes", trends)
        if department_reports:
            self._add("department_reports", department_reports)
        self.rows = leader_chat_excerpt(self.rows, question, has_name)

    def _add(self, domain, values, names=(), *, complete=False):
        ref = f"S{self._next_ref}"
        self._next_ref += 1
        labels = tuple(dict.fromkeys(label for label in names if isinstance(label, str) and label and not DISPLAY_LEAK.search(label)))
        self.rows[ref] = EvidenceRow(domain, values, labels, complete)
        return ref

    def _label(self, kind, key):
        if not key:
            return None
        display = self.names.label(kind, key)
        if kind == "resource" and display == key:
            labels = PROSE_LABELS.get(key)
            if key == "sr_living_metal":
                labels = ("活体金属", "living metal")
            if labels:
                display = self.names.choose(*labels)
        return display if display and not DISPLAY_LEAK.search(display) else None

    def _build(self, domains):
        econ = domains.get("economy", {})
        monthly = econ.get("country", {}).get("monthly_balance") or {}
        stock = econ.get("country", {}).get("stockpile") or {}
        resources = {key: name for key in sorted(monthly.keys() | stock.keys())
                     if key != "research_total" and (name := self._label("resource", key))}
        for key, name in resources.items():
            self._add("resource", {"name": name, "saved_monthly_net": monthly.get(key), "stock": stock.get(key)}, (name,))
        observed_balances = [monthly[key] for key in resources if numeric(monthly.get(key))]
        self._add("budget_scope", {"tracked_count": len(resources), "observed_monthly_balances": len(observed_balances),
                                   "number_of_observed_negative_balances": sum(value < 0 for value in observed_balances),
                                   "number_of_observed_positive_balances": sum(value > 0 for value in observed_balances),
                                   "tracked": list(resources.values())}, resources.values(), complete=True)

        military = domains.get("military", {})
        systems = dict(sorted(self.names.systems.items()))
        system_names = {key: self.names.system(key) for key in systems}
        planet_systems = {planet: key for key, row in systems.items() for planet in row.get("planet_ids", [])}
        colony_names, capitals = [], []
        for planet in sorted(econ.get("planets", []), key=lambda row: row["colony_id"]):
            name = self.names.colony(planet["colony_id"])
            colony_names.append(name)
            metrics = planet.get("metrics", {})
            system = system_names.get(planet_systems.get(planet.get("planet_id")))
            designation = metrics.get("final_designation") or metrics.get("designation")
            capital = designation == "col_capital" if designation else None
            if capital and system:
                capitals.append(planet_systems[planet["planet_id"]])
            queue = planet.get("construction") or {}
            queued = [label for item in queue.get("pending_items", [])
                      if (label := self._label("building", item.get("building_id")))]
            buildings = [label for zone in planet.get("zones", []) for item in zone.get("buildings", [])
                         if (label := self._label("building", item.get("type")))]
            local_net = metrics.get("resource_profit") or {}
            profit = {label: local_net[key] for key, label in resources.items() if key in local_net}
            self._add("colony", {"name": name, "system": system, "capital": capital,
                                 "stability": metrics.get("stability"), "crime": metrics.get("crime"),
                                 "amenities_balance_raw": metrics.get("free_amenities_raw"),
                                 "recorded_jobs_open": metrics.get("free_jobs_estimate"),
                                 "unemployment_estimate": metrics.get("unemployed_pops_estimate"),
                                 "local_net": profit, "pending_construction_count": queue.get("queue_depth"),
                                 "queued_buildings": queued, "built_buildings": sorted(set(buildings))},
                      [name, system, *profit, *queued, *sorted(set(buildings))])
        if "planets" in econ:
            self._add("colony_scope", {"owned_colonies": len(colony_names), "names": colony_names}, colony_names, complete=True)

        fleet_groups = Counter()
        fleet_refs, fleet_system_ids = [], set()
        unlocated = 0
        for row in sorted(military.get("fleets", []), key=lambda row: row["fleet_id"]):
            if (row.get("ship_class") != "shipclass_military" or row.get("player_controllable") is not True
                    or row.get("stationary_installation") is not False):
                continue
            name = self.names.fleet(row["fleet_id"])
            system_id = row.get("movement", {}).get("current_system_id")
            system = system_names.get(system_id)
            unlocated += system_id is None
            display_system = system
            if system:
                fleet_system_ids.add(system_id)
            elif system_id is not None:
                display_system = ("Unknown name: the saved fleet has a system reference, "
                                  "but no matching system row is in this observation.")
            sizes = row.get("ship_size_evidence", {})
            types = [label for key in sorted(sizes.get("sizes", [])) if (label := self._label("ship_size", key))]
            fleet_groups[system] += 1
            fleet_refs.append(self._add("fleet", {"name": name, "system": display_system,
                                                  "ship_count": row.get("ship_count"), "ship_types": types,
                                                  "all_ship_types_known": sizes.get("complete"),
                                                  "saved_power": row.get("military_power"),
                                                  "needs_repair": row.get("needs_repair"),
                                                  "has_current_order": row.get("has_current_order")},
                                         (name, system, *types)))
        if "fleets" in military:
            groups = {name: count for name, count in fleet_groups.items() if name}
            powers = [self.rows[f].values["saved_power"] for f in fleet_refs]
            self._add("fleet_scope", {"controllable_mobile_military": len(fleet_refs), "by_system": groups,
                                     "locations_unknown": unlocated, "fleet_refs": fleet_refs,
                                     "fleets_with_recorded_location": len(fleet_refs) - unlocated,
                                     "all_have_power": all(numeric(x) for x in powers)},
                      groups, complete=True)
        if len(set(capitals)) == 1 and fleet_system_ids:
            origin = capitals[0]
            tables, _ = military_tables(military, self.observation.country_id)
            for route in known_hyperlane_paths(tables, [
                HyperlanePair(source_system_id=origin, target_system_id=target)
                for target in sorted(fleet_system_ids) if target != origin
            ]):
                path = route["path"]
                if path:
                    names = [system_names[key] for key in path]
                    self._add("saved_hyperlane_route", {"from": names[0], "to": names[-1], "path": names,
                                                       "observed_hyperlane_hops": len(path) - 1,
                                                       "passage_and_travel_time": (
                                                           "Unknown: the saved graph records topology only."
                                                       )}, names)

        by_fleet = self.names.fleets
        stations = military.get("owned_starbases", [])
        for station in sorted(stations, key=lambda row: (row.get("starbase_index") or -1,
                                                          row.get("system_id") or -1,
                                                          row.get("station_fleet_id") or -1)):
            if station.get("level") == "starbase_level_outpost":
                continue
            system = system_names.get(station.get("system_id"))
            level_key = station.get("level")
            level = self._label("starbase_level", level_key.replace("starbase_level_", "starbase_", 1) if level_key else None)
            power = by_fleet.get(station.get("station_fleet_id"), {}).get("military_power")
            self._add("owned_starbase", {"system": system, "level": level, "saved_power": power}, (system, level))
        if "systems" in military:
            for ident, row in systems.items():
                coords = row.get("galactic_position", {})
                neighbors = [system_names[key] for key in row.get("hyperlane_neighbors", []) if key in system_names]
                self._add("system", {"name": system_names[ident], "position": coords, "known_direct_links": neighbors,
                                     "fully_surveyed": row.get("fully_surveyed_by_owner"), "owned": row.get("owned_by_owner")},
                          (system_names[ident], *neighbors))
        diplomacy = domains.get("diplomacy", {})
        contacts = diplomacy.get("contacts", [])
        if "contacts" in diplomacy:
            self._add("contact_scope", {"records": len(contacts),
                                       "marked_hostile": sum(row.get("hostile") is True for row in contacts),
                                       "active_war_records": len(wars) if isinstance(wars := diplomacy.get("active_war_ids"), list) else None,
                                       "sensor_contact_records": military.get("attack_target_summary", {}).get("current_sensor_contacts"),
                                       "agreement_coverage": diplomacy.get("agreement_evidence")}, complete=True)
        for row in sorted(contacts, key=lambda row: row["country_id"]):
            name = row.get("name")
            if not name or name.isdecimal() or DISPLAY_LEAK.search(name):
                name = None
            self._add("contact", {"name": name, **{key: row.get(key) for key in
                      ("hostile", "borders", "commercial_pact", "research_agreement", "observed_war_opponent")}}, (name,))
        slots = []
        for field, row in sorted(domains.get("research", {}).get("fields", {}).items()):
            label = self._label("research_area", field.upper())
            current = self._label("technology", (row.get("current") or {}).get("technology_id"))
            if label:
                status = row.get("slot_status")
                slots.append({"field": label, "status": status,
                              "current": "No current project: the saved slot is empty." if status == "empty" else current})
        if slots:
            self._add("research", {"slots": slots, "observed_empty": sum(s["status"] == "empty" for s in slots)},
                      [item for slot in slots for item in (slot["field"], slot["current"])], complete=True)

    def packet(self):
        return {ref: {"domain": row.domain, "data": leader_evidence_view(row.values),
                      "names": row.names, "complete_for_listed_scope": row.complete}
                for ref, row in self.rows.items()}

    def review_packet(self, sentences, added):
        packet = self.packet()
        refs = {"S1", "S2", "S3", *added}
        for item in sentences:
            if not isinstance(item, dict):
                continue
            if isinstance(cited := item.get("evidence_refs"), list):
                refs.update(ref for ref in cited if isinstance(ref, str))
            if isinstance(text := item.get("text"), str):
                refs.update(ref for ref, row in self.rows.items()
                            if any(has_name(text, name) for name in row.names))
        return {ref: value for ref, value in packet.items() if ref in refs}

    def tool_catalog(self):
        if self.registry is None or not any(
            tool.application_id == "economy_governance" and tool.domain == "economy"
            for tool in self.registry.catalog(self.observation.session_id, self.observation.country_id)
        ):
            return {}
        return {
            QUERY: {
                "queries": [{"dataset": "colonies | empire_resources", "select": ["field"],
                             "where": [{"field": "field", "op": "eq | gt | lt | is_known", "value": "optional"}],
                             "window": {"limit": 12}}],
                "hint": "Pinned economy query. Budget: resource, stockpile, monthly_balance. Colonies: name, stability, crime, "
                        "unemployed_pops, queue_depth. The snapshot identity is bound by the platform.",
            },
        }

    def run_queries(self, queries):
        if not isinstance(queries, list) or not queries or not self.tool_catalog():
            return {}
        provider = EconomicStateQueryProvider(self.registry, self.observation)
        receipts = {}
        for item in queries[:2]:
            if not isinstance(item, dict) or item.get("name") != QUERY or not isinstance(item.get("arguments"), dict):
                continue
            try:
                arguments = item["arguments"]
                raw = provider.invoke(session_id=self.observation.session_id, country_id=self.observation.country_id,
                                      name=QUERY, arguments=arguments)
            except (ValueError, KeyError) as error:
                receipts[f"rejected_{len(receipts)+1}"] = {"reason": str(error)}
                continue
            for result in raw["results"]:
                ref = self._add("scoped_economy_query", {"query": arguments, "result": result})
                receipts[ref] = {"tool": QUERY, "snapshot_id": raw["snapshot_id"]}
        return receipts

    def check(self, sentence):
        issue = self.check_issue(sentence)
        return issue["code"] if issue else None

    def check_issue(self, sentence, *, first_refs=None, first_only=False):
        """Return the failed check and the exact input needed to correct it."""
        if not isinstance(sentence, dict):
            return {"code": "invalid_sentence"}
        text, kind, refs = (sentence.get(key) for key in ("text", "kind", "evidence_refs"))
        if not isinstance(text, str) or not text.strip() or len(text) > 650 or kind not in SENTENCE_KINDS:
            return {"code": "invalid_sentence"}
        if "\n" in text or DISPLAY_LEAK.search(text):
            return {"code": "internal_key_or_reference_in_text"}
        if not isinstance(refs, list):
            return {"code": "unknown_evidence_reference"}
        if invalid := [ref for ref in refs if not isinstance(ref, str) or ref not in self.rows]:
            return {"code": "unknown_evidence_reference", "invalid_refs": invalid}
        later = [ref for ref in refs if ref not in first_refs] if first_refs is not None else []
        if first_only and later:
            return {"code": "reference_outside_first_packet", "later_refs": later}
        cited = [self.rows[ref] for ref in refs]
        if kind not in ("social", "proposal") and not cited:
            return {"code": "missing_evidence"}
        if len(refs) > 12:
            return {"code": "too_many_evidence_references"}
        if ABSOLUTE.search(text) and kind != "unknown":
            return {"code": "future_certainty"}
        if kind == "fact" and TREND.search(text):
            return {"code": "single_snapshot_is_not_trend_evidence"}
        if kind in ("fact", "judgment") and CAUSE.search(text):
            return {"code": "causal_conclusion_from_snapshot"}
        if kind in ("fact", "judgment") and CROSS_LEVEL.search(text) and any(r.domain == "colony" for r in cited):
            return {"code": "local_figures_do_not_explain_empire_balance"}
        if kind in ("fact", "judgment") and any(r.domain == "colony" for r in cited):
            if re.search(r"宜居度|犯罪率|\bhabitability\b", text, re.I) and list(quantities(text)):
                return {"code": "incorrect_colony_metric_or_unit"}
        if kind in ("fact", "judgment") and any(r.domain in ("resource", "budget_scope") for r in cited):
            if re.search(r"库存偏低|储备偏低|\b(?:low stockpile|stockpile is low|thin reserves)\b", text, re.I):
                return {"code": "stock_level_needs_a_demand_benchmark"}
            if RANK.search(text) and (sum(r.domain == "resource" for r in cited) > 1
                                      or any(r.domain == "budget_scope" for r in cited)):
                return {"code": "incomparable_resource_units"}
        if match := ALL_MONTHLY_BALANCES.search(text):
            scope = next((row.values for row in cited if row.domain == "budget_scope"), None)
            nonnegative = (match[1] or match[2]).lower().startswith(("non", "非负"))
            if (scope is None or scope["observed_monthly_balances"] != scope["tracked_count"]
                    or (scope["number_of_observed_negative_balances"] != 0 if nonnegative
                        else scope["number_of_observed_positive_balances"] != scope["tracked_count"])):
                return {"code": "budget_balance_scope_not_supported",
                        "requirement": "Cite budget_scope for all-resource balance claims. Every tracked resource "
                                       "needs a recorded balance with the claimed sign. With unknown balances, "
                                       "state the observed count or name the resources with recorded values."}
        if match := FLEETS_WITH_KNOWN_LOCATION.search(text):
            claimed_count = match[1] or match[2]
            counts = {row.values["fleets_with_recorded_location"] for row in cited
                      if row.domain in ("fleet_scope", "military_overview") and "fleets_with_recorded_location" in row.values}
            if int(claimed_count) not in counts:
                return {"code": "fleet_location_count_outside_citations", "claimed_count": claimed_count, "checked_refs": refs,
                        "requirement": "Use fleets_with_recorded_location for the total. Other located fleets "
                                       "exclude the ones already in that row's displayed groups."}
        if FLEET_REMAINDER_SYSTEMS.search(text):
            return {"code": "fleet_remainder_system_count_not_in_scope",
                    "requirement": "A sample of the largest fleet concentrations gives no count of the systems "
                                   "where the remaining fleets are located. Describe the listed groups directly."}
        if issue := self._group_count_issue(text, cited, refs):
            return issue
        if kind == "fact" and any(r.domain == "research" for r in cited):
            if re.search(r"科研.{0,8}没有投入|研究这条线.{0,8}没有投入|科技投入尚未展开|\bno research investment\b", text, re.I):
                return {"code": "empty_slots_do_not_establish_spending"}
        if HOPS.search(text) and not any(r.domain == "saved_hyperlane_route" for r in cited):
            return {"code": "hop_count_requires_a_route"}
        if kind == "fact" and re.search(r"其他各星港|所有其他星港|all other (?:listed )?starports", text, re.I):
            return {"code": "starport_universal_needs_each_observed_starport"}
        if kind == "fact" and (RANK.search(text) or QUANTIFIERS.search(text)):
            if not any(r.complete for r in cited):
                return {"code": "missing_exhaustive_scope"}
            if RANK.search(text) and re.search(r"(?:民生(?:指标)?)?最弱的(?:一|两)处|weakest overall|worst quality of life", text, re.I):
                return {"code": "compound_rank_has_no_defined_metric"}
        if SUFFICIENCY.search(text) and kind != "unknown":
            if kind != "judgment" or not (JUDGMENT.search(text) and SCOPE.search(text) and LIMIT.search(text)):
                return {"code": "judgment_needs_observed_scope_and_limit"}
        if kind == "judgment" and not JUDGMENT.search(text):
            return {"code": "judgment_needs_explicit_voice",
                    "requirement": "Phrase a priority, recommendation, or assessment as a judgment. "
                                   "Use natural phrasing such as 'My priority is' or 'I recommend'."}

        names = {name for row in self.rows.values() for name in row.names if len(name) > 1}
        allowed = {name for row in cited for name in row.names}
        phone = re.sub(r"\s+", "", text)
        for name in sorted(names, key=len, reverse=True):
            if not has_name(phone if not name.isascii() else text, name):
                continue
            if name not in allowed and not (kind in ("acknowledgment", "unknown", "proposal", "judgment")
                                            and any(r.domain == "operator" and has_name(r.values["question"], name) for r in cited)):
                return {"code": "name_outside_citations"}
            # Numbers embedded in a proven name are part of the name, not a quantity.
            if any(char.isdigit() for char in name):
                text = re.sub(r"\s*".join(re.escape(part) for part in re.split(r"\s+|(?<=\D)(?=\d)|(?<=\d)(?=\D)", name)),
                              "", text, flags=re.I)
        numbers = [value for row in cited if kind != "fact" or row.domain != "operator"
                   for value in values_in(row.values)]
        if any(row.domain == "coverage" for row in cited):
            text = text.replace(self.observation.game_date, "")
        if kind in ("proposal", "judgment"):
            # A proposed planning horizon is an intention. Forecasts and actual dates still need evidence.
            text = PROPOSAL_HORIZON.sub("", text)
        claimed = list(quantities(text))
        if claimed and later:
            return {"code": "quantity_requires_first_packet_citations", "later_refs": later}
        if missing := [str(shown) for shown in claimed if not any(rounded_match(shown, actual) for actual in numbers)]:
            return {"code": "quantity_outside_citations", "unsupported_quantities": missing, "checked_refs": refs}
        return None

    @staticmethod
    def _group_count_issue(text, cited, refs):
        for match in FLEETS_AT_SYSTEM.finditer(text):
            groups = {name: total for row in cited if row.domain == "fleet_scope"
                      for name, total in row.values["by_system"].items()}
            groups.update((entry["system"], entry["fleet_count"])
                          for row in cited if row.domain == "military_overview"
                          for entry in row.values.get("locations_by_observed_power", []))
            location = text[match.end():]
            for name in sorted(groups, key=len, reverse=True):
                label = name.removeprefix("NAME_").replace("_", " ")
                if re.match(rf"{re.escape(label)}\b", location, re.I):
                    if int(match[1]) != groups[name]:
                        return {"code": "fleet_group_count_outside_citations", "claimed_count": match[1],
                                "recorded_count": groups[name], "system": label, "checked_refs": refs}
                    break
        if match := CLOSED_BORDERS_WITH_NEIGHBORS.search(text):
            count = int(match[1]) if match[1].isdecimal() else EN_DIGIT[match[1].lower()]
            if not any(row.domain == "diplomatic_overview"
                       and row.values.get("observed_closed_borders_with_neighbors") == count for row in cited):
                return {"code": "contact_overlap_outside_citations", "claimed_count": count, "checked_refs": refs,
                        "requirement": "Separate counts of closed borders and neighbors do not establish overlap. "
                                       "Use observed_closed_borders_with_neighbors or report the counts separately."}
        return None

