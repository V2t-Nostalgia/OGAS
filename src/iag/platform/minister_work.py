"""Current game work, keyed by the game object that can settle it."""
import json
from collections import Counter
from uuid import uuid4

from iag.stellaris.execution.event_product import classify_event
from iag.stellaris.execution.topbar_alerts import ALERT_DEPARTMENTS
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.execution.windows_managed_pending import PendingRoute


def research_work(fields):
    work = []
    for area, field in fields.items():
        if field["slot_status"] != "empty":
            continue
        choices = field.get("legal_candidate_ids", ())
        note = f"{area}: idle, {field['stored_research_points']} stored points."
        if choices:
            note += (f" Pick one now from {', '.join(choices)}. "
                     f"do_action(action='start_research', arguments={{'area':'{area}','technology_id':your_pick}})")
        else:
            note += f" Check economy_governance__inspect_native_instances(action_type='start_research', filters={{'area':{{'eq':'{area}'}}}})."
        work.append(("economy", "research/" + area, "start_research", note))
    return work


ALERT_WORK = {
    "alert_negative_income": "Check negative monthly balances against stockpiles and upcoming expenses.",
    "alert_physics_research": "Pick a physics project and verify research started.",
    "alert_society_research": "Pick a society project and verify research started.",
    "alert_engineering_research": "Pick an engineering project and verify research started.",
    "alert_ai_preparing_war": "Identify the empire preparing for war and inspect exposed approaches.",
    "alert_timed_project": "Check the project deadline, location and required ship or research team.",
    "alert_fleet_combat": "Check the battle and retreat window before redirecting reinforcements.",
    "alert_mia": "Identify missing fleets and their return dates before assigning orders.",
    "alert_spynetwork_lacking_power": "Check the spy network's strength and the cost of active operations.",
    "alert_espionage_event": "Inspect the espionage event and any deadline.",
    "alert_can_modify_species": "Review eligible species templates and project costs.",
    "alert_army_combat": "Check the ground battle and available reinforcements.",
    "alert_hostile_in_system": "Identify the hostile contact and its location. Check hostility before moving fleets.",
    "alert_set_war_goal": "Review the war participants, available goals and selection deadline.",
    "alert_can_upgrade_government": "Review government reform options, civic slots and costs.",
    "alert_inactive_civics": "Identify inactive civics and unmet requirements.",
    "alert_can_enter_shroud": "Review Shroud access and entry costs.",
    "alert_hopeless_war": "Assess the war balance and terms for ending the war.",
    "alert_full_occupation": "Identify occupied territory and routes to relieve it.",
    "alert_high_war_exhaustion": "Check exhaustion and the date when peace can be imposed.",
    "alert_cannot_afford_monthly_trade": "Check monthly trades and available funds before the next purchase.",
    "alert_activate_relic": "Review relic effects, cooldowns and activation costs.",
    "alert_site_event": "Inspect the archaeological site and pending choices.",
    "alert_in_breach": "Check the breached resolution and conditions for compliance.",
    "alert_federation_losing_level": "Review federation experience and the next level threshold.",
    "alert_council_election": "Check the galactic council election and voting deadline.",
    "alert_federation_losing_xp": "Inspect sources of federation experience loss.",
    "alert_federation_low_cohesion": "Check cohesion and available envoys.",
    "alert_ideology_in_decline": "Check declining ideology support and its causes.",
    "alert_mia_reinforce": "Check missing reinforcements before ordering replacements.",
    "alert_mia_forced_to_decloak": "Locate the fleet missing after detection and check its return.",
    "alert_mia_forced_to_decloak_by_us": "Check the detected foreign fleet and where it disappeared.",
    "alert_forced_to_decloak": "Check the exposed fleet's position and current orders.",
    "alert_forced_to_decloak_by_us": "Identify the revealed fleet and verify its diplomatic status.",
    "alert_declining_pops": "Check declining populations, migration and colony conditions.",
    "alert_available_council_position": "Review available council positions and eligible candidates.",
    "alert_open_council_position": "Check vacant council seats and eligible leaders.",
    "alert_necrophage_low_pops": "Check available populations before the next elevation.",
    "alert_imminent_situation": "Inspect the situation's next stage, options and deadline.",
    "alert_intel_negative": "Check declining intelligence and available sources.",
    "alert_mia_phase_out_fleet": "Check the phased fleet's return before reassigning it.",
    "alert_astral_rift_event": "Review the astral rift and pending choices.",
    "alert_formless_reward_available": "Inspect the available Formless reward.",
    "alert_astral_action_available": "Review available astral actions and their costs.",
    "alert_mia_fleet_eaten": "Identify the lost fleet and check surviving ships.",
    "alert_situation_blocked": "Check which condition is blocking the situation.",
    "alert_space_fauna_bombardment": "Identify the bombarded colony and attacking fauna.",
    "alert_mia_ship_stolen": "Check the missing ship and remaining fleet strength.",
    "alert_pending_tenet_selection": "Review available tenets and the selection deadline.",
    "alert_empire_contesting_custody": "Inspect the challenge to custody and the empires involved.",
    "alert_custodian_contested": "Review the contested custodianship and available responses.",
    "alert_election": "Check election candidates, costs and deadline.",
    "alert_cycle_of_fortune": "Review the effects and duration of the cycle of fortune.",
    "alert_cycle_of_omens": "Review the effects and duration of the cycle of omens.",
    "alert_cycle_of_growth": "Review the effects and duration of the cycle of growth.",
    "alert_cycle_of_prosperity": "Review the effects and duration of the cycle of prosperity.",
    "alert_cycle_of_conflict": "Review the effects and duration of the cycle of conflict.",
    "alert_cycle_of_harmony": "Review the effects and duration of the cycle of harmony.",
    "alert_cycle_of_knowledge": "Review the effects and duration of the cycle of knowledge.",
    "alert_can_delve_shroud": "Check the requirements and cost of delving into the Shroud.",
    "alert_ideological_ban": "Review the ideological ban and its diplomatic consequences.",
    "alert_overlord_ideology_abandonment": "Check the overlord's ideology change and its impact on subjects.",
    "alert_overlord_ideology_adoption": "Check the overlord's new ideology and its impact on subjects.",
    "alert_low_stability": "Check colony stability, amenities, employment and active modifiers. Verify the affected colony after action.",
    "alert_first_contact_stage_done": "Inspect the first contact stage and answer any outstanding choice.",
    "alert_resource_shortage": "Check the deficit, stockpile and monthly flow. Resolve the shortage and verify the balance.",
    "alert_unlock_ascension_perk": "Review available perks and quote activate_ascension_perk.",
    "alert_unassigned_leader": "Inspect idle leaders and suitable vacancies before reassigning anyone.",
    "alert_available_council_agenda": "Quote select_council_agenda, choose one and check the selection. Launch when ready.",
    "alert_unlock_tradition": "Inspect traditions, quote activate_tradition and verify the new adoption.",
    "alert_capped_resources": "Handle shortages and revolts first. Compare available projects and costs against the surplus, or record why to hold it.",
    "alert_unspent_leader_trait_points": "Quote select_leader_trait for the listed leaders and verify the new traits.",
    "alert_council_agenda_ready_for_activation": "Inspect government and quote launch_council_agenda.",
    "alert_assign_advocate": "Check the advocate roster. Assignment requires the player. Sent to the leader.",
}


