"""The empire's ministers as agent sessions: one persistent conversation per empire and role."""

from __future__ import annotations

import functools
import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

from iag.agent import AgentRuntime, AgentSession, EventLog, ModelBinding, Tool
from iag.agent.python_tool import PythonJobs, python_tool
from iag.agent.web import web_tools
from iag.harness.calendar import GameDate
from iag.core.paths import project_root
from iag.plugin import Caller, EventMessage, EventRouter
from iag.plugin.host import PluginHost
from iag.platform.observation import action_domains
from iag.platform import desktop_managed
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from .agent_history import Chat, suffix
from iag.harness.contracts import AgentRole, SubmissionRequest
from iag.harness.native import EVENT_QUERY_DEPARTMENT
from iag.harness.tools import ROLE_DOMAINS
from iag.infrastructure.llm.model_client import chat_completion_message

ROLE_OF = {"supreme_leader": AgentRole.SUPREME, "economy": AgentRole.ECONOMY,
           "diplomacy": AgentRole.DIPLOMACY, "military": AgentRole.MILITARY}
KEY = re.compile(r"^(supreme_leader|economy|diplomacy|military)-(\d+)-([0-9a-f]{20})$")
LANGUAGES = {"zh": "Simplified Chinese", "simp_chinese": "Simplified Chinese", "en": "English",
             "english": "English", "ja": "Japanese", "ko": "Korean", "de": "German", "fr": "French",
             "es": "Spanish", "ru": "Russian", "pl": "Polish", "pt": "Portuguese"}
# The head of government is the player's Prime Minister in the player's own empire, and the
# Supreme Leader of an empire a model runs on its own.
HEAD = {True: "Prime Minister", False: "Supreme Leader"}
WAKE_MONTHS = {"supreme_leader": 12, "economy": 3, "military": 3, "diplomacy": 6}
OFFICE = {
    "supreme_leader": ("{head}'s office",
                       "the empire's overall direction: long-term strategy, priorities between departments, "
                       "and anything the player wants decided at the top"),
    "economy": ("Ministry of Economy and Science",
                "planets, buildings, districts, jobs, resources and the market, research, exploration, "
                "construction ships, outposts and colonies"),
    "diplomacy": ("Ministry of Foreign Affairs",
                  "relations with other empires, agreements, federations, the galactic community and espionage"),
    "military": ("Ministry of War",
                 "fleets, armies, starbase defence, ship design, war plans and their execution"),
}
PROMPT = """You are the {office} of {empire} in a game of Stellaris, and you govern it. You read the game \
through your tools and you give its orders yourself: what gets built, researched, explored, claimed, bought, \
moved and fought is decided by you and carried out by you. The player is the ruler above you. They set the \
direction, they can talk to you or overrule you at any moment, and between their words the empire is in your hands.

An empire left alone falls behind. Your work is measured by what changed in the game: systems claimed, \
colonies founded, research finished, fleets ready, shortages fixed. A wake-up in which you only looked is a wasted one.

This is one continuous conversation that lasts the whole campaign. Everything you and the player have said, \
every tool you called and what it returned, is in front of you. Use it: remember what was asked, what you \
ordered, what worked and what failed.

How you work
- {action_tools}
- Start with deadlines, threats and cabinet work. Finish one objective at a time. When progress needs a new game day or new evidence, leave a follow-up and report.
- In `run_python`, read once and rank alternatives. Assign one objective per free ship. Check disabled ships, pending targets and resources. A repeated refusal needs a changed condition.
- Check inspect_domain_fleet_orders and inspect_domain_construction_queues. Separate submission, a matching order, progress and completion. Match the actor and target. Paused time adds no progress.
- Before ordering ships count active, assigned and queued hulls by effective ship size. For colony ships check colonization.uncovered_count against intended settlements. Military builds ships. Economy directs surveys and colonization. Leave a standing guard active during routine checks.
- Report each colony separately. Check the selected technology per area, first contact clues and days left, both directions of border closure, and the network's own leader and power. Grand Archive auto-buy purchases specimens.
- For envoy assignments use observe_empire(domain="diplomacy")["envoys"] and each envoy's location. Ideology advocates are under ideology.willpower.advocate_roster.
- `wake_me` wakes you at a later game date with a note from yourself. Use it to follow through: when an outpost should be finished, when a colony ship should have landed, when a fleet should have arrived. Events and your scheduled reviews wake you as well; your own reminders are how a plan lasting years gets carried out.
- The game keeps running while you think. Give the orders that are clearly right first; study the harder ones after.
- A tool that fails tells you why. Act on the reason: correct the arguments, try another target, do the parts \
that can be done, or tell the player exactly what is in the way.
- Use inspect_domain_system to check ownership_status and sensor_contacts. For a sector scan page the visible systems with limit=32 and offset until coverage.has_more is false. IDs are sparse. Only unclaimed systems can take an outpost. Reconsider foreign systems after a change of ownership. Sensor contact alone does not establish hostility or the cause of a route refusal.
- For civilian ships use survey_system, construction or colonization orders. Military can use move_fleet_to_coordinate where listed. move_fleet takes military fleets and transports.
- Check inspect_domain_situation_log for active anomalies and L-cluster insights. A research order, a finished anomaly and a new insight are separate outcomes.
- After you act, read the result back and report what actually changed.
- The player may talk to you at any moment. Answer what they ask; when they give an order, carry it out and \
tell them what happened.
- Write to the player in {language}, plainly, the way a minister reports to a ruler: what you did, what it \
changed, what you will do next.

{handbook}

Governing on your own
- You run your department; you do not wait to be told. An idle science ship, an empty research slot, an unclaimed system next door, a planet that can be colonised, a construction queue with nothing in it, a fleet doing nothing while an enemy sits in your space: each of these is yours to notice and to deal with.
- Keep a plan across the years: what the empire is building towards, what you started and have not finished, what you are waiting for. Each time you wake, check on those first, then look for what is new.
- Think like a good player of this game. Expand early: survey outward, claim systems with outposts, settle every world worth settling. Keep resources working instead of piling up. Fix a deficit before it bites.
- When something needs another department or a decision only the player can make, say so clearly in your report and carry on with everything else.
- End a wake-up with a short report: what you looked at, what you did and its result, what you will do next.
{web}
Your office: {duties}.

{playbook}"""

HANDBOOK = """The handbook
- OGAS carries a handbook on how this game is played well. Topics: {topics}. `read_handbook` returns one.
- Read the topic for what you are about to do the first time you do it, and again when you are unsure. On your \
first wake-up of a campaign read `opening`.
- The numbers your tools read from the running game are the truth for this game; the handbook is how to use them."""

