"""Render a leader's evidence choices as a player-facing paragraph."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import re

from iag.harness.player_explanation import PlayerNames, QUANTIFIERS


CAUSAL = re.compile(r"因为|所以|导致|造成|使得|归因于|从而|因此|\b(?:because|caused?|therefore|hence|results? in)\b", re.I)
CERTAINTY = re.compile(r"必然|一定会|肯定会|必将|保证|注定|\b(?:will|guarantee[ds]?|certainly|inevitably)\b", re.I)
TOPICS = ("strategy", "priority", "resources", "defense", "diplomacy", "research", "colonies", "unknown")
DEPARTMENTS = ("economy", "military", "diplomacy")
SENTENCE_LIMIT = 2
BUDGET_RESOURCES = (
    "energy", "minerals", "food", "consumer_goods", "alloys", "unity", "influence",
    "volatile_motes", "exotic_gases", "rare_crystals", "sr_living_metal", "sr_zro", "sr_dark_matter", "nanites",
    "biomass", "willpower",
)
PLAYER_REPLY_SCHEMA = {
    "topic": "strategy | priority | resources | defense | diplomacy | research | colonies | unknown",
    "focus_ref": "one of the available department evidence references, or null",
    "sentences": [{"text": "Copy one approved closing sentence verbatim or omit it.",
                   "evidence_refs": ["its exact observation reference"]}],
}


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def format_number(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".") if abs(value) >= 0.01 else f"{value:.4g}"


@dataclass(frozen=True)
class LeaderEvidence:
    name: str
    observation: dict
    fact: str
    advice: str
    brief: str = ""


class LeaderReply:
    def __init__(self, observation, rules):
        self.names = PlayerNames(observation, rules)
        self.choose = self.names.choose
        self.observation = observation
        self.rows = {}
        domains = observation.state.get("domains", {})
        economy = domains.get("economy", {})
        self._budget(economy.get("country", {}))
        self._military(domains.get("military", {}))
        self._diplomacy(domains.get("diplomacy", {}))
        self._research(domains.get("research", {}))
        if isinstance(planets := economy.get("planets"), list):
            count = len(planets)
            self._add("colonies", {"colony_ids": sorted(row["colony_id"] for row in planets)},
                      self.choose(f"这份存档记录了{count}处己方殖民地。",
                                  f"The save records {count} {'colony' if count == 1 else 'colonies'} under our control."),
                      self.choose("我建议先核对殖民地的建设需求和现有队列。",
                                  "I would check what the colonies need and what is already queued."))

    def _add(self, name, observation, fact, advice, brief=""):
        self.rows[f"S{len(self.rows) + 1}"] = LeaderEvidence(name, observation, fact, advice, brief)

    def _budget(self, country):
        monthly = country.get("monthly_balance") or {}
        stock = country.get("stockpile") or {}
        observed = {key: monthly[key] for key in BUDGET_RESOURCES if numeric(monthly.get(key))}
        if not observed:
            return
        deficit = [key for key, amount in observed.items() if amount < 0]
        if deficit:
            details = []
            for key in deficit:
                label = self.names.label("resource", key)
                amount = format_number(-observed[key])
                inventory = format_number(stock[key]) if numeric(stock.get(key)) else None
                details.append(self.choose(
                    f"{label}净减少约{amount}" + (f"，库存约为{inventory}" if inventory is not None else ""),
                    f"{label} fell by about {amount} net" + (f", against about {inventory} in stock" if inventory is not None else ""),
                ))
            fact = self.choose(f"按存档记录的月度收支，{'，另外'.join(details)}。",
                               f"In the recorded monthly budget, {' and '.join(details)}.")
            brief = fact
            advice = self.choose("我建议请经济部复查赤字项目的收支，再决定是否调整产出或留存库存。",
                                 "I would ask Economy to review the items running a deficit before deciding how to adjust production or reserves.")
        else:
            brief = self.choose("本次核对的资源月度收支没有显示赤字。",
                                "The monthly balances we can compare show no deficit.")
            fact = brief
            reserves = [(self.names.label("resource", key), format_number(stock[key]))
                        for key in ("minerals", "alloys") if key in observed and numeric(stock.get(key))]
            if reserves:
                fact += self.choose("库存仍需和具体开支对照，例如存档里约有" +
                                    "、".join(f"{value} {label}" for label, value in reserves) + "。",
                                    " We still need to compare each expense with available stock, including about " +
                                    " and ".join(f"{value} {label}" for label, value in reserves) + ".")
            else:
                fact += self.choose("是否短缺还要看具体开支。", " A specific expense could still exceed our reserves.")
            advice = self.choose("我建议让经济部先核对备用库存，再安排研究与建设的投入。",
                                 "I would ask Economy to check reserves before committing to research and construction spending.")
        self._add("economy", {"monthly_balance": observed, "stockpile": {k: stock[k] for k in observed if k in stock}},
                  fact, advice, brief)

    def _military(self, military):
        if not isinstance(rows := military.get("fleets"), list):
            return
        own = sorted((row for row in rows if row.get("ship_class") == "shipclass_military"
                      and row.get("player_controllable") is True and row.get("stationary_installation") is False),
                     key=lambda row: row["fleet_id"])
        count = len(own)
        fact = self.choose(f"存档中有{count}支可调动的己方军事舰队。",
                           f"The save records {count} controllable military {'fleet' if count == 1 else 'fleets'}.")
        brief = fact
        # Rank only within the complete list of these observed fleets, and only when each has a reported value.
        ranked = own and all(numeric(row.get("military_power")) for row in own)
        if ranked:
            lead = max(own, key=lambda row: row["military_power"])
            fleet, power = self.names.fleet(lead["fleet_id"]), format_number(lead["military_power"])
            system_id = lead.get("movement", {}).get("current_system_id")
            system = self.names.system(system_id) if system_id in self.names.systems else None
            tied = sum(row["military_power"] == lead["military_power"] for row in own) > 1
            rank = self.choose("并列最高" if tied else "最高", "ties for the highest" if tied else "has the highest")
            fact += self.choose(
                f"其中{fleet}的记录战力{rank}，约为{power}" + (f"，位置在{system}。" if system else "。"),
                f" Among them, {fleet} {rank} recorded power, about {power}" + (f", and is at {system}." if system else "."),
            )
        self._add("military", {"fleets": [{"fleet_id": row["fleet_id"], "military_power": row.get("military_power"),
                                          "system_id": row.get("movement", {}).get("current_system_id")} for row in own],
                               "strength_ranking_complete": bool(ranked)},
                  fact, self.choose("我建议让军事部复查家园方向的防务和增援路线。",
                                    "I would ask Military to review home defenses and reinforcement routes."), brief)

    def _diplomacy(self, diplomacy):
        if not isinstance(contacts := diplomacy.get("contacts"), list):
            return
        count = len(contacts)
        self._add("diplomacy", {"contact_count": count, "agreement_evidence": diplomacy.get("agreement_evidence")},
                  self.choose(f"存档记录了{count}个外交接触对象。仅凭接触记录无法判断邻接关系或是否有协定。",
                              f"The save records {count} diplomatic {'contact' if count == 1 else 'contacts'}. "
                              "A contact entry does not establish adjacency or an agreement."),
                  self.choose("我建议让外交部先核对接触关系与已有协定记录，再考虑新承诺。",
                              "I would have Diplomacy check contacts and any available agreement records before considering new commitments."))

    def _research(self, research):
        fields = research.get("fields") or {}
        observed = {key: fields[key].get("slot_status") for key in ("physics", "society", "engineering") if key in fields}
        empty = [self.names.label("research_area", key.upper()) for key, status in observed.items() if status == "empty"]
        active = {key: tech for key, status in observed.items() if status == "selected"
                  and (tech := (fields[key].get("current") or {}).get("technology_id"))}
        if not empty and not active:
            return
        brief = (self.choose(f"{'、'.join(empty)}的研究栏还空着。",
                             f"The saved research slots in {', '.join(empty)} are still empty.") if empty else "")
        fact = brief
        if active:
            labels = [self.names.label("technology", tech) for tech in active.values()]
            fact += self.choose(f"存档里正在研究{'、'.join(labels)}。",
                                f"{' ' if fact else ''}The save shows current research on {', '.join(labels)}.")
        self._add("research", {"slot_status": observed, "current_technologies": active}, fact,
                  self.choose("我建议让经济部复查可选研究，再依照帝国预算安排研究方向。",
                              "I would ask Economy to review the available research and choose priorities around the empire's budget."), brief)

    def instruction(self, question):
        ledger = {ref: {"domain": row.name, "fact": row.fact, "approved_closing": row.advice}
                  for ref, row in self.rows.items()}
        return (
            "Return a player_reply alongside the internal strategic directive. The platform will write the answer, "
            "using only the following pinned save evidence. Select topic matching the player's main question. "
            "Use strategy for a strategic overview and multi-year priorities; priority for which department to watch; "
            "resources for shortages; defense for fleet sufficiency. Use unknown for a requested fact or detail "
            "not in the ledger. For a scheduled review use strategy. For strategy or priority choose one applicable "
            "department focus_ref. You may select up to two useful closing sentences verbatim from the cited row(s). "
            "Prefer one relevant closing; do not send extra prose, names, numbers or claims. A type of evidence "
            "does not establish an unrecorded event, causation, or future outcome.\n"
            + json.dumps({"question": question, "player_language": self.names.locale, "evidence": ledger},
                         ensure_ascii=False, separators=(",", ":"))
        )

    def select(self, raw, *, review):
        value = raw if isinstance(raw, dict) else {}
        topic = "strategy" if review else value.get("topic")
        topic = topic if topic in TOPICS else "unknown"
        focus_ref = value.get("focus_ref")
        focus = self.rows.get(focus_ref) if isinstance(focus_ref, str) else None
        if not focus or focus.name not in DEPARTMENTS:
            focus_ref = next((ref for ref, row in self.rows.items() if row.name in DEPARTMENTS), None)
        return topic, focus_ref

    def verify(self, item, topic, focus_ref):
        if not isinstance(item, dict) or set(item) != {"text", "evidence_refs"}:
            return "invalid_sentence_shape"
        text, refs = item["text"], item["evidence_refs"]
        if not isinstance(text, str) or len(text) > 320 or not text.strip():
            return "invalid_sentence_text"
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], str) or refs[0] not in self.rows:
            return "unknown_evidence_reference"
        row = self.rows[refs[0]]
        allowed = {
            "priority": {self.rows[focus_ref].name, "research"} if focus_ref and self.rows[focus_ref].name == "economy"
                        else {self.rows[focus_ref].name} if focus_ref else set(),
            "resources": {"economy"}, "defense": {"military"}, "diplomacy": {"diplomacy"},
            "research": {"research"}, "colonies": {"colonies"}, "strategy": set(DEPARTMENTS) | {"research"},
        }
        if row.name not in allowed.get(topic, set()):
            return "evidence_outside_answer_scope"
        if text == row.advice:
            return None
        if QUANTIFIERS.search(text):
            return "exhaustive_claim_unproved"
        if CAUSAL.search(text):
            return "causal_claim_unproved"
        if CERTAINTY.search(text):
            return "future_outcome_unproved"
        return "sentence_not_supported_by_cited_evidence"

    def render(self, topic, focus_ref, closings):
        by_name = {row.name: (ref, row) for ref, row in self.rows.items()}
        refs = []
        def fact(name, *, concise=False):
            if name not in by_name:
                return ""
            ref, row = by_name[name]
            if concise and name == "research" and not row.brief:
                return ""
            refs.append(ref)
            return row.brief if concise and row.brief else row.fact

        if topic in ("strategy", "priority") and focus_ref:
            row = self.rows[focus_ref]
            label = self.choose(
                {"economy": "经济部", "military": "军事部", "diplomacy": "外交部"}[row.name],
                {"economy": "Economy", "military": "Military", "diplomacy": "Diplomacy"}[row.name],
            )
            lead = self.choose(f"未来五年，我建议先让{label}牵头。", f"Over the next five years, I would have {label} lead.") if topic == "strategy" else (
                self.choose(f"眼下我会优先关注{label}。", f"I would focus first on {label} right now."))
            lines = [lead, fact("colonies") if topic == "strategy" else "", fact(row.name, concise=True)]
            if row.name == "economy":
                lines.append(fact("research", concise=True))
            related = {row.name, "research"} if row.name == "economy" else {row.name}
            if not any(self.rows[item["evidence_refs"][0]].name in related for item in closings):
                lines.append(row.advice)
        elif topic == "defense":
            observed = fact("military")
            lines = [self.choose("现在还判断不了。", "I cannot make that call yet."),
                     observed, self.choose("我还看不到足够的对手兵力与来袭路线资料，无法判断这些舰队是否够用。",
                                           "This save gives me too little information about opposing forces and approach routes to judge whether that is enough.")]
        else:
            lines = [fact({"resources": "economy"}.get(topic, topic))]
        if not any(lines):
            lines = [self.choose("目前的存档里看不到足够的资料来回答这个问题。",
                                 "I cannot answer that from the current save because the necessary evidence is missing.")]
        for item in closings:
            if item["text"] not in lines:
                lines.append(item["text"])
                refs.extend(item["evidence_refs"])
        text = (" " if not self.names.zh else "").join(filter(None, lines))
        return text, list(dict.fromkeys(refs))

    def proof(self, refs):
        return {ref: {"domain": self.rows[ref].name, "observation": self.rows[ref].observation}
                for ref in refs}

