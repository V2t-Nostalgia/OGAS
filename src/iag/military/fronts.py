"""Campaign plans. Commands advance only from an observed fleet position."""
from collections import deque
from copy import deepcopy
from math import ceil

from iag.harness.calendar import GameDate
from threading import RLock
from uuid import uuid4

from iag.agent.tools import ToolCall

KINDS = ("patrol", "guard", "escort", "relief", "front", "advance")
FIELDS = ("name", "kind", "fleet_ids", "waypoints", "escort_target", "reserve", "locks",
          "war_id", "goal", "rally", "min_power", "loop", "controller", "locked_edges")


def path(graph, start, end):
    queue = deque([[start]])
    seen = {start}
    while queue:
        route = queue.popleft()
        if route[-1] == end:
            return route
        for node in graph.get(route[-1], ()):
            if node not in seen:
                queue.append([*route, node])
                seen.add(node)
    return []


def war_details(world, country, wars):
    from iag.stellaris.state.strategic_view import war_report
    if not wars:
        return []
    records = world.index.optional_numeric_map("war")
    return [war_report(records[wid], wid, country) for wid in wars if records.get(wid)]


def theatre(world, country):
    view = world.fleet_profile(owner=country)
    systems = {}
    for s in view["systems"]:
        if s["discovered_by_owner"] or s["owned_by_owner"]:
            systems[s["system_id"]] = s
        elif s.get("map_known"):
            systems[s["system_id"]] = {"system_id":s["system_id"], "owned_by_owner":False,
                                       "hyperlane_neighbors":s["hyperlane_neighbors"]}
    bases = {b["starbase_index"] for b in view.get("owned_starbases", ())
             if b.get("level") and b["level"] != "starbase_outpost"}
    for sid, system in systems.items():
        if bases.intersection(system.get("owned_starbase_indices", ())):
            systems[sid] = dict(system, upgraded_base=True)
    fleets = {f["fleet_id"]: f for f in view["fleets"] if f["player_controllable"] and not f["stationary_installation"]}
    wars = view["active_war_ids"]
    if len(wars) == 1:
        opponents = {wars[0]: view["active_war_opponent_country_ids"]}
    else:
        opponents = {war["war_id"]: war["defenders" if war["side"] == "attacker" else "attackers"]["countries"]
                     for war in war_details(world, country, wars)}
    return systems, fleets, wars, opponents


def position(f):
    return f["movement"]["current_system_id"]


def assigned_fleets(plan):
    if plan["state"] == "cancelled":
        return ()
    if plan["state"] == "active" or (plan["controller"] == "player" and plan.get("fault")):
        return plan["fleet_ids"]
    return plan.get("locks", ())


def lanes_for(systems, allowed=None):
    return {k: [v for v in s["hyperlane_neighbors"] if v in systems and
                (allowed is None or allowed(systems[v]))] for k, s in systems.items()}


