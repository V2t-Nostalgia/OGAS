"""Standing orders and work whose outcome can be read back from the game."""
from contextvars import ContextVar
import ast
import json
import re
import threading
import time
import uuid

from iag.agent.python_tool import PartialExecution, ProgramTimeout
from iag.agent.tools import Tool, ToolCall
from iag.core.tool_timing import measure
from iag.harness.calendar import GameDate

ROUTINE_TICK = ContextVar("routine_tick", default=None)
ROUTINE_HOLDS = ContextVar("routine_holds", default={})
EVENT = "select_event_option"
QUERY = "event_choices__inspect_native_instances"
REFRESH = {"tool": QUERY, "arguments": {"action_type": EVENT, "limit": 16}}


def scope(service, country, name):
    return f"{name}/{service.session_id}/{service.observations.timeline}/{country}"


def choice_lock(agent, book, event):
    """A manual reservation and both submit paths compete only for this open event."""
    from weakref import WeakValueDictionary
    from threading import RLock
    from iag.core.tool_timing import acquire
    with agent._choice_lock:
        if not hasattr(agent, "_event_locks"):
            agent._event_locks = WeakValueDictionary()
        lock = agent._event_locks.setdefault((book, str(event)), RLock())
    return acquire(lock, "event_choice_wait")


def choose(agent, country, role, args, call):
    service = agent.service
    handle = args.get("instance_id")
    refresh = REFRESH
    if "open_event_id" in args:
        refresh = {"tool": QUERY, "arguments": {**REFRESH["arguments"],
                   "filters": {"open_event_id": {"eq": args["open_event_id"]}}}}
    if not handle:
        return {"accepted": False, "error": "Use execution_arguments from the current option", "refresh": refresh}
    port = service.native_ports.adapters["event_choices"].service(service.session_id, country)
    try:
        offered = port._offer_action(handle)
    except (ValueError, KeyError, FileNotFoundError) as error:
        return {"accepted": False, "error": str(error), "refresh": refresh}
    target = offered.target.model_dump()
    if offered.action_type != EVENT or any(target.get(k) != v for k, v in args.items() if k != "instance_id"):
        return {"accepted": False, "error": "event_target_mismatch", "refresh": REFRESH}
    key = str(target["open_event_id"])
    book = scope(service, country, "event_orders")
    with choice_lock(agent, book, key):
        last = service.store.get(book, key, {})
        if last.get("manual"):
            return {"accepted":False,"error":"player_reserved_event"}
        if last.get("accepted") or last.get("pending"):
            return {**last, "duplicate": True}
        prior = service.store.get(scope(service, country, "consumed_events"), key)
        if prior:
            return {"accepted": False, "duplicate": True, "previous": prior,
                    "error": "Event already resolved. See previous for the submitted option and receipt."}
        from iag.core.tool_timing import phase
        with phase("event_submit"):
            receipt = agent._submit_action(country, role, EVENT, {"instance_id": handle}, call)
        tier = (receipt.get("evidence") or {}).get("outcome_tier")
        receipt["pre_post"] = "passed" if receipt.get("accepted") else tier or "unconfirmed"
        if receipt.get("accepted") or (receipt.get("evidence") or {}).get("outcome_tier") in (
                "indeterminate", "submitted_unverified", "accepted_unverified"):
            service.store.put(book, key, {**receipt, "role":role, "pending": not receipt.get("verified")})
        else:
            receipt["event_id"] = target["open_event_id"]
            receipt["observed_at"] = service.observations.game_date
            receipt["refresh"] = {"tool": QUERY, "arguments": {**REFRESH["arguments"],
                                  "filters": {"open_event_id": {"eq": target["open_event_id"]}}}}
        return receipt


def rule_cards(service, country, keys):
    toolbox = service.rule_toolbox(country)
    cards = []
    for key in dict.fromkeys(keys):
        selector = {"key": key}
        rows = toolbox.call("rules_lookup", selector)["result"]
        if not rows:
            cards.append({"key": key, "status": "no_effective_definition"})
            continue
        if len(rows) > 1:
            cards.append({"key": key, "families": [r["family"] for r in rows], "status": "choose_family"})
            continue
        selector["family"] = rows[0]["family"]
        source = toolbox.call("rules_source", {**selector, "context_lines": 0})["result"]
        conditions = toolbox.call("rules_conditions", selector)["result"]
        evidence = source["source"]
        text = source["text"]
        cards.append({**selector, "file": evidence["relative_path"], "hash": evidence["sha256"],
                      "layer": evidence["layer_name"], "line": source["start_line"], "stale": source["stale"],
                      "conditions": [r["name"] for r in conditions],
                      "jobs": sorted(set(re.findall(r"job_([a-z0-9_]+)_add\b", text))),
                      "effects": [line.strip() for line in text.splitlines() if re.search(
                          r"housing|job_|upkeep|produces|amenities|cost|workforce|research|energy|minerals|food|consumer_goods|alloys|base_buildtime|planet_limit|always\s*=\s*no", line)][:32]})
    return {"version": service.rules().package.game_version, "definitions": cards}