def alert_work(router, alerts, today, traits):
    counts = Counter(alerts)
    rows, reports = [], []
    for key, count in counts.items():
        detail = ALERT_WORK.get(key, key)
        if key == "alert_unspent_leader_trait_points" and traits:
            detail += " " + json.dumps(traits, ensure_ascii=False)
        for i in range(count):
            identity = f"alerts/{key}/{i}"
            rows.append((responsibility(key), identity, key, detail))
            if key == "alert_assign_advocate":
                reports.append(("supreme_leader", "report/" + identity, key,
                                "Ask the player to assign an advocate. Diplomacy has the roster."))
    router.observe("game/alerts", rows, today)
    router.observe("game/alert_reports", reports, today)


def _unstaffed_stability_effects(approaches, records):
    """Match per-job stability modifiers to this colony's actual workers."""
    import re
    from decimal import Decimal
    if not records or not all(records):
        return {}
    active = {job["type"] for job in records if job.get("type") and Decimal(job.get("workforce", "0")) > 0}
    result = {}
    for key, effects in approaches.items():
        jobs = set(re.findall(r"\bjob_(\w+)_stability_add=", " ".join(effects)))
        if jobs - active:
            result[key] = sorted(jobs - active)
    return result


def situation_work(index, country, rules=None):
    from iag.stellaris.state.domain_facts import fields, nested
    for sid, raw in nested(index, "situations", "situations").items():
        row = fields(raw)
        if row.get("country") != str(country) or row.get("killed") == "yes":
            continue
        if "deficit" in str(row.get("type")):
            detail = {key: row.get(key) for key in ("type", "stage", "progress", "last_month_progress", "approach")}
            if rules is not None:
                detail.update(final_stage_end=rules.situation_ends.get(row["type"]),
                              approaches=rules.situation_approaches.get(row["type"], []),
                              check_eligibility={"tool": "inspect_domain_situation_log",
                                  "arguments": {"action": "set_situation_approach", "where": {"situation_id": sid}}})
            if detail.get("final_stage_end") and row.get("last_month_progress"):
                from math import ceil
                step = float(row["last_month_progress"])
                if step > 0 and row.get("progress") is not None:
                    remaining = detail["final_stage_end"] - float(row["progress"])
                    detail["estimated_months_at_last_rate"] = max(0, ceil(remaining / step))
            detail.update(situation_id=sid, consequence="Default can downgrade buildings, remove assault armies and randomly delete military ships. Check relief before spending.")
            for role in ("economy", "supreme_leader", "military"):
                yield role, f"situation/{sid}", "resource_deficit", json.dumps(detail)
            continue
        target = dict(row.get("target") or ())
        if target.get("type") != "planet" or not str(target.get("id")).isdigit():
            continue
        planet = int(target["id"])
        planet_data = fields(index.planets().get(planet))
        if planet_data.get("owner") not in (None, str(country)):
            continue
        colony = planet_data.get("colony")
        if "revolt" not in str(row.get("type")):
            continue
        detail = {key:row.get(key) for key in ("type", "stage", "progress", "last_month_progress", "approach")}
        detail.update(situation_id=sid, planet_id=planet, colony_id=colony)
        if rules is not None:
            from math import ceil
            from iag.stellaris.state.fleet_profiles import float_scalar
            end = rules.situation_ends.get(row["type"])
            step = float_scalar(raw, "last_month_progress")
            progress = float_scalar(raw, "progress")
            if end is not None and progress is not None and step and step > 0:
                detail.update(final_stage_end=end, estimated_months_at_last_rate=max(0, ceil((end - progress) / step)))
            detail["approaches"] = rules.situation_approaches.get(row["type"], [])
            if detail["approaches"]:
                if factors := rules.revolt_progress.get(row["type"]):
                    detail["progress_conditions"] = factors
                detail["approach_rules"] = rules.situation_effects[row["type"]]
                detail["switch"] = "Switching replaces the current effects. Compare upkeep and staffed jobs first."
                if str(colony).isdigit():
                    from iag.stellaris.state.fleet_profiles import integer_values
                    block = index.numeric_map("colony").get(int(colony))
                    if block:
                        values = fields(block)
                        jobs = index.numeric_map("pop_jobs")
                        refs = integer_values(block, "pop_jobs")
                        records = [fields(jobs.get(ref)) for ref in refs]
                        detail["colony"] = {"stability": values.get("stability"),
                            "free_amenities": values.get("free_amenities"),
                            "workforce_raw": {job["type"]: job.get("workforce") for job in records
                                              if job.get("type") and job.get("max_workforce") not in ("0", "-1", None)},
                            "jobs_complete": bool(refs) and all(records)}
                        missing = _unstaffed_stability_effects(detail["approach_rules"], records)
                        if missing:
                            detail["no_current_stability_bonus"] = missing
                            detail["reason"] = "No workers in these jobs. The per-job stability bonus is zero until staffed."
            detail["check_eligibility"] = {"tool": "inspect_domain_situation_log",
                                           "arguments": {"action": "set_situation_approach", "where": {"situation_id": sid}}}
        for role in ("economy", "supreme_leader"):
            yield role, f"situation/{sid}", "planetary_revolt", json.dumps(detail)
        if any(rule["condition"] == "planet_garrison_strength" and rule["monthly_progress"] == "subtract"
               for rule in detail.get("progress_conditions", ())):
            detail["brief"] = ("Check inspect_domain_planet_armies for this colony. Compare actual ground strength, "
                               "transport arrival or recruitment time with the revolt deadline. "
                               "Report available relief to the economy department.")
            yield "military", f"situation/{sid}", "planetary_revolt", json.dumps(detail)