def project(plan, facts):
    systems, fleets, wars, opponents = facts
    enemies = opponents.get(plan.get("war_id"), ())
    kind = plan["kind"]
    ids = plan["fleet_ids"]
    if kind not in KINDS or not ids or len(set(ids)) != len(ids):
        raise ValueError("选择任务和舰队")
    if any(i not in fleets or fleets[i]["ship_class"] != "shipclass_military" for i in ids):
        raise ValueError("重新选择本国可调动的作战舰队")
    for field in ("reserve", "locks"):
        if not set(plan.get(field, ())).issubset(ids):
            raise ValueError("请保留已锁定或预备的舰队，或先解除分配")
    if kind == "relief" and len(set(ids) - set(plan.get("locks", ()))) < 2:
        raise ValueError("再选一支替班舰队")
    points = plan["waypoints"]
    if not points and kind == "guard" and plan.get("rally") is not None:
        points = [plan["rally"]]
    if kind == "escort":
        target = plan.get("escort_target")
        if target not in fleets or target in ids:
            raise ValueError("选择要护航的另一支舰队")
        if position(fleets[target]) is None:
            return {"route":[], "front_edges":[], "anchors":[], "blocked":"",
                    "legs":0, "uncovered":[], "bases":[]}
        points = [position(fleets[target])]
    if not points or any(p not in systems for p in points):
        raise ValueError("在星图上点选已知星系")
    graph = lanes_for(systems)
    lanes = lanes_for(systems, lambda s: s["owned_by_owner"]) if kind == "front" else graph
    if kind in ("guard", "relief", "escort"):
        points = points[-1:]
    if kind == "advance" and enemies:
        lanes = lanes_for(systems, lambda s: s["owned_by_owner"] or s.get("owner_country_id") in enemies)
        # Keep a draft visible even when no route is legal in the selected war.
        if any(not systems[x]["owned_by_owner"] and systems[x].get("owner_country_id") not in enemies for x in points):
            lanes = graph
    if kind == "patrol":
        points = [plan["origin"], *points]
        if plan.get("loop") or points[0] == points[-1]:
            if points[-1] != points[0]:
                points.append(points[0])
        else:
            points += points[-2::-1]
    route = [points[0]]
    for end in points[1:]:
        leg = path(lanes, route[-1], end)
        if not leg:
            raise ValueError("航道中断，改选途经点")
        route.extend(leg[1:])
    if kind == "patrol" and len(route) < 3:
        raise ValueError("选择不同于起点的巡逻终点")
    if kind == "front" and any(not systems[x]["owned_by_owner"] for x in route):
        raise ValueError("沿本国疆界选取防守点")
    edges = [[x,y] for x in dict.fromkeys(route) if systems[x]["owned_by_owner"] for y in graph[x]
             if not systems[y]["owned_by_owner"]]
    locked = plan.get("locked_edges", [])
    if any(e not in edges for e in locked):
        raise ValueError("锁定的入口已变化，重新选择入口")
    anchors = list(dict.fromkeys([x for x,y in locked+edges])) or route
    if kind == "advance" and (plan.get("war_id") not in wars or not enemies or any(
            not systems[x]["owned_by_owner"] and systems[x].get("owner_country_id") not in enemies
            for x in route)):
        block = "选择与目标相符的当前战争"
    else:
        block = ""
    if plan.get("rally") is not None and plan["rally"] not in systems:
        raise ValueError("重新选择集结点")
    bases = [sid for sid,s in systems.items() if s.get("upgraded_base")]
    if kind in ("guard", "relief", "escort"):
        origin = position(fleets[ids[0]])
        if origin in systems:
            route = path(graph, origin, points[-1])
            if not route:
                raise ValueError(f"舰队 #{ids[0]} 无已知航道通往 #{points[-1]}，请改选目标")
    return {"route":route, "front_edges":edges, "anchors":anchors, "blocked":block,
            "legs":len(route)-1, "uncovered":anchors[len(set(ids) - set(plan.get("locks", ())) - set(plan.get("reserve", ()))):] if kind == "front" else [],
            "bases":bases}