def colony_work(economy):
    nation = economy["country"]
    def row(c):
        m, queue = c.get("metrics", {}), c.get("construction", {})
        return {"colony_id": c["colony_id"], "planet_id": c.get("planet_id"), "queue": queue.get("queue_depth"),
                "owner_id": c.get("owner_id"), "controller_id": c.get("controller_id"), "occupied": c.get("occupied"),
                "orders": queue.get("pending_items", []), "planet_size":c.get("planet_size"),
                "districts":[{"type":d["type"], "level":d["level"]} for d in c.get("districts", [])],
                "zones": [{"zone_id": z["zone_id"], "type": z["type"],
                           "buildings": [b["type"] for b in z["buildings"]]} for z in c.get("zones", [])],
                **{k: m.get(k) for k in ("free_housing_raw", "total_housing_raw", "free_jobs_estimate",
                    "unemployed_raw", "free_workforce_raw", "resource_profit", "free_amenities_raw", "final_designation",
                    "crime", "stability", "num_pops_raw", "employed_raw")}}
    return {"colonies": [row(c) for c in economy["planets"] if not c.get("is_colonizing")],
            "colonizing": [{"planet_id":c["planet_id"], "colony_id":c["colony_id"]} for c in economy["planets"]
                           if c.get("is_colonizing")],
            "stock": nation.get("stockpile"), "per_month": nation.get("monthly_balance")}


def economy_readback(domain):
    """Programs also get the same colony and treasury fields as an interactive read."""
    if domain.get("read_status") == "failed":
        return domain
    return {**domain, **colony_work(domain)}


def construction(service, session, country, name, args, receipt):
    target = (receipt.get("evidence") or {}).get("offered_parameters") or args
    if "colony_id" not in target:
        return
    entry = {"action": name, "target": target, "verified": receipt.get("verified"),
             "run_id": receipt.get("run_id"), "error": receipt.get("error")}
    if receipt.get("accepted"):
        profile = service.observations.world(country).economy_state(owner=country)
        planet = next(p for p in profile["planets"] if p["colony_id"] == target["colony_id"])
        entry["before"] = built_count(planet, target)
        service.store.put(scope(service, country, "colony_orders"), receipt["run_id"], entry)
    service.store.event(session, country, "colony_order", entry)


def built_count(planet, target):
    if "zone_type" in target:
        return sum(z["type"] == target["zone_type"] and z["district_id"] == target["district_id"]
                   and z["slot_selector"] == target["slot_index"] for z in planet["zones"])
    if "district_type" in target:
        return sum(d["level"] for d in planet["districts"] if d["type"] == target["district_type"])
    zones = [z for z in planet["zones"] if z["zone_id"] == target.get("zone_id")]
    building = target.get("target_building_id") or target["building_id"]
    return sum(b["type"] == building for z in zones for b in z["buildings"])


def queued_target(target):
    fields = {k: v for k, v in target.items() if k not in ("queue", "building_object_id")}
    if "target_building_id" in fields:
        fields["building_id"] = fields.pop("target_building_id")
    if "slot_index" in fields:
        fields["slot_selector"] = fields.pop("slot_index")
    return fields


