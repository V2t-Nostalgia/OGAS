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
    systems = {s["system_id"]: s for s in view["systems"] if s["discovered_by_owner"] or s["owned_by_owner"]}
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
    if kind == "escort":
        target = plan.get("escort_target")
        if target not in fleets or target in ids:
            raise ValueError("选择要护航的另一支舰队")
        points = [position(fleets[target])]
    if not points or any(p not in systems for p in points):
        raise ValueError("在星图上点选已知星系")
    graph = {k:[v for v in s["hyperlane_neighbors"] if v in systems] for k,s in systems.items()}
    lanes = graph
    if kind == "front":
        lanes = {k:[v for v in near if systems[v]["owned_by_owner"]] for k,near in graph.items()}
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
    return {"route":route, "front_edges":edges, "anchors":anchors, "blocked":block,
            "legs":len(route)-1, "uncovered":anchors[len(set(ids) - set(plan.get("locks", ())) - set(plan.get("reserve", ()))):] if kind == "front" else [],
            "bases":bases}


def orders(plan, facts):
    _, fleets, _, _ = facts
    kind, route, ids = plan["kind"], plan["route"], plan["fleet_ids"]
    main = [i for i in ids if i not in plan.get("reserve",[]) and i not in plan.get("locks",[])]
    rally = plan.get("rally")
    if rally is None:
        rally = route[0]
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
        pending = track.get("dest")
        active = fleet["movement"].get("target_system_id")
        if fleet["has_current_order"] or active is not None:
            if track.get("state") == "repair":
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
            track.update(state="holding")
            continue
        yield fid, action, dest


class Fronts:
    def __init__(self, service):
        self.service = service
        self.lock = RLock()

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
        with self.lock:
            ns = self.namespace(country)
            plans = self.status(country)
            if op == "list":
                return plans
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
                changed = old and any(old.get(k) != p.get(k) for k in ("kind","route","fleet_ids","rally","war_id","reserve"))
                if changed:
                    p.pop("formed", None)
                    p.pop("cycle_days", None)
                    p["progress"] = {k:v for k,v in p["progress"].items() if int(k) in p["fleet_ids"]}
                    for track in p["progress"].values():
                        track.update(step=0, circuits=0)
                        track.pop("departed", None)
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
                assigned = p["fleet_ids"] if p["state"] == "active" else p.get("locks", [])
                for other in plans.values():
                    if other["id"] == pid or other["state"] == "cancelled":
                        continue
                    reserved = other["fleet_ids"] if other["state"] == "active" else other.get("locks", [])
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
                for track in p["progress"].values():
                    if track.get("state") == "failed":
                        track.update(state="ready", dest=None)
                    elif actor == "player" and op == "start" and track.get("state") == "manual":
                        track.update(state="ready", dest=None)
            elif not old:
                raise ValueError("选择已有计划")
            elif op == "handover" and actor == "player" and args["controller"] in ("player","military"):
                p["controller"] = args["controller"]
                for track in p["progress"].values():
                    if track.get("state") == "manual":
                        track.update(state="ready", dest=None)
            elif op in ("pause","cancel"):
                p["state"] = "paused" if op == "pause" else "cancelled"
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
        with self.lock:
            plans = self.status(country)
            if not any(p["state"]=="active" for p in plans.values()):
                return
            ns = self.namespace(country)
            world = s.observations.world(country)
            facts = theatre(world,country)
            speeds = s.store.get(ns, "fleet_days", {})
            for p in plans.values():
                if p["state"] != "active":
                    continue
                try:
                    p.update(project(p,facts))
                    if p["blocked"]:
                        p["state"] = "paused"
                        continue
                    for key, track in p["progress"].items():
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
                        result = s.agents._act(country,"military",action,args,call)
                        receipt = {k:result.get(k) for k in ("run_id","accepted","verified","error")}
                        track.update({"state":("repair" if dest is None else "moving") if result.get("accepted") else "failed",
                                      "from":position(facts[1][fid]),"dest":dest,"receipt":receipt})
                        if dest is not None and result.get("accepted"):
                            track["sent_on"] = world.game_date
                            if str(fid) in speeds and dest in facts[0][track["from"]]["hyperlane_neighbors"]:
                                track["arrival"] = str(GameDate.parse(world.game_date).add_days(speeds[str(fid)]))
                        p["history"].append({"date":world.game_date,"fleet_id":fid,"action":action,
                                             "target":dest,"request":token,**receipt})
                        s.store.put(ns,"plans",plans)
                except (KeyError, ValueError, RuntimeError, OSError, PermissionError) as error:
                    p.update(state="paused",blocked=str(error))
            s.store.put(ns,"plans",plans)