def orders(plan, facts):
    systems, fleets, _, opponents = facts
    kind, route, ids = plan["kind"], plan["route"], plan["fleet_ids"]
    if kind == "escort" and not route:
        for fid in ids:
            track = plan["progress"].setdefault(str(fid), {"step":0})
            if track.get("state") not in ("manual", "moving", "failed"):
                track.update(state="rendezvous", route=[])
        return
    main = [i for i in ids if i not in plan.get("reserve",[]) and i not in plan.get("locks",[])]
    rally = plan.get("rally")
    if rally is None:
        rally = route[-1] if kind in ("guard", "relief", "escort") else route[0]
    enemies = opponents.get(plan.get("war_id"), ())
    allowed = None
    if kind == "advance":
        def allowed(s):
            return s["owned_by_owner"] or s.get("owner_country_id") in enemies
    graph = lanes_for(systems, allowed)
    gathered = all(position(fleets[i]) == rally for i in main)
    if kind == "advance":
        strength = sum(fleets[i]["military_power"] or 0 for i in main)
        if strength < plan.get("min_power", 0):
            plan["formed"] = False
        elif gathered:
            plan["formed"] = True
    for fid in ids:
        if fid in plan.get("locks",[]):
            continue
        fleet = fleets[fid]
        track = plan["progress"].setdefault(str(fid), {"step":0})
        pos = position(fleet)
        if track.get("state") in ("manual", "failed") or pos is None or fleet["in_combat_with"]:
            continue
        if pos not in systems:
            raise ValueError(f"舰队 #{fid} 的位置不在已知航道中")
        pending = track.get("dest")
        active = fleet["movement"].get("target_system_id")
        if kind == "guard" and fleet.get("current_order_kind") in (
                "repair_fleet_order", "upgrade_design_at_orbitable_fleet_order"):
            track.update(state="waiting", dest=None)
            track.pop("sent_on", None)
            continue
        if fleet["has_current_order"] or active is not None:
            if track.get("state") == "repair":
                continue
            if track.get("state") in (None, "ready", "waiting"):
                track.update(state="waiting")
                continue
            if pending is None or (active is not None and active != pending and
                                   pending not in fleet["movement"].get("route_system_ids",())):
                track.update(state="manual")
            continue
        if pending is not None:
            if pos != pending:
                if track.get("from") != pos and pos not in track.get("via",()):
                    track["state"] = "manual"
                continue
            track.update(dest=None, state="arrived")
        action = "move_fleet"
        if fid not in main and kind != "relief":
            dest = rally
        elif kind == "patrol":
            if pos == route[track["step"] % len(route)]:
                track["step"] += 1
            if track["step"] >= len(route):
                track.update(step=1, circuits=track.get("circuits",0)+1)
            dest = route[track["step"]]
        elif kind == "front":
            dest = plan["anchors"][main.index(fid) % len(plan["anchors"])]
        elif kind == "advance":
            if not plan.get("formed"):
                track["step"] = 0
            step = track["step"]
            if plan.get("formed") and pos == route[step] and step+1 < len(route):
                step += 1
            track["step"] = step
            dest = route[step] if plan.get("formed") else rally
        elif kind == "relief" and fleet["needs_repair"]:
            if not any(i != fid and position(fleets[i]) == route[-1] and not fleets[i]["needs_repair"]
                       and not fleets[i]["has_current_order"] and i not in plan.get("locks", []) for i in ids):
                track["state"] = "relief"
                continue
            if track.get("state") == "repair":
                continue
            action, dest = "repair_fleet", None
        else:
            dest = route[-1]
        if dest == pos:
            waiting = kind == "advance" and fid in main and not plan.get("formed")
            track.update(state="gathering" if waiting else "holding", route=[pos])
            continue
        if dest is not None:
            leg = path(graph, pos, dest)
            if not leg:
                raise ValueError(f"舰队 #{fid} 无已知航道从 #{pos} 前往 #{dest}，请改选目标")
            track["route"] = leg
            dest = leg[1]
        yield fid, action, dest


def record_arrival(plan, track, fleet, date):
    """An observed outcome belongs to the leg, independently of its submission receipt."""
    target = track.get("dest")
    here = position(fleet)
    if track.get("state") == "repair":
        if fleet["needs_repair"] or here is None:
            return
        outcome = "repaired"
    elif track.get("state") == "moving" and target is not None and here == target:
        outcome = "arrived"
    else:
        return
    receipt = track.get("receipt", {})
    if not receipt.get("run_id") or "observed" in receipt:
        return
    observed = {"outcome":outcome, "system_id":here, "date":date}
    receipt["observed"] = observed
    for entry in reversed(plan["history"]):
        if entry.get("run_id") == receipt["run_id"]:
            entry["observed"] = observed
            break