def review_colonies(service, country, economy, router, today, *, unresolved=()):
    book = scope(service, country, "colony_orders")
    report = colony_work(economy)
    work, occupations, observed_control = [], [], set()
    planets = {p["colony_id"]:p for p in economy["planets"]}
    orders = {}
    for run, order in service.store.items(book).items():
        if run == "review_date" or order.get("status") == "built":
            continue
        target = order["target"]
        cid = target["colony_id"]
        if cid in planets:
            orders.setdefault(cid, []).append((run, order))
    missing = {(r["type"], r["id"]) for r in unresolved}
    for c in report["colonies"]:
        cid = c["colony_id"]
        planet = planets[cid]
        if missing and (("CColony", cid) in missing or ("CPlanet", c["planet_id"]) in missing
                or ("CConstructionQueue", planet.get("build_queue_id")) in missing
                or any(("CConstructionQueueItem", item) in missing
                       for item in planet.get("construction", {}).get("queued_item_ids", []))):
            continue
        receipts = []
        queue = list(c["orders"])
        claimed = {}
        for run, order in orders.get(cid, []):
            target = order["target"]
            count = built_count(planet, target)
            selector = queued_target(target)
            kind = tuple(sorted(selector.items()))
            baseline = max(order.get("before", order.get("base_level", 0)), claimed.get(kind, 0))
            item = next((item for item in queue if ("item_id" not in order or item["item_id"] == order["item_id"])
                         and all(item.get(k) == v for k,v in selector.items())), None)
            if item is not None:
                queue.remove(item)
                status = "queued"
                order["item_id"] = item["item_id"]
            elif count > baseline:
                status = "built"
                claimed[kind] = baseline + 1
            else:
                status = "check_outcome"
            if status != order.get("status") or baseline != order.get("before"):
                order.update(status=status, observed=today, before=baseline)
                service.store.put(book, run, order)
                service.store.event(service.session_id, country, "colony_readback", order)
            receipts.append(order)
        if c["owner_id"] == country and c["occupied"] is not None:
            observed_control.add(cid)
        if c["occupied"] and c["owner_id"] == country:
            facts = {k: c[k] for k in ("colony_id", "planet_id", "owner_id", "controller_id")}
            facts["next"] = "Occupied. Check relief with military. Resume construction after control returns."
            for role in ("economy", "military"):
                occupations.append((role, f"occupation/{cid}", "occupied_colony", json.dumps(facts)))
            continue
        if (c["queue"] == 0 or (c["free_housing_raw"] or 0) < 0 or (c["unemployed_raw"] or 0) > 0
                or any(r["status"] == "check_outcome" for r in receipts)):
            detail = {k: c[k] for k in ("colony_id","planet_id","queue","free_housing_raw","free_jobs_estimate",
                                           "unemployed_raw","crime","stability","free_amenities_raw","num_pops_raw","employed_raw","zones","districts","planet_size")}
            if [b for zone in c["zones"] for b in zone["buildings"]] == ["building_colony_shelter"]:
                detail["development"] = ("Only a shelter. Check a first building against open jobs, upkeep "
                                         "and the colony's role. Verify the target with a current quote.")
            if receipts:
                detail["receipts"] = receipts
            work.append(("economy", "build/"+str(cid), "colony_work", json.dumps(detail)))
    if work and report["colonizing"]:
        role, key, title, detail = work[0]
        work[0] = role, key, title, json.dumps({**json.loads(detail), "colonizing":report["colonizing"]})
    if missing and observed_control:
        # Retire obsolete tasks for observed colonies even when another queue was unread.
        current = {(r, k) for r, k, _, _ in work + occupations}
        for role, bucket in router.buckets.items():
            for old in tuple(bucket.bucket):
                if old.source not in {"game/construction", "game/occupation"}:
                    continue
                cid = int(old.event_id.split("/")[-1])
                if cid in observed_control and (role, old.event_id) not in current:
                    router.resolve(role, old.event_id)
    router.observe("game/occupation", occupations, today, complete=not missing)
    router.observe("game/construction", work, today, complete=not missing)
    bucket = router.buckets["economy"]
    if work:
        last = service.store.get(book,"review_date")
        day = GameDate.parse(today)
        if not last or day.ordinal >= GameDate.parse(last).add_months(1).ordinal:
            bucket.attractor = max(bucket.attractor, bucket.config.spike_threshold)
            service.store.put(book,"review_date",today)