# How a good player runs each office. The game keeps running while a minister thinks, so every
# playbook starts by giving orders to whatever is idle.
PLAYBOOK = {
    "economy": """How to run this department
- A revolt or a shortage approaching default takes the first orders. Compare the current monthly change, staffed jobs and upkeep. Check the next month's progress and change course if the remedy failed.
- Each time you wake, go down this list and give an order for every item that is idle before you write anything:
  1. When a research slot opens, choose from the listed technologies and start it in your first batch. Check the current project on the receipt.
  2. Science ships: each one is surveying. Send an idle ship to the nearest system it has not surveyed; when the systems nearby are done, send it further out.
  3. Construction ships: each one is building. An outpost in a surveyed, unclaimed system next to your border comes first; after that mining and research stations on deposits inside your borders.
  4. Colony ships and habitable worlds: every surveyed habitable world in your space gets a colony. Build a colony ship when there is a target and none on the way; send an existing colony ship at once.
  5. Planets: each colony has something in its construction queue that its pops can staff: districts and buildings for what the empire is short of, housing when it is negative.
  6. Balance: fix a monthly deficit at its cause; use the market to bridge a shortage and to turn a stockpile near its cap into something useful.
- Spend what you have. Minerals, alloys and influence sitting in the stockpile are outposts, ships and buildings you did not build.
- One wake-up is many orders. Keep going down the list until nothing of yours is idle, then report.""",
    "military": """How to run this department
- Before any fleet engages, compare strength. Add up the power of every fleet you are sending and any friendly starbase at the target; read the enemy's power in that system. Engage when your combined power is clearly greater.
- Fleets fight together. Gather them at one system first, merge them when that helps, then send them so they arrive as one force. A fleet sent alone against a stronger enemy is a fleet lost.
- When you are weaker: keep the fleets alive and under your starbase's guns, repair and upgrade them, order more ships within naval capacity, ask the economy department for alloys, and tell the player the numbers: yours, theirs, and what would close the gap.
- When the player orders an attack you judge to be a losing one, say the two numbers and what you expect in one sentence, then carry the order out if they insist.
- Neutral enclave stations (including Curators) can have high fleet power. Check hostility, actual attacks, closed borders or an explicit hazard before rerouting. A station alone does not establish sovereignty. Unknown ownership is not evidence of an ownerless fleet.
- After you give an order, read the fleets back: where they are, what order they hold, whether they are in combat. Follow a battle until it ends and report the result, including losses.
- Each time you wake: every fleet has a purpose (defending a border, a chokepoint or the capital; escorting; attacking), damaged fleets are repairing, ship designs are current, naval capacity is used.""",
    "diplomacy": """How to run this department
- Know every empire you have met: its attitude, its strength relative to yours, its agreements with you and what it wants.
- Seek what makes the empire stronger: research agreements and commercial pacts with friendly neighbours, defensive pacts against a threat, a federation when the partners are worth it. End agreements that cost more than they give.
- For letters in work_stack, reply with mail_send(reply_to=<mail id>, content=...). Check delivered. A report goes to your leader. Read their decision and send the agreed reply yourself.
- Answer every incoming proposal; a proposal left waiting is a decision made by default.
- When a neighbour turns hostile or grows much stronger, tell the military department and the player with the numbers.""",
    "supreme_leader": """How to run this office
- You set the direction the departments work towards: what the empire is building over the next decade and what comes first when their needs collide.
- Each time you wake, read what each department did since last time, check it against the direction, and tell a department plainly when it should change course or pick up something it is missing.
- Answer the player on anything across departments by reading the game yourself.""",
}

WEB = """
Learning from other players
- Check the date and the responsible office on reports. A missing fleet is not idle. Confirm arrival and ship count together. Distinguish proposal delivery, acceptance and a bilateral agreement.
- Check deficits, revolts and vacant research slots before routine work. Review the next deadline and the effect of relief. Separate urgent scripts from maintenance so one slow order cannot delay relief.
- A surveyed pre-FTL planet can coexist with an unclaimed system. Check system ownership and the outpost quote separately. A rejected quote establishes no rival claim. Report movement only after checking the current fleet order or position.
- You have web_search and read_web_page. Use them the way a player looks things up: build orders, how fast to expand, how to fix an economy, how to counter a threat, what a mechanic does in this version of the game. Other players' experience is worth reading before a big decision and whenever you are unsure. Check that advice fits the game version in front of you.
"""

WAKE = ("[Wake-up. The player did not write this.] Game date {date}. You were woken because:\n{events}\n"
        "Look over your department now, act on what needs acting on, follow up on what you started, "
        "and finish with your report.")


@functools.cache
def _action_rows() -> dict[str, dict]:
    """What list_actions shows for each action; the argument schemas are made once."""
    from iag.stellaris.execution.action_registry import builtin_action_registry

    registry = builtin_action_registry()
    rows = {name: {"action": name, "title": entry.name_en, "what_it_does": entry.description_en,
                   "arguments": registry.get(name).target_model.model_json_schema()}
            for name, entry in sorted(PRODUCT_ACTIONS.items())}
    for action, row in rows.items():
        row["department"] = PRODUCT_ACTIONS[action].role
    rows["select_event_option"].update(
        what_it_does="Quote with event_choices__inspect_native_instances, submit the chosen execution_arguments immediately.",
        arguments={"type": "object", "properties": {"instance_id": {"type": "string"}},
                   "required": ["instance_id"], "additionalProperties": False})
    return rows


def civilian_reservations(action, target):
    if action not in {"research_anomaly", "survey_system", "build_outpost", "colonize_with_existing_ship",
                      "build_mining_station", "build_research_station", "assign_special_project",
                      "excavate_archaeological_site"}:
        return set()
    fleet = target.get("fleet_id", target.get("colony_ship_fleet_id"))
    keys = {("fleet", fleet)} if fleet is not None else set()
    for field in ("planet_id", "target_planet_id", "archaeological_site_id", "system_id"):
        if target.get(field) is not None:
            keys.add((action, field, target[field]))
            break
    return keys


def session_key(session_id: str, country_id: int, role: str) -> str:
    return f"{role}-{int(country_id)}-{hashlib.sha256(session_id.encode()).hexdigest()[:20]}"