class Fronts:
    def __init__(self, service):
        self.service = service
        self._locks = {}

    def namespace(self, country):
        s = self.service
        return f"fronts/{s.session_id}/{s.observations.timeline}/{country}"

    def status(self, country):
        return self.service.store.get(self.namespace(country), "plans", {})

    def navigation(self, country, commands):
        from iag.applications.native_discovery import query_fleet_navigation
        s = self.service
        today = GameDate.parse(s.observations.game_date)
        port = s.native_ports.adapters["fleet_operations"].service(s.session_id, country)
        estimates = {}
        speeds = s.store.get(self.namespace(country), "fleet_days", {})
        systems, fleets, _, _ = theatre(s.observations.world(country),country)
        graph = {i:[x for x in row["hyperlane_neighbors"] if x in systems] for i,row in systems.items()}
        for fleet, _, target in commands:
            if target is None:
                continue
            result = query_fleet_navigation(port, fleet_id=fleet, destination_system_id=target)
            days = result.get("estimated_travel_days")
            if days is not None and result["route_access"] is True:
                estimates[str(fleet)] = {"days": days, "arrival": str(today.add_days(ceil(days))),
                                         "route": result["route"], "observed": str(today)}
            elif result["status"] == "capability_gap":
                sample = speeds.get(str(fleet))
                route = path(graph, position(fleets[fleet]), target)
                if sample and route:
                    days = sample * (len(route) - 1)
                    estimates[str(fleet)] = {"days": days, "arrival": str(today.add_days(ceil(days))),
                                             "route": route, "observed": str(today), "source": "measured"}
                else:
                    estimates[str(fleet)] = {"reason": "首段到达后按实测航速估算"}
            else:
                estimates[str(fleet)] = {"reason": "无通行路线"}
        return estimates

    def change(self, country, args, actor):
        s = self.service
        session = s.session_id
        s.require_scope(session,country)
        op = args["op"]
        if op == "list":
            return self.status(country)
        with self._locks.setdefault(int(country), RLock()):
            ns = self.namespace(country)
            plans = self.status(country)
            pid = args.get("id") or uuid4().hex
            old = plans.get(pid)
            if not old and args.get("id"):
                raise ValueError("计划已归档")
            if old and old["revision"] != args.get("revision"):
                return {"conflict":old}
            if old and actor != "player" and old["controller"] != actor:
                raise PermissionError("玩家控制中的计划")
            p = deepcopy(old or {"id":pid,"revision":0,"kind":"patrol","controller":actor,
                "state":"draft","progress":{},"waypoints":[],"fleet_ids":[],"history":[]})
            if op in ("save","preview","start","assign"):
                p.update({k:args[k] for k in FIELDS if k in args})
                if actor != "player" and (p["controller"] != actor or old and
                        (old.get("locks") != p.get("locks") or old.get("locked_edges") != p.get("locked_edges"))):
                    raise PermissionError("保留玩家锁定的舰队和入口")
                facts = theatre(s.observations.world(country),country)
                if p["controller"] not in ("player","military"):
                    raise ValueError("选择玩家或军事部")
                if p["fleet_ids"] and (not old or p["fleet_ids"][0] != old["fleet_ids"][0] or p["kind"] != old["kind"]):
                    flagship = facts[1].get(p["fleet_ids"][0])
                    if not flagship or position(flagship) is None:
                        raise ValueError("重新选择在场的本国舰队")
                    p["origin"] = position(flagship)
                p.update(project(p,facts))
                if p.get("fault") and op not in ("start", "preview"):
                    p["blocked"] = old["blocked"]
                changed = old and any(old.get(k) != p.get(k) for k in
                                      ("kind","waypoints","fleet_ids","rally","war_id","reserve","escort_target","loop"))
                if changed:
                    p.pop("formed", None)
                    p.pop("cycle_days", None)
                    p["progress"] = {k:v for k,v in p["progress"].items() if int(k) in p["fleet_ids"]}
                    for track in p["progress"].values():
                        track.update(step=0, circuits=0)
                        track.pop("departed", None)
                if op in ("preview", "start"):
                    for track in p["progress"].values():
                        if track.get("state") == "failed" or actor == "player" and track.get("state") == "manual":
                            track.update(state="ready", dest=None)
                            track.pop("receipt", None)
                if op == "preview":
                    p["next"] = [] if p["blocked"] else list(orders(p,facts))
                    p["navigation"] = self.navigation(country, p["next"]) if p["next"] else {}
                    if p["kind"] in ("relief","front","advance"):
                        graph = {i:[x for x in r["hyperlane_neighbors"] if x in facts[0]] for i,r in facts[0].items()}
                        p["nearby_bases"] = {}
                        for anchor in p["anchors"] if p["kind"] == "front" else [p["route"][-1]]:
                            routes = (path(graph, anchor, dest) for dest in p["bases"])
                            nearest = min(filter(bool, routes), key=len, default=None)
                            if nearest:
                                p["nearby_bases"][anchor] = nearest
                    return p
                if op == "start" or p["state"] == "active":
                    if p["blocked"]:
                        raise ValueError(p["blocked"])
                    p["state"] = "active"
                    p.pop("fault", None)
                assigned = assigned_fleets(p)
                for other in plans.values():
                    if other["id"] == pid or other["state"] == "cancelled":
                        continue
                    reserved = assigned_fleets(other)
                    shared = sorted(set(assigned).intersection(reserved))
                    if not shared:
                        continue
                    transfer = dict(id=other["id"], revision=other["revision"], fleet_ids=shared)
                    if (actor != "player" or p["state"] != "active" or set(shared).intersection(other.get("locks", []))):
                        return {"conflict": other}
                    if transfer not in args.get("transfers", ()):
                        return {"conflict": other, "transfer": transfer}
                    for field in ("fleet_ids","reserve"):
                        other[field] = [fid for fid in other.get(field, []) if fid not in shared]
                    for fid in shared:
                        prior = other["progress"].pop(str(fid), None)
                        if prior and prior.get("dest") is not None:
                            p["progress"][str(fid)] = dict(prior, step=0, circuits=0)
                    if not other["fleet_ids"]:
                        other["state"] = "cancelled"
                    elif other["kind"] == "relief" and len(set(other["fleet_ids"])-set(other.get("locks", []))) < 2:
                        other.update(state="paused",blocked="再选一支替班舰队")
                    other["revision"] += 1
                    other["history"].append(dict(op="transfer", actor=actor, date=s.observations.game_date,
                                                 revision=other["revision"], target=pid, fleet_ids=shared))
                    p["history"].append(dict(op="receive", actor=actor, date=s.observations.game_date,
                                             source=other["id"], fleet_ids=shared))
            elif not old:
                raise ValueError("选择已有计划")
            elif op == "handover" and actor == "player" and args["controller"] in ("player","military"):
                p["controller"] = args["controller"]
                for track in p["progress"].values():
                    if track.get("state") == "manual":
                        track.update(state="ready", dest=None)
            elif op in ("pause","cancel"):
                p["state"] = "paused" if op == "pause" else "cancelled"
                p.pop("fault", None)
                p["blocked"] = ""
            elif op == "archive" and p["state"] in ("draft","cancelled"):
                plans.pop(pid)
            else:
                raise ValueError("先撤销运行中的计划")
            p["revision"] += 1
            p["history"].append({"op":op,"actor":actor,"date":s.observations.game_date,"revision":p["revision"],
                                 "changes":{k:v for k,v in args.items() if k in FIELDS}})
            if op != "archive":
                plans[pid] = p
            s.store.put(ns,"plans",plans)
            s.store.event(session,country,"military_plan",{"id":pid,**p["history"][-1]})
            return p

    def tick(self, country):
        s = self.service
        with self._locks.setdefault(int(country), RLock()):
            plans = self.status(country)
            if not any(p["state"]=="active" for p in plans.values()):
                return
            ns = self.namespace(country)
            world = s.observations.world(country)
            facts = theatre(world,country)
            speeds = s.store.get(ns, "fleet_days", {})
            before = deepcopy(plans)
            for p in plans.values():
                if p["state"] != "active":
                    continue
                attempt = {}
                try:
                    p.update(project(p,facts))
                    if p["blocked"]:
                        raise ValueError(p["blocked"])
                    for key, track in p["progress"].items():
                        record_arrival(p, track, facts[1][int(key)], world.game_date)
                        if (track.get("sent_on") and track.get("dest") is not None and track["state"] == "moving"
                                and position(facts[1][int(key)]) == track["dest"]):
                            days = GameDate.parse(world.game_date).ordinal - GameDate.parse(track.pop("sent_on")).ordinal
                            if days > 0 and track["dest"] in facts[0][track["from"]]["hyperlane_neighbors"]:
                                speeds[key] = days
                                s.store.put(ns, "fleet_days", speeds)
                            track.pop("arrival", None)
                    for fid, action, dest in orders(p,facts):
                        track = p["progress"][str(fid)]
                        if p["kind"] == "patrol" and track["step"] == 1:
                            if "departed" in track:
                                p["cycle_days"] = GameDate.parse(world.game_date).ordinal - GameDate.parse(track["departed"]).ordinal
                            track["departed"] = world.game_date
                        token = f'{p["id"]}-{p["revision"]}-{fid}-{len(p["history"])}'
                        args = {"fleet_id":fid}
                        if dest is not None:
                            args["destination_system_id"] = dest
                        call = ToolCall(s.session_id,p["id"],token,action,lambda:self.namespace(country)!=ns)
                        if s.session_id != call.session_id or self.namespace(country) != ns:
                            return
                        attempt = dict(fleet_id=fid, action=action, target=dest, request=token)
                        result = s.agents._act(country,"military",action,args,call)
                        if call.interrupted():
                            return
                        receipt = {k:result.get(k) for k in ("run_id","accepted","verified","error")}
                        if not receipt["accepted"]:
                            attempt.update(receipt)
                            raise ValueError(receipt["error"] or "命令未受理")
                        track.update({"state":"repair" if dest is None else "moving",
                                      "from":position(facts[1][fid]),"dest":dest,"receipt":receipt})
                        if dest is not None:
                            track["sent_on"] = world.game_date
                            if str(fid) in speeds and dest in facts[0][track["from"]]["hyperlane_neighbors"]:
                                track["arrival"] = str(GameDate.parse(world.game_date).add_days(speeds[str(fid)]))
                        p["history"].append({"date":world.game_date, **attempt, **receipt})
                        attempt = {}
                        s.store.put(ns,"plans",plans)
                        before[p["id"]] = deepcopy(p)
                except (KeyError, ValueError, RuntimeError, OSError) as error:
                    if self.namespace(country) != ns:
                        return
                    reason = str(error)
                    detail = {
                        "fleet_destination_no_longer_adjacent": "下一跳没有直连航道，请重新规划",
                        "fleet_origin_changed_since_review": "舰队位置已变化，请按当前位置重新开始",
                        "fleet_no_longer_idle": "舰队正在执行其他命令，空闲后可重新开始",
                        "fleet_move_validation_incomplete": "未能确认航段可通行，请检查舰队和航道",
                    }.get(reason.removeprefix("Exact action not offered: "), reason)
                    if attempt:
                        fid = attempt["fleet_id"]
                        detail = f"舰队 #{fid} · {detail}"
                        p["progress"][str(fid)].update(state="failed", dest=None, receipt=attempt)
                    failure = {**attempt, "op":"blocked", "date":world.game_date,
                               "revision":p["revision"], "error":reason}
                    for fid, track in p["progress"].items():
                        if int(fid) not in facts[1] or track.get("state") == "holding":
                            track.update(state="failed", dest=None, route=[])
                    p.update(state="paused", blocked=detail, fault=True, next=[])
                    p["history"].append(failure)
                    s.store.event(s.session_id,country,"military_plan",{"id":p["id"], **failure})
            if plans != before and self.namespace(country) == ns:
                s.store.put(ns,"plans",plans)
