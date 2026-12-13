"""Typed operational feedback, separate from game-rule rejection suppression."""
import re

NAMESPACE = "automatic_revalidation_feedback.v1"


def classify(reason, *, native):
    if "same-date, same-country" in reason or reason.startswith("observation_snapshot_"):
        return {"kind":"platform_timing", "condition_to_recheck":"current_same_country_paused_save"}
    # Read the engine's explicit shortfall, never infer one from an unknown price.
    missing = {key:float(amount) for key,amount in re.findall(
        r"Lacking[^\n]*?\x13([a-z][a-z0-9_]*)\|\d+ ([0-9]+(?:\.[0-9]+)?)", reason)} if native else {}
    if missing:
        return {"kind":"resource_shortfall", "resource_shortfalls":missing, "notify_department":"economy"}
    return {"kind":"engine_rejection" if native else "platform_preparation"}


def record(service, batch, action, target, reason, *, native):
    from .automatic_planning import target_key

    visible=service.visible(batch.country)
    row={"action_type":action,"target":target,"reason":reason,"game_rejected":native,
         "game_date":visible["game_date"],"session_id":batch.session_id,"timeline":visible["timeline"],
         **classify(reason,native=native)}
    rows=service.store.get(NAMESPACE,batch.key,{})
    rows[target_key(action,target)]=row
    service.store.put(NAMESPACE,batch.key,rows)
    service.store.event(batch.session_id,batch.country,"automatic_revalidation_feedback",row)
    if row["kind"]=="resource_shortfall":
        from iag.harness.contracts import AgentRole
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
        if PRODUCT_ACTIONS[action].role != "economy":
            service.harness(batch.country).store.add_correction(batch.session_id,str(batch.country),
                AgentRole.ECONOMY,batch.id,"resource-shortfall-"+action,
                observed="department_resource_shortfall",expected=action,
                evidence={"revalidation_feedback":row})
    return row


def current(service, batch):
    rows=service.store.get(NAMESPACE,batch.key,{})
    return [row for row in rows.values() if row["session_id"]==batch.session_id
            and row["timeline"]==batch.observation.get("timeline")]
