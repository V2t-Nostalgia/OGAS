"""Recover one durable department Post by inspecting its original ticket only."""
from datetime import UTC, datetime
import hashlib
import json
import uuid

from .native_process import write_new


def recover(service, action, snapshot):
    from .windows_department import _matched

    store = service.store
    pending = next((row for row in store.pending() if row["request_id"] == action.request_id), None)
    if pending is None or pending.get("result") is not None:
        return False
    candidate = store.get(action.candidate.candidate_id)
    directory = service.provider.output / ("department-submit-" + hashlib.sha256(action.request_id.encode()).hexdigest())
    proof = directory / "source-effect-review.json"
    if not proof.is_file():
        return False
    review = json.loads(proof.read_text(encoding="utf8"))
    posts = []
    for path in (directory / "requests").glob("*/started.json"):
        row = json.loads(path.read_text(encoding="utf8"))
        if row["action"] == "post_recovered_candidate" and row["operation"] == "post_candidate":
            posts.append((path, row))
    if len(posts) != 1:
        return False
    path, recorded = posts[0]
    context = recorded["context"]
    selector = recorded["selector"]
    if (context["country_id"] != candidate.actor_country_id
            or context["world_identity"] != candidate.context.world_identity
            or context["instance_id"] != candidate.context.instance_id
            or selector["candidate_identity"] != candidate.candidate_id
            or selector["command"] != candidate.command_name
            or selector["review_sha256"] != hashlib.sha256(proof.read_bytes()).hexdigest()
            or review["build_id"] != candidate.context.build_id
            or review["sdk_fingerprint"] != candidate.context.sdk_fingerprint
            or "effect_basis" not in review):
        raise ValueError("Interrupted department Post journal identity changed")
    live = service.client.session_identity(request_id="recovery-identity-" + uuid.uuid4().hex)
    catalog = service.client.describe_recovered_commands(request_id="recovery-catalog-" + uuid.uuid4().hex)
    if (live["world_identity"] != candidate.context.world_identity
            or live["process_id"] != candidate.context.process_id
            or catalog.instance_id != candidate.context.instance_id
            or catalog.process_id != candidate.context.process_id
            or catalog.build_id != candidate.context.build_id
            or catalog.sdk_fingerprint != candidate.context.sdk_fingerprint):
        return False  # A different incarnation cannot answer the old ticket.
    response = service.client.reconcile_request(request_id=recorded["request_id"],
        action="post_recovered_candidate", country_id=candidate.actor_country_id,
        command_name=candidate.command_name)
    if response is None:
        return False  # Unknown stays unknown; there is no send/replay path here.
    reply = {"response":response.model_dump(mode="json"), "payload":json.loads(response.target_echo)}
    matched = _matched(reply, candidate, context, True)
    if not matched:
        # Keep unmatched cached responses as diagnostics, never infer execution.
        return False
    completed = path.parent / "completed.json"
    if not completed.exists():
        write_new(completed, reply)
    store.finish(action.request_id, candidate, {"submitted":True,"correlated_post":True,
        "native_reply":reply, **review["effect_basis"], "recovered_original_ticket":True,
        "replayed":False})
    if snapshot is None:
        result = service.broker._native_receipt(action, store, None).model_copy(update={
            "created_at":datetime.fromtimestamp(path.stat().st_mtime, UTC)})
        store.finish_broker(action.request_id, service.broker._execution_fingerprint(action),
                            result.model_dump(mode="json"))
    return True
