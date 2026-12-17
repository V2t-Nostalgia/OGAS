"""Fresh saved candidate/effect baselines inside an existing paused window."""
import re
import time
import uuid
import zipfile
from pathlib import Path

from . import campaign_binding


def ensure_department_snapshot(service, batch, endpoint, session, transport):
    """Capture only when save-backed observation is still used; disabled under live memory observation."""
    if service.observations.live_active():
        return {
            "state": "not_required",
            "reason": "live_memory_observation_active",
            "game_date": service.observations.game_date,
        }
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
    actions = set(service.execution_config(batch.country)["allowed_actions"])
    actor = session.get("decision_actor_identity")
    if actor:
        if actor[0] != batch.country or not actions:
            raise RuntimeError("managed_observation_authority_required")
        snapshot = capture_department_snapshot(service, batch, endpoint, session, transport)
        if snapshot["state"] == "unavailable":
            raise RuntimeError(snapshot["reason"])
        return snapshot
    if not any(PRODUCT_ACTIONS[action].route in {"windows_department", "windows_managed_pending"}
               for action in actions if action in PRODUCT_ACTIONS):
        return {"state": "not_required"}
    return capture_department_snapshot(service, batch, endpoint, session, transport)


def capture_department_snapshot(service, batch, endpoint, session, transport, *, force=False):
    """Adopt one engine save from the authorized paused window."""
    outcome, _, status = transport(endpoint, session, "status")
    date = status.get("game_date")
    if outcome != "confirmed" or status.get("paused") is not True or not date:
        raise RuntimeError("observation_snapshot_requires_current_paused_session")
    if service.observations.game_date == date and not force:
        return {"state": "same_date", "game_date": date}
    if status.get("observation_save_supported") is not True:
        # Existing adapters still expose legacy live actions. Save-backed quotes
        # retain their original strict refusal; this is not stale-save admission.
        return {"state": "unavailable", "reason": "adapter_without_observation_save"}
    if status.get("save_in_progress") is not False:
        raise RuntimeError("observation_snapshot_save_state_not_idle")
    bound = campaign_binding.bound_campaign_dir(service.settings())
    if bound is None:
        raise RuntimeError("observation_snapshot_campaign_directory_required")
    request_id = "observation_" + uuid.uuid4().hex
    name = "ogas_" + request_id
    path = bound / (name + ".sav")
    selectors = {key: session[key] for key in ("country_id", "world_identity", "instance_id", "token")}
    service.store.event(batch.session_id, batch.country, "automatic_snapshot_requested",
                        {"request_id":request_id, "game_date":date, "save_name":name})
    reply = service.executor.native_client().capture_observation_save(request_id=request_id, **selectors)
    if reply["game_date"] != date or reply["galaxy_uuid"] != service._observed_galaxy_uuid():
        raise RuntimeError("observation_snapshot_identity_changed")
    deadline = time.monotonic() + 60
    while True:
        outcome, _, current = transport(endpoint, session, "status")
        if outcome != "confirmed" or current.get("paused") is not True or current.get("game_date") != date:
            raise RuntimeError("observation_snapshot_pause_or_date_changed")
        if current.get("save_in_progress") is False and path.is_file():
            break
        if time.monotonic() >= deadline:
            raise RuntimeError("observation_snapshot_not_completed_no_business_submission")
        time.sleep(.05)
    try:
        with zipfile.ZipFile(path) as archive:
            archive.getinfo("meta")
            archive.getinfo("gamestate")
            if archive.testzip() is not None:
                raise RuntimeError("observation_snapshot_archive_incomplete")
    except (KeyError, zipfile.BadZipFile) as error:
        raise RuntimeError("observation_snapshot_archive_incomplete") from error
    if campaign_binding.read_save_galaxy_uuid(path) != reply["galaxy_uuid"]:
        raise RuntimeError("observation_snapshot_saved_campaign_mismatch")
    # A fixed-file selection advances to the engine-written observation in the
    # same bound directory. Follow-latest selections need no setting change.
    if service.settings().get("save_path"):
        service.save_settings({"save_path":str(path)})
    service.observe()
    if (service.observations.original.resolve() != path.resolve()
            or service.observations.game_date != date):
        raise RuntimeError("observation_snapshot_not_ingested")
    service._poll_session()
    scope = f"{batch.session_id}/{batch.country}"
    previous = service.store.get("owned_observation_save", scope)
    service.store.put("owned_observation_save", scope, str(path))
    if previous:
        old = Path(previous)
        if old.parent.resolve() == bound.resolve() and re.fullmatch(r"ogas_observation_[0-9a-f]{32}\.sav", old.name):
            old.unlink(missing_ok=True)
    service.store.event(batch.session_id, batch.country, "automatic_snapshot_observed",
        {"request_id":request_id, "game_date":date, "snapshot_id":service.observations.snapshot.identity.sha256,
         "path":str(path), "phase":"before_business_admission"})
    return {"state":"captured", "request_id":request_id, "game_date":date,
            "snapshot_id":service.observations.snapshot.identity.sha256, "path":str(path)}