def office_state(agent, country, role):
    service = agent.service
    settled = service.store.agent_orders(service.session_id, country, service.observations.timeline, role)
    if settled:
        yield "Recent orders checked against saves: " + str(settled)[:1200]
    programs = service.store.get(scope(service, country, "routines"), role, {})
    if programs:
        for name, script in programs.items():
            last = script.get("last", {})
            if problem := review(script):
                yield f"Inspect routine(name={name!r}) v{script['revision']}. " + problem
            yield f"Routine {name}, next {script['next']}: " + str(last.get("error") or last.get("result", "scheduled"))[:250]
    else:
        yield ("Automate a recurring duty this turn. run_python(code=..., schedule={'name':'...', 'days':90}) "
               "tests it now and repeats it on fresh observations. Choose cadence and handle idle cases in code.")
    if role == "military":
        yield "Keep standing patrols, escorts and guard assignments in fleet_plan so the player can inspect and edit them."
    if role in ("supreme_leader", "diplomacy"):
        with agent._work_lock:
            bucket = agent._router(country).buckets[role]
            reports = agent._router(country).buckets["supreme_leader"].bucket
            pending = {e.event_id for e in reports if e.source == "foreign_office"}
            inbox = [e.event_id for e in bucket.bucket if e.source == "galaxy_meeting"
                     and "report/" + e.event_id not in pending]
        if role == "supreme_leader" and pending:
            yield "Record your decision on each diplomatic report with work_stack(event_id=...,result=...): " + ", ".join(sorted(pending))
        if inbox:
            yield "Report these letters to the leader with work_stack(event_id=...,result=...). This is internal correspondence: " + ", ".join(inbox)


def order_key(action, target):
    return json.dumps([action, target], sort_keys=True, separators=(",", ":"))


ORDER_PROBLEMS = {"error", "not_offered", "rule_not_satisfied", "unconfirmed", "rejected_before_post", "held"}


def routine_receipt(output):
    """Interpreter completion and actual orders have separate outcomes."""
    result = {"ok": True, "result": str(output)[:2000]}
    orders = output.get("orders", [])
    if orders:
        result["orders"] = orders
        summarize_orders(result)
    return result


def summarize_orders(last):
    from collections import Counter
    orders = last["orders"]
    last["order_counts"] = dict(Counter(o["status"] for o in orders))
    review = list(dict.fromkeys(o["action"] for o in orders if o["status"] in ORDER_PROBLEMS))
    if review:
        last["review"] = review
    else:
        last.pop("review", None)


def record_run(script, last):
    script["last"] = last
    # Keep failed actions visible when an unrelated job succeeds or there is no work.
    pending = script.setdefault("problems", {})
    if "timed_out" in (last.get("error") or ""):
        if not last.get("job_id") or script.get("timeout_job") != last["job_id"]:
            script["timeouts"] = script.get("timeouts", 0) + 1
            script["timeout_job"] = last.get("job_id")
    else:
        script.pop("timeout_job", None)
        script["timeouts"] = 0
    if last.get("error"):
        pending["program"] = last["error"][:300]
    else:
        pending.pop("program", None)
    orders = last.get("orders", [])
    for order in orders:
        action = order["action"]
        if order["status"] in ("verified", "accepted") and (
                "target" not in order or pending.get(action, {}).get("target") == order["target"]):
            pending.pop(action, None)
    for order in orders:
        if order["status"] in ("verified", "accepted", "rejected_before_post") and order.get("target"):
            key = order_key(order["action"], order["target"])
            failures = script.setdefault("rejections", {})
            if order["status"] != "rejected_before_post":
                failures.pop(key, None)
            elif order.get("run_id"):
                reason = order.get("error")
                prior = failures.get(key, {})
                if prior.get("run_id") != order["run_id"]:
                    count = prior.get("count", 0) if prior.get("reason") == reason else 0
                    failures[key] = dict(count=count+1, reason=reason, run_id=order["run_id"])
        if order["status"] in ORDER_PROBLEMS or order["status"] == "pending":
            pending[order["action"]] = {k: order[k] for k in ("target", "status", "error", "run_id", "call_id")
                                        if k in order}


def reconcile_orders(service, country, script):
    last = script.get("last", {})
    changed = False
    for order in last.get("orders", ()):
        if order["status"] != "accepted" or not order.get("run_id"):
            continue
        key = f"agent-{service.session_id}-{country}-{order['run_id']}"
        row = service.store.execution(key)
        if not row or row["payload"].get("timeline") != service.observations.timeline:
            continue
        state = row["result"]["evidence"].get("save_state", row["state"])
        if state in {"confirmed_by_packet", "confirmed_by_save", "failed", "superseded"}:
            order["status"] = "verified" if state.startswith("confirmed_") else "unconfirmed"
            order["receipt"] = state
            changed = True
    if changed:
        summarize_orders(last)
        record_run(script, last)
    return changed