def civilian_danger(index, country):
    from iag.stellaris.state.fleet_profiles import (
        bare_scalar, float_scalar, integer_scalar, integer_values, optional_section, owned_fleet_ids, repeated_integer,
    )
    fleets = index.optional_numeric_map("fleet")
    for fid in owned_fleet_ids(index.numeric_map("country")[country]):
        raw = fleets.get(fid)
        if not raw or ("in_combat_with" not in raw and "evade_hostiles_order" not in raw):
            continue
        kind = bare_scalar(raw, "ship_class")
        if kind not in ("shipclass_science_ship", "shipclass_constructor", "shipclass_colonizer"):
            continue
        combat = optional_section(raw, "combat")
        enemies = repeated_integer(optional_section(combat, "in_combat_with"), "fleet")
        evading = "evade_hostiles_order" in raw
        if not enemies and not evading:
            continue
        where = optional_section(combat or raw, "coordinate")
        hulls = index.optional_numeric_map("ships")
        ship_ids = integer_values(raw, "ships")
        hull = {sid: hp for sid in ship_ids if (hp := float_scalar(hulls.get(sid) or "", "hitpoints")) is not None}
        detail = json.dumps({"fleet_id": fid, "ship_class": kind, "system_id": integer_scalar(where, "origin"),
                             "ship_ids": ship_ids, "hitpoints": hull,
                             "hostile_fleet_ids": enemies, "evading": evading})
        for role in ("military", "economy", "supreme_leader"):
            yield role, f"civilian_combat/{fid}", "civilian_under_attack", detail


