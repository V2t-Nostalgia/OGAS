"""Current game work, keyed by the game object that can settle it."""
import json
from collections import Counter
from uuid import uuid4

from iag.stellaris.execution.event_product import classify_event
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.execution.windows_managed_pending import PendingRoute


def research_work(fields):
    return [("economy", "research/" + area, "start_research",
             f"{area}: idle, {field['stored_research_points']} stored points")
            for area, field in fields.items() if field["slot_status"] == "empty"]


def responsibility(key):
    key = key.lower()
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
                bucket.bucket[i] = event.model_copy(update={
                    "source": "review/" + source, "event_name": "verify_outcome",
                    "detail": event.event_name + " no longer pending. Check the receipt or record expiry. " + event.detail})
                bucket.delivered.discard(event.event_id)
                bucket.attractor = max(bucket.attractor, bucket.config.spike_threshold)
            elif event.source == "review/" + source and key in current:
                bucket.bucket[i] = event.model_copy(update={"source": source})
    router.observe(source, rows, today, complete=complete)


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
    from .office_tasks import scope
    book = scope(service, country, "event_orders")
    for ident, order in service.store.items(book).items():
        if not order or ident in current:
            continue
        if not (order.get("manual") or consumed_by_order(order, country, ident)):
            continue
        roles = []
        for role, bucket in router.buckets.items():
            for task in tuple(bucket.bucket):
                if (task.source in ("game/events","review/game/events")
                        and task.event_id.split("/")[1] == ident):
                    roles.append(role)
                    router.resolve(role, task.event_id)
        service.store.event(service.session_id, country, "event_consumed",
                            {"id":ident, "role":roles[0] if roles else order.get("role"),
                             "run_id":order.get("run_id"), "effect_verified":bool(order.get("verified"))})
        service.store.put(book, ident, {})


def observe_work(service, country, router, today):
    world = service.observations.world(country)
    if world is None:
        return
    # Each empire is read in a different frame. Check coherence within that frame.
    observed = world.game_date
    dates = getattr(world, "domain_timestamps", {})
    def complete(domain):
        stamp = dates.get(domain, {})
        return stamp.get("status") != "partial" and stamp.get("game_date", observed) == observed
    if complete("research"):
        fields = world.research_profile(owner=country, game_root=None)["fields"]
        for area, field in fields.items():
            if field["slot_status"] in ("empty", "selected"):
                router.observe("game/research/" + area, research_work({area: field}), observed)
    if not service.observations.live_active():
        return

    if complete("economy"):
        economy = world.economy_state(owner=country)
        from .office_tasks import review_colonies
        review_colonies(service, country, economy, router, observed)
        work = []
        crime_known = True
        for colony in economy["planets"]:
            crime = colony.get("metrics", {}).get("crime")
            if crime is None:
                crime_known = False
            elif crime >= 50:
                key = "crime/" + str(colony["colony_id"])
                work.append(("economy", key, "crime", f"{key}: {crime}"))
        router.observe("game/colonies", work, observed, complete=crime_known)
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
            ("diplomacy", f"{action}/{key}", action, row.model_dump_json()) for key, row in active
        ], today, complete=not state.truncated)

    fields = {key: session[key] for key in ("country_id", "world_identity", "instance_id", "token")}
    try:
        opened = client.player_events(request_id="work-" + uuid4().hex, **fields)
    except (RuntimeError, ValueError, OSError) as error:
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
    router.observe("game/unclassified", [("supreme_leader", "notifications/unknown", "notification_key_unavailable",
                                          f"{unknown} unclassified notifications")] if unknown else [], today)
    for source, keys in (("alerts", bar["alerts"]), ("notifications", [k for k in messages if k])):
        if keys is not None:
            router.observe("game/" + source, [(responsibility(key), f"{source}/{key}/{i}", key, key)
                                              for key, count in Counter(keys).items() for i in range(count)], today,
                           complete=source != "notifications" or not unknown)