def review(script):
    problems = script.get("problems", {})
    if script.get("timeouts", 0) >= 2:
        return "Two consecutive timeouts. Check posted orders, split urgent work out, then test a shorter revision. " + str(problems.get("program", ""))
    if problems:
        summary = " ".join(f"{action} {str(detail)[:210]}" for action, detail in problems.items())
        return "Check receipts and current offers. After two identical pre-Post rejections this target waits for a revised routine. Test and replace by name. " + summary[:540]
    last = script.get("last", {})
    if last.get("error"):
        return "Repair the program and test the revision. " + last["error"][:300]
    if last.get("review"):
        return f"Check the failed orders and revise the program. {last['review']}"


def programmable(runner, routine):
    """A successful first run counts as the first interval of a standing order."""
    def run(args, call):
        if "schedule" not in args:
            return runner.handler(args, call)
        plan = args["schedule"]
        if args.get("background") or not plan["name"].strip() or plan["days"] < 1:
            raise ValueError("A scheduled program needs a foreground test, a name and positive days")
        output = runner.handler({"code":args["code"]}, call)
        saved = routine.handler({"name":plan["name"], "days":plan["days"], "code":args["code"]}, call, tested=output)
        return {**output, "scheduled":plan["name"], "next":saved["next"]}
    params = {**runner.parameters, "properties":{**runner.parameters["properties"], "schedule":{
        "type":"object", "properties":{"name":{"type":"string"}, "days":{"type":"integer","minimum":1}},
        "required":["name","days"], "additionalProperties":False}}}
    return Tool(runner.name, runner.description + " Add schedule {name, days} to repeat a successful foreground program. Inspect and revise with routine.", params, run)


def office_tools(agent, country, role):
    service = agent.service
    session = service.session_id
    def routine(args, call, *, tested=None):
        service.require_scope(session, country)
        ns = scope(service, country, "routines")
        with agent._work_lock:
            rows = service.store.get(ns, role, {})
            name = args.get("name")
            for script in rows.values():
                reconcile_orders(service, country, script)
            if not name:
                return rows
            old = rows.get(name, {})
            if args.get("remove"):
                rows.pop(name)
            elif "code" in args:
                days = int(args.get("days", 0))
                program = ast.parse(args["code"])
                if days < 1 or not program.body:
                    raise ValueError("Supply the Python source and a positive interval in game days")
                if (len(program.body) == 1 and isinstance(program.body[0], ast.Expr)
                        and isinstance(program.body[0].value, ast.Name)):
                    raise ValueError("A routine starts in a fresh interpreter. Put the full Python program in code. Use name alone to inspect a saved routine.")
                today = GameDate.parse(agent._caller(country, role).game_date)
                rows[name] = {"code": args["code"], "days": days, "revision": old.get("revision", 0)+1,
                              "next": str(today.add_days(days) if tested is not None else today)}
                if tested is not None:
                    record_run(rows[name], routine_receipt(tested))
            else:
                return old
            service.store.put(ns, role, rows)
            return rows.get(name, {"removed": name})
    tools = [Tool("routine", "List, inspect, save or remove a recurring run_python program for your office. "
                  "Read with name. Save or replace with name, days and full Python source in code. Each run starts with fresh variables. "
                  "run_python with schedule tests and deploys at once. remove=true stops future runs.",
                  {"type":"object", "properties":{"name":{"type":"string"}, "code":{"type":"string"},
                   "days":{"type":"integer","minimum":1}, "remove":{"type":"boolean"}}}, routine)]
    def reserve(args, call):
        service.require_scope(session,country)
        book = scope(service,country,"event_orders")
        ident = str(args["open_event_id"])
        with agent._work_lock:
            if not any(item.event_id.startswith(f"event/{ident}/") for item in agent._router(country).buckets[role].bucket):
                raise ValueError("Event is outside this office")
        with choice_lock(agent, book, ident):
            row = service.store.get(book,ident,{})
            if row.get("accepted") or row.get("pending"):
                return row
            if args["manual"] and not args.get("player_instruction"):
                raise ValueError("Quote the player's instruction")
            row = {"manual":True,"instruction":args["player_instruction"]} if args["manual"] else {}
            service.store.put(book,ident,row)
            return row
    if role != "supreme_leader":
        tools.append(Tool("reserve_event","Use only when the player explicitly asks to decide this event personally. "
                          "Set manual false when the player hands the choice back.",
                          {"type":"object","required":["open_event_id","manual"],"properties":{
                              "open_event_id":{"type":"integer"},"manual":{"type":"boolean"},
                              "player_instruction":{"type":"string"}}},reserve))
    if role == "military":
        def plans(args, call):
            service.require_scope(session,country)
            result = service.fronts.change(country,args,"military")
            if args["op"] == "preview" and not args.get("id"):
                result.pop("id")
                result.pop("revision")
                if not result.get("blocked"):
                    result["start_arguments"] = {**args, "op": "start"}
            return result
        tools.append(Tool("fleet_plan", "Guard plans yield to upgrade, repair and reinforcement. Keep them running. Preview with kind, fleet_ids and waypoints. "
                          "Use start for peacetime patrol, guard, escort, relief or a front. Advance requires war_id. "
                          "For guard, waypoints=[system_id]. Reserve IDs must be in fleet_ids. Use start_arguments from a new preview. Only saved plans have id and revision. List to read progress and receipts.",
                          {"type":"object", "required":["op"], "properties":{"op":{"enum":["list","preview","save","start","pause","cancel","archive"]},
                           "kind":{"enum":["patrol","guard","escort","relief","front","advance"]},
                           "id":{"type":"string"},"revision":{"type":"integer"},"fleet_ids":{"type":"array","items":{"type":"integer"}},
                           "escort_target":{"type":"integer"},"war_id":{"type":"integer"},
                           "goal":{"type":"string"},"rally":{"type":"integer"},"name":{"type":"string"},
                           "min_power":{"type":"number","minimum":0},"loop":{"type":"boolean"},
                           "reserve":{"type":"array","items":{"type":"integer"}},
                           "waypoints":{"type":"array","items":{"type":"integer"}}}},plans))
    if role in ("economy", "supreme_leader"):
        def economy(args, call):
            service.require_scope(session, country)
            world = service.tools.read_for_query(session, country, frozenset({"economy"}), briefing=True)
            if world is None:
                world = service.observations.world(country)
            return {"date": world.game_date, **colony_work(world.economy_state(owner=country))}
        def rules(args, call):
            service.require_scope(session, country)
            return rule_cards(service, country, args["keys"])
        tools.extend([Tool("colony_work", "Current housing, jobs, zones, construction, output and treasury. "
                           "In run_python read colony_work()['colonies'] for the list of planets.",
                           {"type":"object","properties":{}}, economy),
                      Tool("colony_rules", "Active definitions and source evidence for exact building, district, "
                           "job and designation keys. Use rules_field for a single value.",
                           {"type":"object","required":["keys"],"properties":{"keys":{"type":"array",
                            "items":{"type":"string"},"minItems":1,"maxItems":8}}}, rules)])
    return tools