def observe_civilian_battles(service, country, router, index, date):
    from iag.stellaris.state.fleet_profiles import integer_values, owned_fleet_ids
    from .office_tasks import scope
    book = scope(service, country, "civilian_battles")
    previous = service.store.get(book, "active", {})
    rows = list(civilian_danger(index, country))
    current = {key: json.loads(detail) for _, key, _, detail in rows}
    router.observe("game/civilian_combat", rows, date)
    if previous == current:
        return
    outcomes = []
    if previous.keys() - current.keys():
        fleets = index.optional_numeric_map("fleet")
        owned = owned_fleet_ids(index.numeric_map("country")[country])
        members = {sid: fid for fid in owned for sid in integer_values(fleets.get(fid) or "", "ships")}
        for key in previous.keys() - current.keys():
            last = previous[key]
            survivors = {sid: members[sid] for sid in last["ship_ids"] if sid in members}
            missing = sorted(set(last["ship_ids"]) - survivors.keys())
            name = "civilian_missing_after_battle" if missing else "civilian_out_of_combat"
            detail = json.dumps({**last, "missing_ship_ids": missing, "current_fleets": survivors})
            for role in ("economy", "military", "supreme_leader"):
                outcomes.append((role, f"battle_result/{last['fleet_id']}/{date}", name, detail))
    if outcomes:
        router.observe("game/battle_results", outcomes, date, complete=False)
    service.store.put(book, "active", current)


PENDING_DIPLOMACY = {"game/respond_to_diplomatic_action", "game/vote_on_diplomatic_action"}

TIMED_SOURCES = PENDING_DIPLOMACY | {"game/events"}


def pending_detail(row, world):
    raw = getattr(row, "expire_date_raw", None)
    now = getattr(world, "native_game_date", None)
    if not raw or not now:
        return row.model_dump_json()
    from iag.harness.calendar import GameDate
    date = GameDate.parse(world.game_date)
    days = raw // 24 - now // 24
    if date.ordinal + days < 0:
        return row.model_dump_json()
    return json.dumps({**row.model_dump(), "expire_date": str(date.add_days(days))})


def event_priority(event):
    if event.event_name in ("resource_deficit", "planetary_revolt", "civilian_under_attack", "start_research"):
        return (0, "")
    if event.event_name in ("alert_physics_research", "alert_society_research", "alert_engineering_research"):
        return (0, "")
    if event.source in ("game/revolts", "game/civilian_combat"):
        return (1, "")
    if event.source in PENDING_DIPLOMACY:
        return (0, json.loads(event.detail).get("expire_date") or "")
    if event.source == "game/events":
        end = json.loads(event.detail).get("expire_date")
        return (0, end) if end else (1, "")
    return (2 if event.source == "game/construction" else 3, "")


def work_detail(event):
    """Show the minister each decision once, with its label, price and effects."""
    if event.source != "game/events":
        return event.detail
    row = json.loads(event.detail)
    quote = row.get("quotation")
    if not quote or "window" not in quote:
        return event.detail
    window = quote["window"]
    options = {o["option_index"]: o for item in window["events"] for o in item["options"]}
    choices = []
    for choice in quote["choices"]:
        data = choice["evidence"]
        option = choice["option"]["option_index"]
        effects = {k: data[k] for k in ("price", "price_status", "effect_disclosure", "followups",
                   "country_flags", "country_modifiers", "resource_keys", "scoped_modifiers")
                   if data.get(k) not in (None, [], {})}
        choices.append({"index": option, "label": options[option]["label"], "arguments": choice["arguments"], **effects})
    return json.dumps({"observed": window["observed_at"], "scope": row.get("scope"),
                       "expires": row.get("expire_date"), "choices": choices}, ensure_ascii=False)


def timed_events(events):
    return [{"id": e.event_id, "expires": end} for e in events
            if e.source in TIMED_SOURCES
            and (end := json.loads(e.detail).get("expire_date"))]


