"""Daily gameplay acceptance over existing capability resolution and Broker calls.

This is a durable projection of gameplay intents, not a capability registry or
native execution queue. All writes go through the supplied existing Broker.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import statistics
import time

from incremental_recovered_commands import write_new
from iag.stellaris.execution.native_capabilities import canonical, operation_identity
from iag.stellaris.execution.command_classification import operation_domain


SCHEMA = "ogas.command_watch_plan.v1"
UNCERTAIN = {"execution_pending", "accepted_unverified", "indeterminate"}
COMPLETED = {"execution_observed", "live_verified"}
HISTORY_SCHEMA = "ogas.command_watch_intent_history.v2"
LEGACY_HISTORY_SCHEMA = "ogas.command_watch_intent_history.v1"
HISTORY_MAX_BYTES = 16*1024**2
HISTORY_MAX_INTENTS = 65536


def read_watch_history(path, save_sha256):
    """Only intent suppression survives an exact saved-world handoff."""
    path = Path(path)
    if path.stat().st_size > HISTORY_MAX_BYTES:
        raise ValueError("Watch intent history exceeds 16 MiB")
    value = json.loads(path.read_text())
    keys = {"schema", "build_id", "sdk_fingerprint", "effective_content_identity",
            "actor_country_id", "save_sha256", "next_tick", "source_evidence", "intents"}
    if value.get("schema") == HISTORY_SCHEMA:
        keys.add("search_cursors")
    if (set(value) != keys or value["schema"] not in {HISTORY_SCHEMA, LEGACY_HISTORY_SCHEMA}
            or value["save_sha256"] != save_sha256):
        raise ValueError("Watch intent history does not match the exact continuation save")
    if type(value["next_tick"]) is not int or not 0 <= value["next_tick"] <= 1_000_000:
        raise ValueError("Invalid continuation tick")
    if not isinstance(value["intents"], list) or len(value["intents"]) > HISTORY_MAX_INTENTS:
        raise ValueError("Invalid Watch intent list")
    names = set()
    for row in value["intents"]:
        row_keys = {"command_name", "phase", "request_ids"}
        if value["schema"] == HISTORY_SCHEMA:
            row_keys.add("intent_key")
        identity = row.get("command_name"), row.get("intent_key", "")
        if (set(row) != row_keys
                or not isinstance(row["command_name"], str) or identity in names
                or not isinstance(row.get("intent_key", ""), str)
                or row.get("intent_key", "") and (len(row["intent_key"]) != 64 or
                    any(c not in "0123456789abcdef" for c in row["intent_key"]))
                or row["phase"] not in {"completed", "pending"}
                or not isinstance(row["request_ids"], list) or not row["request_ids"]
                or not all(isinstance(i, str) and 0 < len(i) <= 96 for i in row["request_ids"])):
            raise ValueError("Invalid or duplicate Watch intent; never import executable parameters")
        names.add(identity)
    cursors = value.get("search_cursors", {})
    if not isinstance(cursors, dict) or len(cursors) > 351:
        raise ValueError("Invalid Watch search cursor map")
    for name, cursor in cursors.items():
        if (not isinstance(name, str) or not isinstance(cursor, dict)
                or set(cursor) != {"search_offset", "domain_offset", "provider_offset"}
                or any(type(v) is not int or not 0 <= v <= 4096 for v in cursor.values())
                or cursor["provider_offset"] > 15):
            raise ValueError("Invalid non-executable Watch search cursor")
    return value


def compile_watch_plan(frontier, knowledge, contracts, *, actor_country_id):
    """All SDK entries remain visible, including unresolved construction gaps."""
    by_name = {}
    for grade, capability in contracts:
        by_name.setdefault(capability.command_name, []).append({
            "action_type":capability.tool.action_type, "grade":grade,
            "construction_source":capability.construction_source,
            "scope":capability.scope,
        })
    watches = []
    for name, row in sorted(frontier.rows.items()):
        rules, guards = knowledge.inputs(name)
        watches.append({"command_name":name, "class_name":row["class_name"],
            "operation_domain":operation_domain(name),
            "actor_source":"current_invocation_country_and_proven_object_relationships",
            "parameters":row["parameters"], "routes":row["routes"], "gaps":row["gaps"],
            "script_rules":rules, "native_guards":guards, "contracts":by_name.get(name, []),
            "validation":"existing_NativeCommandBuilder_and_current_IsValid",
            "submission":"ExecutionBroker_NativeRuntimeBackend_Session_Post",
            "effect":"shared_current_native_postcondition_query_or_explicit_effect_gap",
            "completion_policy":"suppress_exact_completed_or_pending_intents_not_command_types",
            "uncertain_policy":"retain_request_and_reconcile_never_repost",
            "reactivation":"recheck_unmet_rules_and_resolver_gaps_every_day"})
    return {"schema":SCHEMA, "build_id":frontier.sdk["build_id"],
        "sdk_fingerprint":frontier.fingerprint, "actor_country_id":actor_country_id,
        "effective_content_identity":knowledge.document["effective_content_identity"],
        "content_fingerprint":knowledge.content.fingerprint, "watches":watches}


class DailyCommandWatches:
    def __init__(self, output, context, *, compile_plan, state, resolve, dispatch,
                 advance, request_history, stopped=lambda:False, intent_history=None, checkpoint=None,
                 begin_day=None, search_cursors=None, metrics=None, resolve_day=None):
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=False, mode=0o700)
        self.context = dict(context)
        self.compile_plan, self.state, self.resolve, self.dispatch = compile_plan, state, resolve, dispatch
        self.advance, self.request_history, self.stopped = advance, request_history, stopped
        self.last_status, self.ready_tick, self.last_plan = {}, {}, None
        self.posted, self.playable, self.execution_observed = set(), set(), set()
        self.total_days = 0
        self.intent_history = intent_history
        self.checkpoint = checkpoint
        self.begin_day, self.search_cursors, self.metrics = begin_day, search_cursors, metrics
        self.resolve_day = resolve_day
        self.completed_intents, self.pending_intents = set(), set()
        self.legacy_completed, self.legacy_pending = set(), set()

    @staticmethod
    def intent_key(candidate, name):
        if hasattr(candidate, "context"):
            # Enumerating both intrinsic bool values is not a new user intent
            # to flip the same setting back tomorrow. Different typed targets
            # remain independently eligible for automatic acceptance.
            return operation_identity(candidate, coalesce_boolean_goals=True)
        return hashlib.sha256(canonical([name, candidate.target]).encode()).hexdigest()

    def intent_allowed(self, candidate, name=None):
        name = name or candidate.command_name
        key = self.intent_key(candidate, name)
        return (name not in self.legacy_completed | self.legacy_pending
                and key not in self.completed_intents | self.pending_intents)

    def _checkpoint(self, plan, tick, directory, *, phase='after_submissions_before_step', step=None):
        if self.checkpoint is None:
            return
        # Persist completed gameplay before entering the next day's uncertain
        # step/status boundary. The original step journal remains authoritative.
        saved = self.checkpoint(phase=phase, tick=tick, step=step)
        self.persist_intents(plan,tick,directory,saved)

    def persist_intents(self, plan, tick, directory, saved):
        """One exact save boundary, including a final confirmed-day handoff."""
        intents = {(r["command_name"],r.get("intent_key", "")):dict(r, intent_key=r.get("intent_key", ""))
                   for r in (self.intent_history or {}).get("intents", [])}
        for row in self.request_history():
            if row["actor_country_id"] != self.context["country_id"]:
                continue
            phase = ("completed" if row["phase"] in COMPLETED else
                     "pending" if row["phase"] in UNCERTAIN | {"watch_dispatch_intent"} else None)
            if phase is None:
                continue
            key = row["command_name"], row.get("acceptance_intent_key",row.get("intent_key", ""))
            intent = intents.setdefault(key, {
                "command_name":row["command_name"], "intent_key":key[1], "phase":phase, "request_ids":[]})
            if phase == "pending":
                intent["phase"] = phase
            if row["request_id"] not in intent["request_ids"]:
                intent["request_ids"].append(row["request_id"])
        history = {k:plan[k] for k in ("build_id", "sdk_fingerprint", "effective_content_identity", "actor_country_id")}
        history.update(schema=HISTORY_SCHEMA, save_sha256=saved["sha256"], next_tick=tick,
            source_evidence=str(directory), intents=sorted(intents.values(), key=lambda r:(r["command_name"],r["intent_key"])),
            search_cursors={} if self.search_cursors is None else self.search_cursors())
        write_new(directory/"continuation-save.json", saved)
        if len(history["intents"]) > HISTORY_MAX_INTENTS or len(json.dumps(history,indent=2).encode())+1 > HISTORY_MAX_BYTES:
            write_new(directory/"intent-history-over-budget.json", history)
            raise RuntimeError("Watch intent projection exceeds its recovery budget; save and full ledger retained")
        write_new(directory/"intent-history.json", history)
        self.last_checkpoint = directory

    def _plan(self, tick):
        plan = self.compile_plan()
        digest = hashlib.sha256(canonical(plan).encode()).hexdigest()
        if digest != self.last_plan:
            write_new(self.output/f"plan-{tick:06d}.json", {"sha256":digest, "plan":plan})
            self.last_plan = digest
        return plan

    def run(self, days):
        # Compilation and persistence precede any time-control call.
        plan = self._plan(0)
        inherited_completed, inherited_pending = set(), set()
        first_tick = 0
        if self.intent_history:
            history = self.intent_history
            for key in ("build_id", "sdk_fingerprint", "effective_content_identity", "actor_country_id"):
                if history[key] != plan[key]:
                    raise ValueError("Watch intent history identity changed: " + key)
            names = {row["command_name"] for row in plan["watches"]}
            if any(row["command_name"] not in names for row in history["intents"]):
                raise ValueError("Watch intent history contains an unknown Command")
            inherited_completed = {r["command_name"] for r in history["intents"] if r["phase"] == "completed"}
            inherited_pending = {r["command_name"] for r in history["intents"] if r["phase"] == "pending"}
            for row in history["intents"]:
                if row.get("intent_key"):
                    (self.completed_intents if row["phase"] == "completed" else self.pending_intents).add(row["intent_key"])
                else:
                    (self.legacy_completed if row["phase"] == "completed" else self.legacy_pending).add(row["command_name"])
            first_tick = history["next_tick"]
            write_new(self.output/"inherited-intents.json", {
                "history":history, "new_world_validation_or_effect_qualification":False,
                "meaning":"retain_logical_intent_only_no_replay_no_old_parameters"})
        rows = []
        self.first_tick = first_tick
        for tick in range(first_tick, first_tick+days):
            if self.stopped():
                break
            directory = self.output/f"day-{tick:06d}"
            directory.mkdir(mode=0o700)
            day_start = time.perf_counter()
            before = self.state()
            if before.get("paused") is not True:
                raise RuntimeError("Watch day is not frozen")
            plan = self._plan(tick)
            if tick == first_tick:
                self._checkpoint(plan, tick, self.output/'initial-continuation', phase='initial_frozen')
            history = self.request_history()
            current_completed = {r["command_name"] for r in history
                         if r["actor_country_id"] == self.context["country_id"] and r["phase"] == "live_verified"}
            self.playable.update(current_completed)
            current_observed = {r["command_name"] for r in history
                                if r["actor_country_id"] == self.context["country_id"] and r["phase"] in COMPLETED}
            self.execution_observed.update(current_observed)
            resolved_keys, unknown_keys = set(), set()
            for item in history:
                if item["actor_country_id"] != self.context["country_id"]:
                    continue
                key = item.get("acceptance_intent_key",item.get("intent_key"))
                if item["phase"] in COMPLETED:
                    if key:
                        resolved_keys.add(key)
                    (self.completed_intents if key else self.legacy_completed).add(key or item["command_name"])
                elif item["phase"] in UNCERTAIN | {"watch_dispatch_intent"}:
                    if key:
                        unknown_keys.add(key)
                    (self.pending_intents if key else self.legacy_pending).add(key or item["command_name"])
            self.pending_intents.difference_update(resolved_keys - unknown_keys)
            if self.begin_day is not None:
                self.begin_day(before, tick)
            assessments, timings, latencies = [], [], []
            eligible = [watch for watch in plan['watches'] if watch['command_name'] not in self.legacy_pending]
            decisions = None
            if self.resolve_day is not None:
                resolved = self.resolve_day(eligible,directory,tick)
                if len(resolved) != len(eligible):
                    raise RuntimeError('Read phase did not evaluate every eligible Watch; no Post or Step')
                decisions = {watch['command_name']:result for watch,result in zip(eligible,resolved,strict=True)}
            earlier_posts = ready_after_post = rejected_after_post = 0
            for watch in plan["watches"]:
                start = time.perf_counter()
                name = watch["command_name"]
                record = {"command_name":name, "tick":tick, "game_date":before["game_date"],
                          "world_identity":self.context["world_identity"]}
                if name in self.legacy_pending:
                    record.update(status="effect_unverified", reason="durable_request_pending_no_replay")
                else:
                    result = decisions[name] if decisions is not None else self.resolve(watch, directory, tick)
                    record.update(result["assessment"])
                    if name in current_observed | inherited_completed:
                        # A completed acceptance intent prevents oscillation,
                        # not discovery of tools/parameters for a new intent.
                        record["execution_evidence"] = ("playable_verified" if name in current_completed else
                            "submission_verified" if name in current_observed else "prior_save_intent_complete_not_new_world_proof")
                    candidate = result.get("candidate")
                    if candidate is not None:
                        record["candidate_id"] = candidate.candidate_id
                        record["action_type"] = candidate.tool.action_type
                        record["target"] = candidate.target
                        record["parameter_sources"] = [b.model_dump(mode="json") for b in candidate.bindings]
                        key = self.intent_key(candidate, name)
                        record["intent_key"] = key
                        record["validation_intent_complete"] = not self.intent_allowed(candidate, name)
                        if result.get("execute") is True and self.intent_allowed(candidate, name):
                            if earlier_posts:
                                ready_after_post += 1
                            record['earlier_posts_in_mutation_phase'] = earlier_posts
                            self.ready_tick.setdefault(key, tick)
                            # An intent file is written before dispatch, even if the
                            # Broker connection dies before returning a receipt.
                            intent = {"command_name":name, "candidate_id":candidate.candidate_id,
                                      "tick":tick, "game_date":before["game_date"],
                                      "request_id":result["request_id"], "intent_key":key, "replay":False}
                            write_new(directory/(name+"-dispatch-intent.json"), intent)
                            self.pending_intents.add(key)
                            outcome = self.dispatch(candidate, result["request_id"])
                            record.update(outcome)
                            record["ready_to_post_ticks"] = tick-self.ready_tick[key]
                            latencies.append(record["ready_to_post_ticks"])
                            if outcome.get("submitted") is True:
                                self.posted.add(name)
                                earlier_posts += 1
                            if outcome.get("status") in {"playable_verified", "submission_verified"}:
                                self.execution_observed.add(name)
                                if outcome["status"] == "playable_verified":
                                    self.playable.add(name)
                                self.pending_intents.discard(key)
                                self.completed_intents.add(key)
                            elif outcome.get("status") == "rule_not_satisfied" and not outcome.get("submitted"):
                                self.pending_intents.discard(key)
                                if earlier_posts:
                                    rejected_after_post += 1
                record["previous_status"] = self.last_status.get(name)
                record["became_ready"] = (record.get("candidate_id") is not None
                                          and self.last_status.get(name) not in {"native_valid", "playable_verified", "submission_verified"})
                self.last_status[name] = record["status"]
                elapsed = time.perf_counter()-start
                if decisions is not None:
                    elapsed += sum(record.get('stage_seconds',{}).values())
                record["check_seconds"] = elapsed
                timings.append(elapsed)
                assessments.append(record)
            after = self.state()
            if (after["game_date"] != before["game_date"] or after.get("paused") is not True):
                raise RuntimeError("Game advanced during daily Watch evaluation; no automatic step")
            counts = dict(Counter(r["status"] for r in assessments))
            row = {"tick":tick, "before":before, "after_submissions":after,
                "watch_count":len(plan["watches"]), "evaluated":len(assessments), "statuses":counts,
                "parameter_resolvable_types":sum(r.get("candidate_id") is not None for r in assessments),
                "mean_check_seconds":statistics.fmean(timings) if timings else 0,
                "p95_check_seconds":sorted(timings)[max(0, int(len(timings)*.95+.999)-1)] if timings else 0,
                "ready_to_post_tick_delays":latencies, "assessments":assessments}
            row['decision_policy'] = 'pre_mutation_read_phase' if decisions is not None else 'per_watch_before_dispatch'
            row['ready_intents_revalidated_after_earlier_post'] = ready_after_post
            row['ready_intents_rejected_after_earlier_post'] = rejected_after_post
            row["evaluation_seconds"] = time.perf_counter()-day_start
            if self.metrics is not None:
                row["work_metrics"] = self.metrics()
            write_new(directory/"evaluated.json", row)
            self._checkpoint(plan, tick, directory)
            # If step's reply is lost, this unmatched intent is not replayed.
            write_new(directory/"advance-started.json", {"tick":tick, "days":1, "before":after})
            stepped = self.advance()
            write_new(directory/"advance-completed.json", stepped)
            self.total_days += 1
            self._checkpoint(plan, tick+1, directory/'after-step-continuation',
                             phase='after_confirmed_step', step=stepped)
            rows.append({k:v for k,v in row.items() if k != "assessments"})
            print(json.dumps({"watch_tick":tick,"game_date":before["game_date"],
                "evaluated":len(assessments),"statuses":counts}),flush=True)
        result = {"schema":"ogas.command_watch_run.v1", "context":self.context,
            "days_completed":self.total_days, "daily_summaries":rows,
            "submitted_types":sorted(self.posted), "playable_verified_types":sorted(self.playable),
            "execution_observed_types":sorted(self.execution_observed),
            "inherited_completed_intents":sorted(inherited_completed),
            "inherited_pending_intents":sorted(inherited_pending),
            "time_policy":"evaluate_all_then_exactly_one_day", "broker_queue_depth":None}
        write_new(self.output/"summary.json", result)
        return result