def launch(agent, key, fn):
    if key in agent._tasks:
        return
    tasks = agent._tasks
    tasks.add(key)
    def run():
        try:
            if tasks is agent._tasks:
                fn()
        except Exception as error:
            agent.service.store.event(key[0], key[1], "office_task_failed", {"task": key[2:], "error": str(error)})
        finally:
            with agent._work_lock:
                tasks.discard(key)
                agent._office_threads.remove(threading.current_thread())
    thread = threading.Thread(target=run, name="office-"+str(key[-1]), daemon=True)
    with agent._work_lock:
        thread.start()
        agent._office_threads.add(thread)


def execute_task(agent, key, operation):
    session, country, role, _ = key
    service = agent.service
    service.require_scope(session, country)
    timeline = service.observations.timeline
    tools = {t.name:t.handler for t in agent._tools(country, role)}
    def invoke(name, args):
        call = ToolCall(agent.key(country,role), uuid.uuid4().hex, uuid.uuid4().hex, name,
            lambda: service.session_id != session or service.observations.timeline != timeline or not service.settings().get("autonomy_enabled"))
        try:
            with measure(call.call_id, name) as timing:
                return tools[name](args, call)
        finally:
            service.store.event(session, country, "office_timing", {**timing,"office":role})
    return operation(invoke)


def pending_event(service, country, event, order, book):
    """Reconcile an open event against its original reservation. Never Post a receipt check."""
    ident = event.event_id.split("/")[1]
    run = order["run_id"]
    port = service.native_ports.adapters["event_choices"].service(service.session_id, country)
    receipt = port.inspect_receipt(request_id=run)
    tier = receipt.outcome_tier
    if scope(service, country, "event_orders") != book:
        return None
    stored = service.store.get(book, ident, {})
    if stored.get("run_id") != run:
        return None
    if tier in ("effect_verified", "rejected_before_post"):
        service.store.settle_agent_event(service.session_id, country, run, tier)
    if tier == "rejected_before_post" and receipt.evidence.get("automatic_retry_permitted") is not False:
        service.store.put(book, ident, {})
        return {"run_id": run, "outcome": tier, "refresh": REFRESH}
    if tier == "effect_verified":
        service.store.put(book, ident, {**stored, "verified": True, "pending": False})
    return {"run_id": run, "outcome": tier, "event": ident, "status": "awaiting_event_consumption"}