def decision_batch(events, today):
    """A busy minister may receive a quote days after its deadline.

    Keep the original task until a complete native observation resolves it.
    On the deadline itself the game still decides whether a choice is open.
    """
    from iag.harness.calendar import GameDate
    deadlines = timed_events(events)
    if not deadlines or not today:
        return events, deadlines
    now = GameDate.parse(today)
    expired = {row["id"] for row in deadlines if GameDate.parse(row["expires"]) < now}
    return ([e for e in events if e.event_id not in expired],
            [row for row in deadlines if row["id"] not in expired])


def responsibility(key):
    key = key.lower()
    if key in ALERT_DEPARTMENTS:
        return ALERT_DEPARTMENTS[key]
    if any(word in key for word in ("war", "fleet", "army", "invasion", "combat", "hostile", "piracy", "bombardment", "naval", "defense")):
        return "military"
    if any(word in key for word in ("diplo", "treaty", "vote", "federation", "community", "envoy", "rival", "agreement", "first_contact", "contact", "advocate")):
        return "diplomacy"
    return "economy"


def reconcile_choices(router, source, rows, today, *, complete):
    """A proposal can expire. Its absence proves only that the choice has disappeared."""
    current = {(role, key) for role, key, *_ in rows}
    for role, bucket in router.buckets.items():
        for i, event in enumerate(bucket.bucket):
            key = (role, event.event_id)
            if event.source == source and complete and key not in current:
                detail = event.detail
                if source == "game/events":
                    row = json.loads(detail)
                    detail = json.dumps({k: row[k] for k in ("open_event_id", "event_key", "scope", "expire_date") if k in row})
                elif source in PENDING_DIPLOMACY:
                    row = json.loads(detail)
                    detail = json.dumps({k: row[k] for k in ("pending_action_id", "action_tag", "actor_country_id",
                                         "recipient_country_id", "expire_date") if k in row})
                bucket.bucket[i] = event.model_copy(update={
                    "source": "review/" + source, "event_name": "verify_outcome",
                    "detail": event.event_name + " no longer pending. Check the receipt or record expiry. " + detail})
                bucket.delivered.discard(event.event_id)
                bucket.attractor = max(bucket.attractor, bucket.config.spike_threshold)
            elif event.source == "review/" + source and key in current:
                bucket.bucket[i] = event.model_copy(update={"source": source})
    # The option worker raises the wake signal only after validating multiple choices.
    router.observe(source, rows, today, complete=complete, notify=source != "game/events")


def consumed_by_order(order, country, ident):
    if order.get("verified"):
        return True
    if not order.get("accepted"):
        return False
    evidence = order.get("evidence") or {}
    native = evidence.get("native_result", {}).get("evidence", {}).get("backend_evidence", {})
    receipt = native.get("execution_receipt", {})
    result = receipt.get("native_runtime_result", {})
    return (receipt.get("submitted") and result.get("country_id") == country and result.get("outcome") == "confirmed"
            and result.get("detail") == "native_postcondition_open_event_consumed"
            and str(evidence["offered_parameters"]["open_event_id"]) == ident)


def settle_consumed(service, country, router, current):
    from .office_tasks import quoted_choice, scope
    book = scope(service, country, "event_orders")
    orders = service.store.items(book)
    # A popup dismissed while we were checking it never became minister work.
    # Keep outstanding orders for receipt reconciliation.
    for role, bucket in router.buckets.items():
        for task in tuple(bucket.bucket):
            if task.source != "game/events":
                continue
            ident = task.event_id.split("/")[1]
            if ident not in current and not orders.get(ident) and not quoted_choice(task):
                router.resolve(role, task.event_id)
    for ident, order in orders.items():
        if not order or ident in current:
            continue
        if not (order.get("manual") or consumed_by_order(order, country, ident)):
            continue
        roles = []
        event_key = None
        for role, bucket in router.buckets.items():
            for task in tuple(bucket.bucket):
                if (task.source in ("game/events","review/game/events")
                        and task.event_id.split("/")[1] == ident):
                    roles.append(role)
                    event_key = task.event_id.split("/", 2)[-1]
                    router.resolve(role, task.event_id)
        if event_key in {f"deficit.{n}" for n in (110, 130, 145, 160, 175, 190, 205, 220)}:
            from iag.plugin.event import EventMessage
            for office in ("economy", "military", "supreme_leader"):
                router.buckets[office].push(EventMessage(
                    event_id=f"deficit_result/{ident}", event_name="deficit_resolution",
                    source="treasury", game_date=service.observations.game_date,
                    detail=f"{event_key} closed. Check country_defaulted and current resource balance. "
                           "Default downgrades buildings, removes offensive armies and deletes military ships "
                           "with 50% probability per ship. Recount fleets before attributing losses.",
                    IsEmergency=True))
        service.store.event(service.session_id, country, "event_consumed",
                            {"id":ident, "role":roles[0] if roles else order.get("role"),
                             "run_id":order.get("run_id"), "effect_verified":bool(order.get("verified"))})
        if not order.get("manual"):
            service.store.put(scope(service, country, "consumed_events"), ident, {
                "run_id": order.get("run_id"), "verified": bool(order.get("verified")),
                "choice": order.get("evidence", {}).get("offered_parameters"),
            })
        service.store.put(book, ident, {})