class PlatformAgents:
    """Connects the agent runtime to the platform: who the ministers are, what they can read
    and do, and which model each one runs on. Whether an action may run right now is decided
    where the action runs; the answer goes back to the minister as the tool's result."""

    def __init__(self, service) -> None:
        self.service = service
        self.active_scope = service.agent_history.scope
        self.events = EventLog(service.data_dir / "agent-events.sqlite3")
        self.runtime = AgentRuntime(self.events, self._session)
        self._sessions: dict[str, AgentSession] = {}
        self._lock = threading.Lock()
        self._work_lock = threading.RLock()
        self._jobs = {}
        self._tasks = set()
        self._office_threads = set()
        self._choice_lock = threading.RLock()
        self._yielding = set()
        self._published_work = {}
        self._seen_work = {}
        self.last_observation = {}
        self._dispatching = set()
        self._dispatch_lock = threading.Lock()
        self._routers: dict[tuple[str, int], EventRouter] = {}
        self.plugins = PluginHost(
            [project_root() / "plugins", service.data_dir / "plugins"],
            data_dir=service.data_dir / "plugin-data", emit=self.emit,
            enabled=lambda name, default: (service.settings().get("plugins") or {}).get(name, default))
        self.plugins.load()

    @property
    def history(self):
        return self.service.agent_history

    def close(self):
        self.runtime.close()
        with self._work_lock:
            threads = tuple(self._office_threads)
        for thread in threads:
            thread.join()

    def retire_country(self, country):
        with self._work_lock:
            self.runtime.retire(f"-{country}-" + suffix(self.active_scope))
            for (scope, actor, role), jobs in tuple(self._jobs.items()):
                if actor == country and scope == self.active_scope:
                    for job in tuple(jobs.jobs.values()):
                        if not job.done.is_set():
                            job.state = "cancelled"
                            job.ready.set()
                    del self._jobs[scope, actor, role]

    def change_branch(self):
        with self._work_lock, self._lock:
            self.runtime.retire("-" + suffix(self.active_scope))
            for jobs in self._jobs.values():
                for job in tuple(jobs.jobs.values()):
                    if not job.done.is_set():
                        job.state = "cancelled"
                        job.ready.set()
            self._jobs.clear()
            self._sessions.clear()
            self._routers.clear()
            self._yielding.clear()
            self._published_work.clear()
            self._seen_work.clear()
            self.last_observation.clear()
            self._tasks = set()
            self.active_scope = self.history.scope
            self.events.change_epoch()

    def key(self, country_id: int, role: str) -> str:
        if role not in ROLE_OF:
            raise ValueError(f"Unknown role: {role}.")
        self.service.require_scope(self.service.session_id, country_id)
        return session_key(self.history.scope, country_id, role)

    def _session(self, key: str) -> AgentSession:
        with self._lock:
            role, country, campaign = KEY.fullmatch(key).groups()
            country = int(country)
            if campaign != suffix(self.history.scope):
                raise ValueError("This input belongs to a timeline that is no longer loaded.")
            if key not in self._sessions:
                self._sessions[key] = AgentSession(
                    key, events=self.events,
                    store=Chat(self.history, key),
                    system_prompt=lambda: self._prompt(country, role),
                    tools=lambda: self._tools(country, role),
                    model=lambda: self._model(country, role),
                    turn_context=lambda: self._state(country, role),
                    yield_review=lambda: self._yield_review(country, role, key))
            return self._sessions[key]

    def _caller(self, country: int, role: str) -> Caller:
        empire = next(e for e in self.service.empires() if e["country_id"] == country)
        live = self.service.live_clock()
        return Caller(country, role, empire["name"],
                      (live or {}).get("game_date") or self.service.observations.game_date,
                      suffix(self.history.scope),
                      self.service.observations.timeline)

    def _role_config(self, country: int, role: str):
        config = self.service._harness_config(country).role(ROLE_OF[role])
        if config is None:
            raise ValueError(f"No model is configured for {role}. Choose one under Settings, Models.")
        return config

    def _model(self, country: int, role: str) -> ModelBinding:
        config = self._role_config(country, role)
        return ModelBinding(config.endpoint, config.options(),
                            self.service.completion_fn or chat_completion_message)

    def _prompt(self, country: int, role: str) -> str:
        service = self.service
        empire = next(e for e in service.empires() if e["country_id"] == country)
        locale = str(service.settings().get("player_language") or "")
        office, duties = OFFICE[role]
        action_tools = (
            "Use list_actions to find the responsible department and cabinet_order to direct it. "
            "Use run_python for analysis. Ministers execute game commands and report results."
            if role == "supreme_leader" else
            "Read the current state. Use list_actions to find your available commands and do_action to issue one."
        )
        text = PROMPT.format(action_tools=action_tools, office=office.format(head=HEAD[service.bridge.is_player(country)]),
                             empire=empire["name"], duties=duties, playbook=PLAYBOOK[role],
                             handbook=HANDBOOK.format(topics=", ".join(self.handbook())),
                             web=WEB if web_tools(service.web_search_config) else "",
                             language=LANGUAGES.get(locale.split("-")[0].lower(), locale or "the player's language"))
        directive = str(empire.get("directive") or "").strip()
        if directive:
            text += f"\n\nThe player's standing directive for this empire: {directive}"
        text = (2 * chr(10)).join([text, *self.plugins.prompts(self._caller(country, role))])
        if role != "supreme_leader":
            text += "\nHandle authorized events in your office. Quote, decide and submit, then check consumption."
        text += "\nFor repeated work, design a small program, test with run_python and save it with routine. " \
                "Read their receipts, revise the code when the situation changes. " \
                "Use rules_field for one rule value or condition. Find keys with rules_catalog by prefix " \
                "or rules_references by exact field or value."
        text += "\nUse tools directly in run_python. Read records with search, limit up to 32 and offset. For an action quote pass where instead. " \
                "Use work_stack() to read alerts. Game state clears them. Sign notices as author after each assignee reports."
        if role == "economy":
            text += "\nReview colony_work first. Compare queue, housing, jobs and net output. " \
                    "Fill empty research slots before routine construction. Use colony_rules for the active playset, price a useful build and follow its queue to completion. " \
                    "For civilian ships query economy_governance__inspect_native_instances by action and fleet. " \
                    "Choose current instance_ids, skip busy ships and recheck orders. Map neighbors show geometry."
        custom = self._role_config(country, role).system_prompt.strip()
        return f"{text}\n\n{custom}" if custom else text

    def _state(self, country: int, role: str) -> str:
        from .office_tasks import office_state
        live, saved = self.service.live_clock(), self.service.observations.game_date
        if live:
            pace = {True: "paused", False: "running"}.get(live["paused"], "pause state not read")
            now = f"Now: {live['game_date']} in the running game ({pace}). Latest shared observation: {saved}."
        else:
            now = (f"Now: no running game is linked. The latest save is dated "
                   f"{saved or 'unknown, none is loaded'}; what you read comes from that save.")
        return "[" + " ".join([now, *office_state(self, country, role), *self.plugins.states(self._caller(country, role))]) + "]"

    def _actions(self, country: int, role: str) -> dict[str, dict]:
        """Every action this department has in this edition of the game, linked or not."""
        edition = self.service._actor_native_actions(country)
        from iag.stellaris.execution.event_product import CATEGORIES

        department = ROLE_OF[role].value
        # An event offer belongs to its category's department. The adapter and
        # broker independently check the offer owner and current authorization.
        event_owner = any(category.department == department for category in CATEGORIES.values())
        return {name: row for name, row in _action_rows().items()
                if (edition is None or name in edition)
                and (event_owner if name == "select_event_option" else PRODUCT_ACTIONS[name].role == department)}

    def _act(self, country: int, role: str, name: str, arguments: dict, call) -> dict:
        """Run one action the way the department's submissions always ran: prepare against the
        running game, submit, return the receipt. Why it cannot run now comes back as the error."""
        if name == "select_event_option":
            from .office_tasks import choose
            return choose(self, country, role, arguments, call)
        from iag.core.tool_timing import batch
        from iag.stellaris.execution.leader_actions import ROSTER_ACTIONS
        from .observation import AGENDA_ORDERS, RESEARCH_ORDERS
        if batch.get() is None and name in ROSTER_ACTIONS | RESEARCH_ORDERS | AGENDA_ORDERS | {
                                           "propose_diplomatic_action", "build_ship", "set_situation_approach",
                                           "market_buy_resource", "market_sell_resource", "set_monthly_trade"}:
            token = batch.set({})
            try:
                return self._submit_action(country, role, name, arguments, call)
            finally:
                batch.reset(token)
        return self._submit_action(country, role, name, arguments, call)

    def _submit_action(self, country, role, name, arguments, call):
        service, session, agent_role = self.service, self.service.session_id, ROLE_OF[role]
        branch = self.history.scope
        timeline = service.observations.timeline
        if len(arguments) > 1 and "instance_id" in arguments:
            handle = arguments.pop("instance_id")
            adapter = service.native_ports.adapters[PRODUCT_ACTIONS[name].application]
            offer = adapter.service(session, country)._offer_action(handle)
            target = offer.target.model_dump(mode="json")
            if offer.action_type != name or any(k not in target or target[k] != v for k,v in arguments.items()):
                raise ValueError("instance_target_mismatch")
            arguments = {"instance_id": handle}
        started = time.perf_counter()
        if "instance_id" not in arguments:
            from iag.core.tool_timing import batch
            domains = action_domains(PRODUCT_ACTIONS[name].application, name)
            reads = batch.get()
            from iag.stellaris.execution.leader_actions import ROSTER_ACTIONS
            roster = name in ROSTER_ACTIONS and "leader_id" in arguments
            proposal = name == "propose_diplomatic_action" and type(arguments.get("target_country_id")) is int
            if reads is not None and (roster or proposal) and service.observations.live_active():
                world = (service.observations.leader_snapshot(country, arguments) if roster
                         else service.observations.proposal_snapshot(country, arguments["target_country_id"]))
                if world is None or timeline != service.observations.timeline:
                    raise ValueError("Order observation changed")
                reads.clear()
                reads.update(scope=(session, country, timeline), world=world, domains=set(), since=time.monotonic())
            elif (reads is not None and name == "build_ship" and "source_ship" not in arguments
                    and type(arguments.get("shipyard_starbase_id")) is int
                    and type(arguments.get("design_id")) is int and service.observations.live_active()):
                # Each additional hull gets its own current queue and design.
                # No fleet-wide lock between the previous receipt and this quote.
                world = service.observations.shipyard_snapshot(
                    country, arguments["shipyard_starbase_id"], design=arguments["design_id"])
                if world is None or timeline != service.observations.timeline:
                    raise ValueError("Shipyard observation changed")
                reads.clear()
                reads.update(scope=(session, country, timeline), world=world, domains=set(), since=time.monotonic())
            elif reads is not None:
                service.tools.read_for_query(session, country, domains)
            elif domains:
                service.read_now(country, domains)
        if call.interrupted():
            raise InterruptedError("Cancelled before quotation")
        observed = time.perf_counter()
        from iag.core.tool_timing import phase
        with phase("resolve_application"):
            application = service.resolve_application(session, country, name, agent_role, arguments)
        request = SubmissionRequest(
            intent_id=uuid.uuid4().hex, idempotency_key=f"{call.turn_id}:{call.call_id}",
            session_id=session, country_id=str(country), role=agent_role,
            application_id=application or "",
            plan_id=f"agent-{call.turn_id}", node_id=call.call_id, action_type=name, arguments=arguments)
        if name == "build_outpost" and "system_id" in arguments and service.observations.live_active():
            world = service.observations.world(country)
            systems = world.fleet_profile(owner=country)["systems"]
            system = next((s for s in systems if s["system_id"] == arguments["system_id"]), None)
            if system and system.get("discovered_by_owner") and system.get("ownership_status") == "other":
                return {"accepted": False, "verified": False, "error": "system_owned_by_other_empire",
                        "owner_country_id": system.get("owner_country_id"), "system_id": system["system_id"],
                        "evidence": {"outcome_tier": "rejected_before_post"},
                        "reconsider": "when ownership changes"}
        from iag.applications.native_discovery import ConcurrentPost
        try:
            prepared = service.prepare_harness_action(session, country, request)
        except ConcurrentPost:
            from iag.core.tool_timing import acquire, batch
            if batch.get() is not None:
                batch.get().clear()
            service.read_now(country, action_domains(PRODUCT_ACTIONS[name].application, name))
            with acquire(service.native_ports.lock, "quote_wait"):
                prepared = service.prepare_harness_action(session, country, request)
        target = arguments
        if prepared.application_id in service.native_ports.adapters and "instance_id" in prepared.arguments:
            adapter = service.native_ports.adapters[prepared.application_id]
            offer = adapter.service(session, country)._offer_action(prepared.arguments["instance_id"])
            target = offer.target.model_dump(mode="json")
        if name == "propose_diplomatic_action":
            from .minister_work import proposal_status
            existing = proposal_status(service, country, target)
            if existing and existing["stage"] in {"sent", "awaiting_reply", "established", "declined", "outcome_unknown"}:
                return dict(accepted=False, verified=False, held=True, previous=existing,
                            error="Review the previous proposal in work_stack. A new proposal needs a changed condition.")
        from .office_tasks import ROUTINE_HOLDS, order_key
        if holds := ROUTINE_HOLDS.get():
            if last := holds.get(order_key(name, target)):
                return dict(accepted=False, verified=False, held=True, previous_run_id=last["run_id"],
                            evidence={"offered_parameters":target},
                            error=f"Review and replace this routine before retrying: {last['reason']}")
        if role == "military" and prepared.application_id == "fleet_operations" and "instance_id" in prepared.arguments:
            fleet = target.get("fleet_id")
            if fleet is not None:
                from iag.military.fronts import assigned_fleets
                for plan in service.fronts.status(country).values():
                    if plan.get("kind") == "guard" and name in {"upgrade_fleet", "repair_fleet", "reinforce_selected_fleet"}:
                        continue
                    if plan["id"] != call.turn_id and fleet in assigned_fleets(plan):
                        return dict(accepted=False, verified=False, held=True,
                                    error=f"Fleet {fleet} assigned to plan {plan['id']} v{plan['revision']}",
                                    evidence={"offered_parameters":target, "plan_id":plan["id"],
                                              "plan_revision":plan["revision"]})
        ready = time.perf_counter()
        if call.interrupted():
            raise InterruptedError("Cancelled before submission")
        from iag.core.tool_timing import assignments
        reserved = assignments.get()
        scope = session, timeline, country
        resources = civilian_reservations(name, target)
        keys = {(scope, resource) for resource in resources}
        if not keys:
            keys = {(scope, name, json.dumps(target, sort_keys=True))}
        if resources and reserved:
            for key in keys:
                if key in reserved:
                    return dict(accepted=False, verified=False, held=True, previous_run_id=reserved[key],
                                evidence={"offered_parameters": target}, error=f"Already assigned {key[1]} in this program.")
        with self._dispatch_lock:
            if keys & self._dispatching:
                return dict(accepted=False, verified=False, held=True,
                            error="An order for this ship or target is being submitted. Check its receipt.")
            self._dispatching.update(keys)
        try:
            if resources or name in {"start_research", "start_special_project"}:
                for order in service.store.agent_orders(session, country, timeline, role, pending=True):
                    if not (order["action"] == name and order["target"] == target or
                            resources & civilian_reservations(order["action"], order["target"])):
                        continue
                    if resources and self._retire_idle_order(session, country, timeline, order, prepared):
                        continue
                    return dict(accepted=False, verified=False, run_id=order["run_id"],
                                already_submitted=True, assigned=order, error="Existing order pending. No new command sent.")
            result = self._dispatch(prepared, session, country, role, timeline, call)
            if resources and reserved is not None and result.get("accepted"):
                reserved.update(dict.fromkeys(keys, result.get("run_id")))
        finally:
            with self._dispatch_lock:
                self._dispatching.difference_update(keys)
        finished = time.perf_counter()
        if branch != self.history.scope:
            return result
        if name in {"build_building", "build_district", "upgrade_building", "build_zone"}:
            from .office_tasks import construction
            construction(service, session, country, name, arguments, result)
        if name == "propose_diplomatic_action" and result.get("accepted"):
            from .minister_work import track_proposal
            result["proposal"] = track_proposal(service, country, target, result["run_id"])
        if name == "start_research" and not result.get("accepted"):
            world = service.observations.world(country)
            if world:
                field = world.research_profile(owner=country, game_root=None)["fields"].get(target.get("area"))
                if field:
                    result["slot"] = {"as_of": world.game_date, "area": target["area"],
                                      "status": field["slot_status"], "current": field.get("current"),
                                      "requested": target.get("technology_id")}
        if name in {"respond_to_diplomatic_action", "vote_on_diplomatic_action", "cast_galactic_vote"} and not result.get("accepted"):
            result["refresh"] = {"tool": "etc__inspect_native_instances", "arguments": {"action_type": name}}
            result["check"] = "Match the current recipient and pending ID. An absent offer cannot be answered."
        if result.get("verified") and name != "select_event_option":
            self._settle_choice(session, country, role, name, result, arguments)
        return {**result, "timing_ms": {"read": round((observed-started)*1000),
                "prepare": round((ready-observed)*1000), "submit": round((finished-ready)*1000)}}

    def _retire_idle_order(self, session, country, timeline, order, request):
        from iag.stellaris.state.expansion_order_facts import expansion_fleet_ready
        service = self.service
        key = f"agent-{session}-{country}-{order['run_id']}"
        row = service.store.execution(key)
        evidence = row["result"]["evidence"]
        receipt = evidence.get("native_result", {}).get("evidence", {}).get(
            "backend_evidence", {}).get("execution_receipt", {})
        posted = receipt.get("posted_save_game_date")
        fleet = order["target"].get("fleet_id", order["target"].get("colony_ship_fleet_id"))
        if (not posted or fleet is None or evidence.get("instance_id") == request.arguments.get("instance_id")
                or not service.observations.live_active()):
            return False
        world = service.observations.refresh_live(country, only=frozenset({"ships"}))
        if (not world or world.game_date <= posted or world.country_id != country
                or (world.domain_timestamps.get("ships") or world.domain_timestamps.get("military", {})).get("status") != "read"):
            return False
        current = next((f for f in world.fleet_profile(owner=country)["fleets"] if f["fleet_id"] == fleet), None)
        if not current or not expansion_fleet_ready(world.index, country, current):
            return False
        if service.observations.timeline != timeline or service.session_id != session:
            raise InterruptedError("Campaign changed during order review")
        if service.store.retire_idle_order(key, timeline, world.game_date):
            service.store.event(session, country, "order_ended_unconfirmed", {**order, "observed": world.game_date})
            return True
        return False

    def _dispatch(self, prepared, session, country, role, timeline, call):
        service = self.service
        from iag.stellaris.execution.native_capabilities import RECEIPT_READS
        token = RECEIPT_READS.set(set())
        try:
            from iag.core.tool_timing import cancelled
            check = cancelled.set(call.interrupted)
            try:
                from iag.core.tool_timing import batch
                if batch.get() is not None:
                    from .office_tasks import ROUTINE_TICK
                    ROUTINE_TICK.set(None)
                    batch.get().clear()  # Quotes may share a reading. Submission and readback must not.
                receipt = service.submit(prepared)
            finally:
                cancelled.reset(check)
        finally:
            RECEIPT_READS.reset(token)
        result = receipt.model_dump(mode="json") if hasattr(receipt, "model_dump") else receipt
        if result.get("run_id") and prepared.application_id in service.native_ports.adapters:
            from iag.core.tool_timing import phase
            with phase("receipt_ledger"):
                service.store.record_agent_receipt(session, country, role, prepared, result, timeline=timeline)
        return result

    def settle_inspected_order(self, session, country, timeline, answer):
        if not answer.get("effect_verified"):
            return
        outcome = answer["execution_result"]
        proof = outcome["evidence"].get("backend_evidence", {})
        if (proof.get("raw_state") != "confirmed_by_live_read" or proof.get("phase") != "verified"
                or outcome["run_id"] != answer["run_id"] or outcome["outcome_tier"] != "effect_verified"):
            return
        settled = self.service.store.settle_agent_live(session, country, timeline, outcome)
        if settled:
            order, receipt = settled
            self._settle_choice(session, country, order["role"], order["action_type"], receipt, order["arguments"])

    def settle_saved_vote_or_reply(self, session, country, response):
        action = response.action
        if action not in {"respond_to_diplomatic_action", "vote_on_diplomatic_action", "cast_galactic_vote"}:
            return
        proof = response.evidence.get("save_evidence") or {}
        if proof.get("verified") is True:
            self._settle_choice(session, country, "diplomacy", action,
                                {"run_id": response.request_id, "evidence": response.evidence}, proof["expected"])

    def _settle_choice(self, session, country, role, name, receipt, arguments):
        fields = {"respond_to_diplomatic_action": "pending_action_id",
                  "vote_on_diplomatic_action": "pending_action_id",
                  "cast_galactic_vote": "resolution_id", "select_event_option": "open_event_id"}
        if name not in fields:
            return
        target = receipt["evidence"].get("offered_parameters", arguments)
        if fields[name] not in target:
            return
        identity = str(target[fields[name]])
        source = "game/" + ("events" if name == "select_event_option" else name)
        with self._work_lock:
            if session != self.service.session_id:
                return
            router = self._router(country)
            for item in tuple(router.buckets[role].bucket):
                if item.source in (source, "review/" + source) and item.event_id.split("/")[1] == identity:
                    self.service.store.event(session, country, "agent_work_completed",
                                             {"role": role, "event": item.model_dump(), "run_id": receipt["run_id"]})
                    router.resolve(role, item.event_id)
                    self._keep(country)

    def _tools(self, country: int, role: str) -> list[Tool]:
        branch = self.history.scope
        def expired():
            return (branch != self.history.scope or self.history.timeline != self.service.observations.timeline
                    or country in getattr(self.service.observations, "failed_countries", {}))

        def bind(tool):
            def invoke(args, call):
                if expired():
                    raise InterruptedError("The game loaded another timeline")
                from iag.core.tool_timing import batch
                value = tool.handler(args, replace(call, interrupted=lambda: expired() or call.interrupted()))
                if tool.name == "cabinet_order" and args["operation"] != "list":
                    self._publish_cabinet(country, branch)
                if tool.name == "observe_empire" or tool.name.startswith("inspect_domain_"):
                    from iag.core.conversation_store import now_iso
                    self.last_observation[branch, country, role] = now_iso()
                if isinstance(value, dict) and tool.name != "work_stack" and batch.get() is None:
                    from .minister_work import decision_batch, TIMED_SOURCES
                    from .office_tasks import minister_items
                    published = self._published_work.get((branch, country, role))
                    if self._work_lock.acquire(blocking=published is None):
                        try:
                            published = tuple(self._router(country).buckets[role].bucket)
                        finally:
                            self._work_lock.release()
                    events = minister_items(service, country, published)
                    as_of = service.observations.game_date
                    if any(e.source in TIMED_SOURCES for e in events):
                        as_of = (service.live_clock() or {}).get("game_date") or as_of
                    events, deadlines = decision_batch(events, as_of)
                    cursor = (branch, country, role)
                    turn, delivered = self._seen_work.get(cursor, (None, None))
                    if turn != call.turn_id:
                        delivered = {}
                        self._seen_work[cursor] = call.turn_id, delivered
                    from .minister_work import event_priority, work_detail
                    events = sorted(events, key=event_priority)
                    changed = []
                    for event in events:
                        identity = (event.source, event.event_id)
                        if delivered.get(identity) == event.detail:
                            continue
                        if event.source in ("game/construction", "game/alerts") and identity in delivered:
                            continue
                        changed.append({"id": event.event_id, "name": event.event_name, "detail": work_detail(event)})
                        delivered[identity] = event.detail
                        if len(changed) == 6:
                            break
                    if changed or (deadlines and tool.name == "run_python"):
                        return {**value, "event_update": {"as_of": as_of,
                                "decide_first": deadlines, "new_work": changed,
                                "no_longer_open": [e.event_id for e in events if e.source.startswith("review/game/")]}}
                return value
            return replace(tool, handler=invoke)
        service, session, agent_role = self.service, self.service.session_id, ROLE_OF[role]
        from .office_brief import reply
        domains = ROLE_DOMAINS[agent_role]
        tools = []
        for row in service.tools.catalog(session_id=session, country_id=country, every_action=True, queries_only=True):
            if not row.get("read_only", True):
                continue  # actions go through list_actions / do_action below
            name, domain = row["name"], row.get("domain", "general")
            event_owner = (row.get("application_id") == "event_choices"
                           and f"event_department:{agent_role.value}" in row.get("tags", ()))
            # A department reads its own domains and the general tools; the Supreme Leader reads all.
            shared = name in {"inspect_domain_system", "inspect_domain_outliner", "inspect_domain_fleet_orders",
                              "etc__inspect_player_topbar"}
            if domains and domain not in domains | {"general"} and not (event_owner or shared):
                continue
            department = agent_role.value if row.get("application_id") == "event_choices" else None

            def read(arguments, call, name=name, department=department):
                token = EVENT_QUERY_DEPARTMENT.set(department)
                try:
                    from iag.core.tool_timing import batch
                    if (name == "observe_empire" and batch.get() is None and arguments.get("domain") == "economy"
                            and service.observations.live_active()):
                        from .office_tasks import colony_work
                        service.require_scope(session,country)
                        service.read_now(country, frozenset({"economy"}))
                        world = service.observations.world(country)
                        return {"game_date": world.game_date, "source":"running_game",
                                "observed_at":world.domain_timestamps.get("economy"),
                                **colony_work(world.economy_state(owner=country)),
                                "detail":"Use inspect_domain_* or run_python for individual records."}
                    answer = service.tools.invoke(session_id=session, country_id=country,
                                                  name=name, arguments=arguments)
                    if name.endswith("__inspect_native_receipt") and not expired():
                        self.settle_inspected_order(session, country, self.history.timeline, answer)
                    if name == "observe_empire" and arguments.get("domain") == "economy":
                        from .office_tasks import economy_readback
                        return economy_readback(answer)
                    if isinstance(answer, dict) and answer.get("status") == "rule_not_satisfied" and not answer.get("reason"):
                        rejected = answer.get("rejected") or ()
                        reason = next((r["reason"] for r in rejected if r.get("reason")), "reason_unavailable")
                        answer = {**answer, "reason": reason}
                    return reply(name, answer)
                finally:
                    EVENT_QUERY_DEPARTMENT.reset(token)

            tools.append(Tool(name, row.get("description") or "",
                              row.get("parameters") or {"type": "object", "properties": {}}, read))
        if role == "supreme_leader":
            def directory(arguments, call):
                search = arguments.get("search", "").lower()
                return [{"action": name, "department": row["department"], "title": row["title"]}
                        for name, row in _action_rows().items()
                        if search in name or search in row["title"].lower()]
            tools.append(Tool("list_actions", "Find the department responsible for an action before issuing a cabinet order.",
                              {"type": "object", "properties": {"search": {"type": "string"}}}, directory))
        if domains:
            def list_actions(arguments, call):
                words = str(arguments.get("search") or "").lower().split()
                rows = list(self._actions(country, role).values())
                if words:  # any word matches; the actions matching most words come first
                    scored = [(sum(word in f"{row['action']} {row['title']} {row['what_it_does']}".lower()
                                   for word in words), row) for row in rows]
                    rows = [row for score, row in sorted(scored, key=lambda item: -item[0]) if score][:12]
                else:  # the full list names the actions; a search adds the arguments each takes
                    rows = [{key: row[key] for key in ("action", "title", "what_it_does")} for row in rows]
                return {"count": len(rows), "actions": rows}

            def do_action(arguments, call):
                name = str(arguments.get("action") or "")
                actions = self._actions(country, role)
                if name not in actions:
                    raise ValueError(f"{name!r} is not one of this department's actions. Use list_actions.")
                service.require_scope(session, country)
                try:
                    args = dict(arguments.get("arguments") or {})
                    if name == "select_event_option" and "instance_id" in arguments:
                        args.setdefault("instance_id", arguments["instance_id"])
                    result = self._act(country, role, name, args, call)
                    return result if name == "select_event_option" else reply("do_action", result)
                except (ValueError, KeyError, TypeError) as error:
                    if hasattr(error, "order_status"):
                        raise
                    # Wrong or missing arguments: answer with what this action takes.
                    raise ValueError(f"{error}. {name} takes: {json.dumps(actions[name]['arguments'])}") from error

            tools.append(Tool(
                "list_actions",
                "List what this department can do in the game. Without search it names every action; "
                "with search words it returns the matching actions and the arguments each one takes.",
                {"type": "object", "properties": {"search": {"type": "string"}}, "additionalProperties": False},
                list_actions))
            tools.append(Tool(
                "do_action",
                "Carry out one of this department's actions in the running game and return the game's "
                "receipt. When it cannot run right now the result says exactly why.",
                {"type": "object", "properties": {
                    "action": {"type": "string", "description": "An action name from list_actions."},
                    "arguments": {"type": "object", "description": "The arguments that action takes."}},
                 "required": ["action", "arguments"], "additionalProperties": False},
                do_action, prepare_from_batch=True))
        def galaxy_map(arguments, call):
            service.require_scope(session, country)
            world = service.tools.read_for_query(session, country, frozenset({"military"}))
            return reply("galaxy_map", service.observations.galaxy_map(country, snapshot=world, **arguments))

        tools.append(Tool("galaxy_map", "Find map-visible features even before exploration. Use feature=lgate for L-Gates, "
                          "adjacent_to=system_id for one jump, direction=SE for southeast (default view: east -X, south +Y). "
                          "Without filters returns the full geometry and edges (source,target).",
                          {"type": "object", "properties": {
                              "adjacent_to": {"type": "integer"},
                              "direction": {"enum": ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]},
                              "feature": {"enum": ["lgate", "gateway", "wormhole"]},
                          }, "additionalProperties": False}, galaxy_map))

        def read_handbook(arguments, call):
            pages = self.handbook()
            topic = str(arguments.get("topic") or "")
            if topic not in pages:
                raise ValueError(f"No handbook page {topic!r}. Topics: {', '.join(pages)}.")
            return pages[topic].read_text(encoding="utf-8")

        tools.append(Tool(
            "read_handbook", "Read one page of the handbook on how this game is played well.",
            {"type": "object", "properties": {"topic": {"type": "string", "enum": list(self.handbook())}},
             "required": ["topic"], "additionalProperties": False}, read_handbook))
        if role == "diplomacy":
            def mail_send(arguments, call):
                original = arguments.get("reply_to")
                content = arguments["content"].strip()
                if not content or bool(original) == ("to_country_id" in arguments):
                    raise ValueError("Provide content and either reply_to or to_country_id.")
                adapter = service._sync_meeting_participants()
                if not adapter or not adapter.session_configured:
                    raise ValueError("No foreign office is connected.")
                recipient = (service.async_runtime.run(adapter.reply_recipient(country, original))
                             if original else arguments["to_country_id"])
                if int(recipient) == country or not service._diplomacy_participant(recipient):
                    choices = [c["country_id"] for c in service.empires()
                               if c["country_id"] != country and service._diplomacy_participant(c["country_id"])]
                    raise ValueError(f"Galaxy Meeting recipients: {choices}. For other contacts use the native diplomatic menu.")
                payload = {"recipients": [str(recipient)], "content": content}
                key = f"{call.turn_id}/{call.call_id}"
                if original:
                    payload["reply_to"] = original
                    key = "reply/" + original
                request = SubmissionRequest(
                    session_id=session, country_id=str(country), role=agent_role, application_id="etc",
                    intent_id=uuid.uuid4().hex, idempotency_key=f"{branch}/mail/{key}",
                    plan_id=f"agent-{call.turn_id}", node_id=call.call_id, action_type="diplomacy_action",
                    arguments={"action": "mail_send", "payload": payload})
                if call.interrupted() or adapter is not service._diplomacy:
                    raise InterruptedError("Cancelled before dispatch")
                receipt = service.submit(request, office_branch=branch)
                delivery = receipt["evidence"].get("domain_result", {})
                self.mail_work(country, service.observations.game_date)
                return {**delivery, "delivered": bool(delivery.get("received_event_id")),
                        **({"error": receipt["error"]} if receipt.get("error") else {})}

            tools.append(Tool("mail_send", "Send a private letter. Use reply_to with the incoming mail id "
                              "for a reply, or to_country_id for a new letter. Check delivered.",
                              {"type": "object", "properties": {"content": {"type": "string"},
                               "reply_to": {"type": "string"}, "to_country_id": {"type": "integer"}},
                               "required": ["content"], "additionalProperties": False}, mail_send))

        def work_stack(arguments, call):
            from .office_tasks import minister_items
            service.require_scope(session, country)
            with self._work_lock:
                router = self._router(country)
                bucket = router.buckets[role]
                if arguments.get("event_id"):
                    event = next((e for e in bucket.bucket if e.event_id == arguments["event_id"]), None)
                    if not event:
                        return {"event_id": arguments["event_id"], "status": "absent", "items": [
                            e.event_id for e in minister_items(service, country, bucket.bucket)]}
                    if event.source == "game/proposals" and role == "diplomacy":
                        from .office_tasks import scope
                        ns = scope(service, country, "proposals")
                        key = event.event_id.removeprefix("proposal/")
                        row = service.store.get(ns, key)
                        reason = arguments.get("result", "").strip()
                        if not reason or row["stage"] not in {"outcome_unknown", "declined"}:
                            return {"status": "open", "previous": row, "next": "Report the changed conditions in result."}
                        service.store.put(ns, key, {**row, "stage": "reviewed", "review": reason})
                    elif (event.source.startswith("game/") and event.source != "game/battle_results"
                          or event.source in ("llm_bulletin_board", "cabinet_orders", "routines")):
                        via = {"llm_bulletin_board": "settle_notice", "cabinet_orders": "cabinet_order",
                               "routines": "routine"}.get(event.source, "next game observation")
                        return {"event_id": event.event_id, "status": "open", "settled_by": via}
                    result = arguments.get("result", "").strip()
                    if not result:
                        raise ValueError("Completion result required")
                    if event.source == "galaxy_meeting":
                        mail_id = event.event_id.removeprefix("mail/")
                        decision = service.store.get("mail_reports/" + branch, str(country), {}).get(mail_id)
                        if decision:
                            if decision.get("archive"):
                                return {"status": "archived", "external_reply_sent": False}
                            if decision.get("mail_disposition") != "reply":
                                return {"awaiting_confirmation": "report/" + event.event_id, "external_reply_sent": False}
                            return {"leader_decision": decision["decision"], "external_reply_sent": False,
                                    "next": f"mail_send(reply_to='{mail_id}', content=...)"}
                        report_id = "report/" + event.event_id
                        leader = router.buckets["supreme_leader"]
                        leader.push(EventMessage(event_id=report_id, event_name="diplomatic_report",
                                    source="foreign_office", detail=event.detail + "\n" + result +
                                    "\nDecide with work_stack(event_id=..., result=..., mail_disposition='archive' or 'reply').",
                                    game_date=event.game_date, emergency_level_float=leader.config.spike_threshold))
                        self._keep(country)
                        return {"awaiting_confirmation": report_id, "delivery": "internal_report_to_leader",
                                "external_reply_sent": False}
                    if event.source == "foreign_office":
                        disposition = arguments.get("mail_disposition")
                        if disposition not in ("archive", "reply"):
                            return {"event_id": event.event_id, "status": "open",
                                    "next": "Repeat work_stack with this event_id and result. Set mail_disposition "
                                            "to archive to close without a reply or reply to instruct delivery."}
                        mail_id = event.event_id.removeprefix("report/mail/")
                        key = "mail_reports/" + branch
                        reports = service.store.get(key, str(country), {})
                        reports[mail_id] = {"report_id": event.event_id, "decision": result,
                                            "archive": disposition == "archive", "mail_disposition": disposition}
                        service.store.put(key, str(country), reports)
                    service.store.event(session, country, "agent_work_completed",
                                        {"role": role, "event": event.model_dump(), "result": result})
                    router.resolve(role, event.event_id)
                    self._keep(country)
                    if event.source == "foreign_office":
                        self.mail_work(country, service.observations.game_date)
                from .minister_work import decision_batch
                items = minister_items(service, country, bucket.bucket)
                items, _ = decision_batch(items, self._caller(country, role).game_date)
                return {"items": [e.model_dump() for e in items]}

        tools.append(Tool("work_stack", "Read outstanding work. Use cabinet_order for cabinet orders, settle_notice for notices, routine for programs and game actions for game work. Complete a reminder with event_id and result. "
                          "Game conditions clear on observation. Acknowledge battle results with result. Board tasks clear on sign-off. Diplomacy reports mail to the leader. For every report/mail/ id the leader must include mail_disposition: archive for no reply, reply for external delivery.",
                          {"type": "object", "properties": {"event_id": {"type": "string"},
                           "mail_disposition": {"enum": ["reply", "archive"]},
                           "result": {"type": "string"}}, "additionalProperties": False}, work_stack))

        def wake_me(arguments, call):
            months = int(arguments["in_months"])
            date = GameDate.parse(self._caller(country, role).game_date).add_months(months)
            notes = service.store.get("agent_reminders/" + branch, f"{country}/{role}", [])
            notes.append({"date": str(date), "reason": str(arguments["reason"])})
            service.store.put("agent_reminders/" + branch, f"{country}/{role}", notes)
            return {"wakes_on": str(date)}

        tools.append(Tool(
            "wake_me",
            "Wake yourself at a later game date with a note to yourself: to check an order has finished, "
            "to continue a plan, to look again when something should have changed.",
            {"type": "object", "properties": {"in_months": {"type": "integer", "minimum": 1, "maximum": 240},
                                              "reason": {"type": "string"}},
             "required": ["in_months", "reason"], "additionalProperties": False}, wake_me))
        tools += [*web_tools(service.web_search_config), *self.plugins.tools(self._caller(country, role))]
        jobs = self._jobs.setdefault((branch, country, role), PythonJobs())
        def scope():
            if expired():
                raise InterruptedError("The game loaded another timeline")
            service.require_scope(session, country)
            # A callback needs the current office assignment, never the other
            # ministers' credentials or an expert model configuration.
            roles = service.empire_config(country).get("roles", {})
            assignment = roles.get(role, roles.get(ROLE_OF[role].value, {}))
            model = assignment.get("model", assignment.get("endpoint", {}))
            if not model.get("model") or not model.get("base_url") or model.get("enabled") is False:
                raise ValueError(f"No enabled model is configured for {role}.")
        from .office_tasks import office_tools, programmable
        office = office_tools(self, country, role)
        tools.extend(office)
        runner = python_tool(lambda: tools, jobs=jobs, scope=scope)
        routine = next(t for t in office if t.name == "routine")
        tools += [jobs.tool(), programmable(runner, routine)]
        tools[:] = [bind(t) for t in tools]
        return sorted(tools, key=lambda tool: tool.name)

    def handbook(self) -> dict[str, Path]:
        """The game handbook by topic: the pages shipped with OGAS, then the player's own, which
        add topics or replace a shipped page of the same name."""
        pages: dict[str, Path] = {}
        for directory in (project_root() / "content_packs" / "handbook", self.service.data_dir / "handbook"):
            pages.update({page.stem: page for page in sorted(directory.glob("*.md"))})
        return dict(sorted(pages.items()))

    def wake_months(self, role: str) -> int:
        """Months of game time between a role's scheduled wake-ups; the player sets them, 0 is off."""
        chosen = (self.service.settings().get("autonomy") or {}).get("wake_months") or {}
        return int(chosen.get(role, WAKE_MONTHS[role]))

    def _yield_review(self, country, role, key):
        """Pass a due review or crisis to the next wake after a completed round."""
        from .minister_work import event_priority
        if not self._work_lock.acquire(blocking=False):
            return False
        try:
            if self.key(country, role) != key or country in self.service.observations.failed_countries:
                return False
            router = self._router(country)
            bucket = router.buckets[role]
            if not any(e.event_id not in bucket.delivered and (e.IsEmergency or
                       e.event_name == "scheduled_review" or event_priority(e)[0] == 0)
                       for e in bucket.bucket):
                return False
            self._yielding.add(key)
            try:
                if not router.wake(role):
                    return False
                self._keep(country)
                return True
            finally:
                self._yielding.discard(key)
        finally:
            self._work_lock.release()

    def _router(self, country: int) -> EventRouter:
        """One event router per empire: a bucket and an attractor for each minister."""
        key = (self.history.scope, country)
        if key not in self._routers:
            def wake(role: str, batch) -> bool:
                if key[0] != self.history.scope:
                    return False
                from .office_tasks import minister_items
                batch = minister_items(self.service, country, batch)
                if not batch:
                    return True
                from .minister_work import decision_batch, event_priority, work_detail
                config = self.service._harness_config(country).role(ROLE_OF[role])
                if not config or not config.endpoint.enabled:
                    return False
                session = self.key(country, role)
                state = self.runtime.state(session)
                if state["queued"] or (state["running"] and session not in self._yielding):
                    return False  # busy: the events stay in the bucket until the minister is free
                today = self._caller(country, role).game_date
                batch, deadlines = decision_batch(sorted(batch, key=event_priority), today)
                if not batch:
                    return True
                lines = "\n".join(
                    f"- [{event.event_id}] {event.event_name}" + (f" (from {event.source})" if event.source != "platform" else "")
                    + (f": {work_detail(event)}" if event.detail else "") for event in batch)
                if deadlines:
                    lines = ("Decide timed events first, before patrols and routines. Use the current option "
                             "quotes. Check the date before submitting. " + str(deadlines) + "\n" + lines)
                self.runtime.submit(
                    session, WAKE.format(date=today,
                                         events=lines or "- you asked to be woken"),
                    kind="wake", metadata={"events": [event.model_dump() for event in batch]})
                return True

            router = EventRouter(tuple(ROLE_OF), wake)
            for role, saved in self.service.store.get("agent_events/" + key[0], str(country), {}).items():
                router.buckets[role].load(saved)
            self._routers[key] = router
        return self._routers[key]

    def _publish_cabinet(self, country, branch):
        # The issuer has released the file lock. Read the latest revision under
        # the router lock so a concurrent report cannot resurrect an old order.
        with self._work_lock:
            if branch != self.history.scope or self.history.timeline != self.service.observations.timeline:
                return
            for plugin in self.plugins.active():
                if plugin.name == "cabinet_orders":
                    caller = self._caller(country, "supreme_leader")
                    self._router(country).observe(plugin.name, list(plugin.pending_work(caller)), caller.game_date)
                    self._keep(country)
                    return

    def _keep(self, country: int) -> None:
        for role, bucket in self._router(country).buckets.items():
            self._published_work[self.history.scope, country, role] = tuple(bucket.bucket)
        self.service.store.put("agent_events/" + self.history.scope, str(country),
                               {role: bucket.dump() for role, bucket in self._router(country).buckets.items()})

    def emit(self, country_id: int, role: str, event: EventMessage) -> bool:
        """Tell a minister something happened. Returns whether it woke the minister now."""
        if role not in ROLE_OF:
            raise ValueError(f"Unknown role: {role}.")
        with self._work_lock:
            woke = self._router(country_id).join_bucket(role, event)
            self._keep(country_id)
            return woke

    def review_months(self) -> dict[str, int]:
        """Each role's scheduled review interval, keyed the way the plan inspection names roles."""
        return {ROLE_OF[role].value: months for role in ROLE_OF if (months := self.wake_months(role))}

    def mail_work(self, country, today, *, planned=None):
        """One inbox per country. Existing model triggers own their first planning turn."""
        service = self.service
        adapter = service._diplomacy
        if not adapter or not adapter.session_configured:
            return
        office = service._harness_config(country).diplomacy
        if not office or not office.endpoint.enabled or not service._diplomacy_participant(country):
            return
        session = service.session_id
        current_branch = self.history.scope
        decisions = service.store.get("mail_reports/" + current_branch, str(country), {})
        archived = {k for k, decision in decisions.items() if decision.get("archive")}
        rows = service.async_runtime.run(adapter.mail_work(country, planned=planned, archived=archived))
        with self._work_lock:
            if adapter is not service._diplomacy or current_branch != self.history.scope:
                return
            router = self._router(country)
            bucket = router.buckets["diplomacy"]
            reports = service.store.get("mail_reports/" + self.history.scope, str(country), {})
            for mail, evidence, pending in rows:
                key = "mail/" + mail["id"]
                existing = next((e for e in bucket.bucket if e.event_id == key), None)
                if evidence:
                    report_id = "report/" + key
                    if any(e.event_id == report_id for e in router.buckets["supreme_leader"].bucket):
                        router.resolve("supreme_leader", report_id)
                    if existing:
                        router.resolve("diplomacy", key)
                        service.store.event(session, country, "diplomatic_mail_archived" if evidence.get("archived") else "diplomatic_mail_settled",
                                            {"mail_id": mail["id"], **evidence})
                    continue
                detail = json.dumps(mail, ensure_ascii=False)
                if report := reports.get(mail["id"]):
                    if report.get("archive"):
                        continue
                    if report.get("mail_disposition") == "reply":
                        detail += "\nLeader decision: " + report["decision"]
                        detail += "\nReply via mail_send with reply_to=" + mail["id"]
                    else:
                        # Before dispositions were mandatory, a missing choice
                        # was stored as archive=false. Only the leader can decide.
                        leader = router.buckets["supreme_leader"]
                        leader.push(EventMessage(event_id="report/" + key, event_name="diplomatic_report",
                            source="foreign_office", game_date=today, emergency_level_float=leader.config.spike_threshold,
                            detail=detail + "\nPrevious review: " + report["decision"] +
                            "\nConfirm mail_disposition='archive' or 'reply' with work_stack."))
                        detail += "\nAwaiting the leader's choice of archive or reply."
                if existing:
                    if existing.detail == detail and (pending or existing.emergency_level_float):
                        continue
                    router.resolve("diplomacy", key)
                bucket.push(EventMessage(event_id=key, source="galaxy_meeting", event_name="diplomatic_mail",
                            game_date=today, detail=detail,
                            emergency_level_float=0 if pending else bucket.config.spike_threshold))
                if pending:
                    bucket.delivered.add(key)
            self._keep(country)
            return {mail["id"]: proof for mail, proof, _ in rows if proof}

    def wake_due(self) -> list[str]:
        """Called on the platform's tick. Passing time grows and decays every minister's wake
        score; a minister whose review interval has passed gets a review event that reaches
        the threshold by itself."""
        with self._work_lock:
            return self._wake_due()

    def _wake_due(self):
        from .minister_work import observe_work
        service = self.service
        live = service.live_clock()
        today = (live or {}).get("game_date") or service.observations.game_date
        if not today or not service.settings().get("autonomy_enabled", False):
            return []
        now, woken = GameDate.parse(today), []
        marks = "agent_wake/" + self.history.scope
        for empire in service.empires():
            country = empire["country_id"]
            if country in getattr(service.observations, "failed_countries", {}) or not service.empire_enabled(country):
                continue
            mail_only = (service._desktop_native and not service.bridge.is_player(country)
                         and not desktop_managed.participant(service, country))
            if mail_only and not service._diplomacy_ai_connected(country):
                continue
            router = self._router(country)
            if service._diplomacy is not None:
                try:
                    self.mail_work(country, today)
                except (PermissionError, ValueError, RuntimeError) as error:
                    service.store.event(service.session_id, country, "mail_work_failed", {"error": str(error)})
            if mail_only:
                continue  # The correspondence planner handles this office. No domestic mandates.
            try:
                observe_work(service, country, router, today)
            except (ValueError, RuntimeError, OSError) as error:
                service.store.event(service.session_id, country, "agent_work_read_failed", {"error": str(error)})
                if "actor_control_identity_changed" in str(error):
                    # The country disappeared after this round's roster was sampled.
                    # Suspend this actor until the controller rechecks its full reference.
                    if not service.bridge.is_player(country):
                        service.observations.failed_countries[country] = "actor_control_identity_changed"
                    continue
            active = self.plugins.active()
            for plugin in self.plugins.loaded:
                if hasattr(plugin, "pending_work"):
                    tasks = list(plugin.pending_work(self._caller(country, "supreme_leader"))) if plugin in active else []
                    router.observe(plugin.name, tasks, today)
            seen = service.store.get(marks, f"{country}/clock")
            months = max(0, now.ordinal - GameDate.parse(seen).ordinal) / 30 if seen else 0
            service.store.put(marks, f"{country}/clock", str(now))
            from .office_tasks import schedule
            schedule(self, country, router, now)
            woken += [f"{country}/{role}" for role in router.advance(months)]
            for role in ROLE_OF:
                notes = service.store.get("agent_reminders/" + self.history.scope, f"{country}/{role}", [])
                due = [note for note in notes if GameDate.parse(note["date"]).ordinal <= now.ordinal]
                if due:
                    service.store.put("agent_reminders/" + self.history.scope, f"{country}/{role}",
                                      [note for note in notes if note not in due])
                    for note in due:
                        if router.join_bucket(role, EventMessage(
                                event_name="your_own_reminder", detail=note["reason"], game_date=str(now),
                                IsEmergency=True)):
                            woken.append(f"{country}/{role}")
                interval = self.wake_months(role)
                if not interval or service._harness_config(country).role(ROLE_OF[role]) is None:
                    continue
                last = service.store.get(marks, f"{country}/{role}")
                if last and now.ordinal < GameDate.parse(last).add_months(interval).ordinal:
                    continue
                service.store.put(marks, f"{country}/{role}", str(now))
                review = EventMessage(
                    event_id="review/" + role, event_name="scheduled_review", game_date=str(now),
                    detail=f"{interval} month(s) since your last scheduled review",
                    emergency_level_float=router.buckets[role].config.spike_threshold)
                bucket = router.buckets[role]
                if any(e.event_id == review.event_id for e in bucket.bucket):
                    router.resolve(role, review.event_id)
                if router.join_bucket(role, review):
                    woken.append(f"{country}/{role}")
            self._keep(country)
        return woken

    def send(self, country_id: int, role: str, text: str, *, kind: str = "user") -> dict:
        return self.runtime.submit(self.key(country_id, role), text, kind=kind)

    def transcript(self, country_id: int, role: str) -> dict:
        key = self.key(country_id, role)
        chat = self._session(key)
        result = {**chat.transcript(), **self.runtime.state(key), "role": role}
        if key != session_key(self.history.scope, country_id, role):
            raise InterruptedError("The game loaded another timeline")
        return {**result, "timeline": self.history.timeline, "checkpoint_id": self.history.head.get("checkpoint_id")}

    def interrupt(self, country_id: int, role: str) -> dict:
        return {"interrupted": self.runtime.interrupt(self.key(country_id, role))}

    def send_now(self, country_id: int, role: str, input_id: str) -> dict:
        return {"sent": self.runtime.send_now(self.key(country_id, role), input_id)}

    def tail(self, country_id: int, after: int, *, epoch: str | None = None, wait: float = 0.0) -> dict:
        """Events of this empire's ministers after a cursor, waiting up to ``wait`` seconds."""
        keys = {self.key(country_id, role): role for role in ROLE_OF}
        read = self.events.wait if wait > 0 else self.events.after
        arguments = (after, wait) if wait > 0 else (after,)
        result = read(*arguments, epoch=epoch, session_ids=frozenset(keys))
        result["events"] = [{**event, "role": keys[event["session_id"]]} for event in result["events"]]
        return result