def quoted_choice(event):
    if event.source != "game/events":
        return False
    return len(json.loads(event.detail).get("quotation", {}).get("choices", ())) > 1


def minister_items(service, country, events):
    """The scheduler owns an open popup until the game confirms a real choice."""
    book = scope(service, country, "event_orders")
    return [e for e in events if e.source != "game/events" or (
        quoted_choice(e) and not service.store.get(book, e.event_id.split("/")[1]))]


def resolve_popup(invoke, ident):
    from iag.core.tool_timing import phase
    with phase("event_candidates"):
        response = invoke(QUERY, {"action_type": EVENT, "filters": {"open_event_id": {"eq": ident}}, "limit": 16})
    choices = response["instances"]
    window = response.get("event_window", {})
    rows = [row for row in window.get("events", ()) if row["open_event_id"] == ident]
    if window.get("truncated") or any(row.get("options_truncated") for row in rows):
        return {"choices": [], "reason": "incomplete_event_window"}
    if len(choices) == 1:
        # A second clickable option reserved for the player is still a choice.
        if any(o["available"] and not o["eligible"] for row in rows for o in row["options"]):
            return {"choices": [], "reason": "player_choice_required"}
        return invoke("do_action", {"action": EVENT, "arguments": {"instance_id": choices[0]["instance_id"]}})
    return {"choices": [{"arguments": {"instance_id": x["instance_id"]}, "option": x["parameters"],
                         "evidence": x["parameter_sources"]} for x in choices],
            "reason": response.get("reason"), "window": {**window, "events": rows}}