def proposal_status(service, country, target):
    from .office_tasks import scope
    key = f"{target['target_country_id']}/{target['proposal']}"
    return service.store.get(scope(service, country, "proposals"), key)


def track_proposal(service, country, target, run):
    from .office_tasks import scope
    from iag.stellaris.execution.player_diplomacy_receipts import PROPOSALS
    if not PROPOSALS[target["proposal"]][2]:
        return {"stage": "submitted", "target": target}
    row = dict(target=target, run_id=run, stage="sent", submitted=service.observations.game_date)
    key = f"{target['target_country_id']}/{target['proposal']}"
    service.store.put(scope(service, country, "proposals"), key, row)
    return row


def proposal_witness(service, country, response):
    """Retain a short-lived pending ID even when a later live frame has no mailbox entry."""
    from .office_tasks import scope
    evidence = response.evidence.get("save_evidence") or {}
    stage = {"proposal_sent": "awaiting_reply", "proposal_declined": "declined",
             "relationship_observed": "established"}.get(evidence.get("effect_stage"))
    if not stage:
        return
    target = evidence["expected"]
    key = f"{target['target_country_id']}/{target['proposal']}"
    ns = scope(service, country, "proposals")
    row = service.store.get(ns, key)
    if not row or row["run_id"] != response.request_id:
        return
    after = evidence["observed"]["after"]
    previous = row.get("witness")
    witness = {"date": evidence["save_date"], "stage": stage, "ids": sorted(
        (after["pending"].keys() | after["responses"].keys()) -
        (evidence["observed"]["before"]["pending"].keys() | evidence["observed"]["before"]["responses"].keys()))}
    if previous and previous["stage"] == stage and previous["ids"] == witness["ids"]:
        return
    row = {**row, "witness": witness}
    if evidence["save_date"] >= row.get("observed", row["submitted"]) and row["stage"] != "reviewed":
        row.update(stage=stage, last=after, observed=evidence["save_date"])
    service.store.put(ns, key, row)
    service.store.event(service.session_id, country, "proposal_observed", row)


def review_proposals(service, country, router, world):
    from .office_tasks import scope
    from iag.stellaris.execution.player_diplomacy_receipts import measure
    ns = scope(service, country, "proposals")
    tasks = []
    complete = True
    for key, row in service.store.items(ns).items():
        target = row["target"]
        if world.game_date < row.get("observed", row["submitted"]):
            complete = False
            continue  # Only this proposal has a newer archived witness.
        state = measure("propose_diplomatic_action", target, country, world.index, row.get("last"))
        if state is None:
            continue
        stage = row["stage"]
        if all(state["flags"]):
            stage = "established"
        elif stage == "established":
            stage = "ended"
        elif state["pending"]:
            stage = "awaiting_reply"
        elif stage not in {"ended", "reviewed"}:
            acted = set(row.get("last", {}).get("pending", {})) | set(row.get("witness", {}).get("ids", ()))
            stage = ("declined" if any(state["responses"].get(i) == "decline" for i in acted)
                     else "outcome_unknown" if stage != "declined" else stage)
        if stage != row["stage"] or row.get("last") != state:
            row = {**row, "last": state, "stage": stage, "observed": world.game_date}
            service.store.put(ns, key, row)
            service.store.event(service.session_id, country, "proposal_observed", row)
        if stage in {"declined", "outcome_unknown"}:
            tasks.append(("diplomacy", "proposal/" + key, "review_proposal",
                          json.dumps({**row, "next": "Check both relations. Record the changed conditions before retrying."})))
    router.observe("game/proposals", tasks, world.game_date, complete=complete)


def reconcile_colony_roster(router, actor):
    # A missing deposit or construction item says nothing about sovereignty.
    # The owner's current roster is authoritative even on a partial economy read.
    from iag.stellaris.state.fleet_profiles import integer_values
    owned = set(integer_values(actor, "owned_planets"))
    for role, bucket in router.buckets.items():
        for item in tuple(bucket.bucket):
            if item.source in {"game/construction", "game/colonies", "game/occupation"}:
                if int(item.event_id.split("/")[-1]) not in owned:
                    router.resolve(role, item.event_id)