def schedule(agent, country, router, now):
    from .agents import ROLE_OF
    service = agent.service
    session = service.session_id
    ns = scope(service, country, "routines")
    def run_program(key, script):
        if scope(service, country, "routines") != ns:
            return
        try:
            holds = {k:v for k,v in script.get("rejections", {}).items() if v["count"] >= 2}
            tick = ROUTINE_TICK.set((session, country, service.observations.timeline, str(now)))
            token = ROUTINE_HOLDS.set(holds)
            try:
                output = execute_task(agent, key, lambda invoke: invoke("run_python", {"code": script["code"]}))
            finally:
                ROUTINE_HOLDS.reset(token)
                ROUTINE_TICK.reset(tick)
            last = routine_receipt(output)
        except PartialExecution as error:
            last = {"ok": False, "error": error.reason, "orders": error.orders}
            summarize_orders(last)
        except ProgramTimeout as error:
            job = error.job
            if not job.done.is_set() and any(order["status"] == "pending" for order in job.receipts()):
                service.store.event(session, country, "routine_waiting_receipt",
                                    {"role":key[2], "name":key[3], "job_id":job.id, "orders":job.receipts()})
                # Keep this routine's reservation until the dispatched call returns.
                job.done.wait()
            last = {"ok": False, "error": f"{job.state} after {job.steps} calls at {getattr(job, 'last_tool', None)}",
                    "job_id":job.id, "orders":job.receipts()}
        except Exception as error:
            last = {"ok": False, "error": str(error)}
        with agent._work_lock:
            if scope(service, country, "routines") != ns:
                return
            role, name = key[2:]
            rows = service.store.get(ns, role, {})
            if rows.get(name, {}).get("revision") == script["revision"]:
                last.update(revision=script["revision"], game_date=str(now))
                record_run(rows[name], last)
                service.store.put(ns, role, rows)
            service.store.event(session, country, "routine_result",
                                {"role":role,"name":name,"revision":script["revision"],"game_date":str(now),**last})

    def resolve(key, event, order, book):
        ident = int(event.event_id.split("/")[1])
        if scope(service, country, "event_orders") != book:
            return
        if order:
            result = pending_event(service, country, event, order, book)
            if not result:
                return
        else:
            result = execute_task(agent, key, lambda invoke: resolve_popup(invoke, ident))
        service.store.event(session, country, "event_receipt_check" if order else "event_attempt",
                            {"id":ident,"result":result})
        if result.get("accepted"):
            return
        with agent._work_lock:
            if scope(service, country, "event_orders") != book:
                return
            bucket = router.buckets[key[2]]
            for i, old in enumerate(bucket.bucket):
                if old.event_id != event.event_id:
                    continue
                if old.source == "review/game/events" and result.get("outcome") == "effect_verified":
                    router.resolve(key[2], old.event_id)
                    service.store.event(session, country, "event_consumed",
                                        {"id": ident, "role": key[2], "run_id": result["run_id"]})
                    service.store.put(book, str(ident), {})
                    agent._keep(country)
                    break
                if old.source == "game/events":
                    detail = json.loads(old.detail)
                    if detail != json.loads(event.detail):
                        break
                    detail["quotation"] = result
                    decision = len(result.get("choices", ())) > 1
                    bucket.bucket[i] = old.model_copy(update={
                        "detail": json.dumps(detail, ensure_ascii=False),
                        "emergency_level_float": bucket.config.spike_threshold if decision else 0})
                    if decision:
                        bucket.delivered.discard(event.event_id)
                        bucket.attractor = max(bucket.attractor, bucket.config.spike_threshold)
                        if detail.get("expire_date"):
                            router.wake(key[2])
                    agent._keep(country)
                    break

    from .minister_work import event_priority
    offices = []
    windows = []
    worker = (session, country, None, "popups")
    for role, bucket in router.buckets.items():
        config = service._harness_config(country).role(ROLE_OF[role])
        if config and config.endpoint.enabled:
            offices.append((role, bucket))
        # The empire's action and category grants govern automatic confirmation.
        # Only a minister turn or a standing program needs a model assignment.
        for event in sorted(bucket.bucket, key=event_priority):
            if event.source not in ("game/events", "review/game/events"):
                continue
            ident = event.event_id.split("/")[1]
            book = scope(service,country,"event_orders")
            order = service.store.get(book, ident)
            if not order and (event.source != "game/events" or EVENT not in service.execution_config(country)["allowed_actions"]):
                continue
            if order and (order.get("manual") or order.get("verified") and event.source == "game/events"):
                bucket.delivered.add(event.event_id)
                continue
            # The outstanding choice belongs to the minister. A changed window
            # drops the quotation in observe_work and will be priced again.
            if not order and quoted_choice(event):
                continue
            retries = scope(service,country,"event_attempts")
            last = service.store.get(retries,event.event_id,{})
            attempts = last.get("count",0)
            if last and now.ordinal < last["next"] and time.time() < last["retry_at"]:
                continue
            key = (session,country,role,event.event_id)
            if worker not in agent._tasks:
                windows.append((key, event, order, book, attempts))

    def process_windows():
        # One actor has one event inbox. Quote the next window only after
        # the previous choice, which can change the remaining options.
        for key, event, order, book, attempts in sorted(windows, key=lambda item: event_priority(item[1])):
            with agent._work_lock:
                if scope(service, country, "event_orders") != book:
                    return
                if event not in router.buckets[key[2]].bucket:
                    continue
                service.store.put(retries, event.event_id, {"count": attempts + 1,
                    "next": now.ordinal + min(30, 2**min(5, attempts)), "retry_at": time.time()+min(600,60*(attempts+1))})
            try:
                resolve(key, event, order, book)
            except Exception as error:
                service.store.event(session, country, "office_task_failed", {"task": key[2:], "error": str(error)})

    if windows:
        launch(agent, worker, process_windows)
    # Start the popup workers before any standing programs compete for game reads.
    repairs = []
    for role, bucket in offices:
        urgent = any(event_priority(e)[0] == 0 and (
            (e.source == "game/events" and worker in agent._tasks) or e.event_id not in bucket.delivered)
            for e in bucket.bucket)
        programs = service.store.get(ns, role, {})
        for name, script in programs.items():
            key = (session,country,role,name)
            if reconcile_orders(service, country, script):
                service.store.put(ns, role, programs)
            if problem := review(script):
                repairs.append((role, f"routine/{service.observations.timeline}/{name}/{script['revision']}",
                                "review_routine", f"{name} v{script['revision']} — {problem}"))
            if script.get("timeouts", 0) < 2 and not urgent and key not in agent._tasks and now.ordinal >= GameDate.parse(script["next"]).ordinal:
                script["next"] = str(now.add_days(script["days"]))
                service.store.put(ns,role,programs)
                launch(agent,key,lambda k=key,s=script:run_program(k,s))
    router.observe("routines", repairs, str(now))