def observe_research(router, world, country):
    slots = set()
    fields = world.research_profile(owner=country, game_root=None)["fields"]
    for area, field in fields.items():
        if field["slot_status"] in ("empty", "selected"):
            router.observe("game/research/" + area, research_work({area: field}), world.game_date)
            if field["slot_status"] == "empty":
                slots.add(f"alert_{area}_research")
    return slots


def observe_work(service, country, router, today):
    observations = service.observations
    world = getattr(observations, "review_world", observations.world)(country)
    if world is None:
        return
    # Each empire is read in a different frame. Check coherence within that frame.
    observed = world.game_date
    dates = getattr(world, "domain_timestamps", {})
    def complete(domain):
        stamp = dates.get(domain, {})
        return stamp.get("status") != "partial" and stamp.get("game_date", observed) == observed
    research_slots = observe_research(router, world, country) if complete("research") else set()
    if not service.observations.live_active():
        return

    military = dates.get("military", {})
    if "military" in dates and (complete("military") or (
            military.get("game_date") == observed and military.get("unresolved")
            and not any(row.get("type") in ("CFleet", "CShip") for row in military["unresolved"]))):
        observe_civilian_battles(service, country, router, world.index, observed)
        if hasattr(service, "fronts"):
            blocked = [(role, f"front/{plan['id']}", "front_blocked",
                        json.dumps({"id": plan["id"], "blocked": plan["blocked"],
                                    "fleets": plan["fleet_ids"], "waypoints": plan["waypoints"],
                                    "next": "Check available fleets and propose relief before resuming."}, ensure_ascii=False))
                       for plan in service.fronts.status(country).values()
                       if plan.get("fault") and plan["state"] == "paused"
                       for role in ("military", "supreme_leader")]
            router.observe("game/fronts", blocked, observed)
    stamp = dates.get("diplomacy", {})
    if stamp.get("game_date", observed) == observed and stamp.get("status") in (None, "read", "partial"):
        if hasattr(world, "index") and (world.index.optional_section("situations") or
                                        "situations" in getattr(world, "tables", {})):
            active_rules = service._rules
            rules = active_rules.saved_department_actions if active_rules is not None else None
            router.observe("game/revolts", list(situation_work(world.index, country, rules)), observed,
                           complete=complete("diplomacy") or (
                               bool(stamp.get("unresolved")) and
                               all(row.get("type") != "CSituation" for row in stamp["unresolved"])))
    stamp = dates.get("economy", {})
    if stamp.get("game_date", observed) == observed and stamp.get("status") in (None, "read", "partial"):
        economy = world.economy_state(owner=country)
        from .office_tasks import review_colonies
        review_colonies(service, country, economy, router, observed, unresolved=stamp.get("unresolved", ()))
        work = []
        crime_known = True
        for colony in economy["planets"]:
            if colony.get("occupied"):
                continue
            crime = colony.get("metrics", {}).get("crime")
            if crime is None:
                crime_known = False
            elif crime >= 50:
                key = "crime/" + str(colony["colony_id"])
                work.append(("economy", key, "crime", f"{key}: {crime}"))
        router.observe("game/colonies", work, observed, complete=crime_known)
        actor = getattr(world, "tables", {}).get("country", {}).get(country)
        if actor and "owned_planets" in actor:
            reconcile_colony_roster(router, actor)
    relations = dates.get("diplomacy", {})
    if complete("diplomacy") or (relations.get("game_date") == observed
            and relations.get("unresolved") and all(row["type"] != "CCountry" for row in relations["unresolved"])):
        review_proposals(service, country, router, world)
    if complete("diplomacy"):
        from iag.stellaris.state.fleet_profiles import active_war_opponents
        from iag.stellaris.state.leader_actions import posts
        wars = active_war_opponents(world.index.text, country, state_index=world.index)[1]
        router.observe("game/war", [(role, f"war/{wid}", "active_war", f"war_id={wid}")
                                  for wid in wars for role in ("military", "diplomacy", "supreme_leader")], observed)
        council = posts(world.index, country, "economy")["council_positions"]
        router.observe("game/council", [("economy", f"council/{p['council_position_id']}", "vacant_council_seat",
                                        str(p["position_type"])) for p in council if p["vacant"]], observed)
    session = service._windows_native_session
    if not session or session.get("build_id") != WINDOWS_462:
        return
    local = country == session["country_id"]
    client = service.executor.native_client()
    if not local:
        session, _ = service._managed_controller().bind(country, read_only=True)
    route = PendingRoute(client, session, local_player=local)
    for action in ("respond_to_diplomatic_action", "vote_on_diplomatic_action", "cast_galactic_vote"):
        try:
            state = route.enumerate(PRODUCT_ACTIONS[action].operation)
        except (RuntimeError, ValueError, OSError) as error:
            if "actor_control_identity_changed" in str(error):
                raise
            service.store.event(service.session_id, country, "agent_work_read_failed",
                                {"action": action, "error": str(error)})
            continue
        if state.country_id != country:
            continue
        if action == "respond_to_diplomatic_action":
            active = [(row.pending_action_id, row) for row in state.actions]
        elif action == "vote_on_diplomatic_action":
            active = [(row.pending_action_id, row) for row in state.votes
                      if row.is_federation_vote and row.vote_state == "unvoted"]
        else:
            row = state.voting_resolution
            active = [(row.resolution_id, row)] if state.is_member and row and row.country_stance == "abstain" else []
        reconcile_choices(router, "game/" + action, [
            ("diplomacy", f"{action}/{key}", action, pending_detail(row, world)) for key, row in active
        ], today, complete=not state.truncated)

    fields = {key: session[key] for key in ("country_id", "world_identity", "instance_id", "token")}
    try:
        opened = client.player_events(request_id="work-" + uuid4().hex, **fields)
    except (RuntimeError, ValueError, OSError) as error:
        if "actor_control_identity_changed" in str(error):
            raise
        service.store.event(service.session_id, country, "agent_work_read_failed",
                            {"action": "player_events", "error": str(error)})
    else:
        if opened["country_id"] != country:
            raise ValueError("Event recipient changed")
        from .office_tasks import scope
        if not opened.get("truncated"):
            current = {str(row["open_event_id"]) for row in opened["events"]}
            settle_consumed(service, country, router, current)
        previous = {item.event_id: json.loads(item.detail) for bucket in router.buckets.values()
                    for item in bucket.bucket if item.source == "game/events"}
        def event_detail(row):
            key = f"event/{row['open_event_id']}/{row['event_key']}"
            prior = previous.get(key, {})
            quote = prior.pop("quotation", None)
            if quote and prior == row:
                return json.dumps({**row, "quotation": quote}, ensure_ascii=False)
            if prior and prior != row:
                service.store.put(scope(service,country,"event_attempts"),key,{})
            return json.dumps(row, ensure_ascii=False)
        reconcile_choices(router, "game/events", [
            (classify_event(row["event_key"] or "", row.get("event_type")).department,
             f"event/{row['open_event_id']}/{row['event_key']}", "select_event_option",
             event_detail(row)) for row in opened["events"]], today, complete=not opened.get("truncated"))

    # The top bar uses the current campaign date, not the date of an earlier domain read.
    live = client.inspect_campaign_identity()
    bar = client.inspect_player_topbar(country_id=country, session=session,
                                       game_date=None if live.get("live_topbar") else live["raw_date"])
    today = bar.get("observed_date", live["date"])
    messages = [n["type_key"] for n in bar["notifications"]]
    unknown = messages.count(None)
    if country == service.bridge.player_country_id():
        service.last_notification_coverage = (service.session_id, service.observations.timeline, country,
                                              {"game_date": today, "unclassified": unknown})
    # A missing notification key is a coverage gap, not an actionable order.
    router.observe("game/unclassified", [], today)
    if unknown:
        service.store.event(service.session_id, country, "notification_coverage",
                            {"game_date": today, "unclassified": unknown})
    traits = {}
    if complete("diplomacy"):
        from iag.stellaris.execution.council_governance_t378 import _leader, available_traits
        from iag.stellaris.state.fleet_profiles import integer_values
        actor = world.index.numeric_map("country")[country]
        for ref in integer_values(actor, "owned_leaders"):
            leader = _leader(world.index, country, ref)
            if leader and (keys := available_traits(leader)):
                traits[ref] = keys
    alerts = bar["alerts"]
    if alerts is not None:
        # The topbar can cross a completion while the scheduler reads the other empire.
        active = set(alerts) & {"alert_physics_research", "alert_society_research", "alert_engineering_research"}
        if active != research_slots and hasattr(observations, "country_snapshot"):
            point = observations.country_snapshot(country, market=False)
            if point is not None:
                research_slots = observe_research(router, point, country)
        # The research task already identifies the area and stored points.
        alert_work(router, [key for key in alerts if key not in research_slots], today, traits)
    elif not local and complete("diplomacy"):
        # No controller topbar in a managed empire. Use its own saved choice pools.
        alert_work(router, ["alert_unspent_leader_trait_points"] if traits else [], observed, traits)
    router.observe("game/notifications", [
        (responsibility(key), f"notifications/{key}/{i}", key, key)
        for key, count in Counter(k for k in messages if k).items() for i in range(count)], today,
        complete=not unknown)
