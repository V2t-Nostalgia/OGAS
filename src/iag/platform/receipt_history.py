"""Saved receipt settlement survives a Native incarnation, without reviving it."""
import hashlib
from pathlib import Path

NAMESPACE = "native_receipt_history.v1"


def eligible_receipts(service, country):
    from datetime import datetime
    timeline, limits = service.agent_history.receipt_cut()

    def eligible(run):
        if not run.startswith("play-"):
            return True
        row = service.store.execution(f"agent-{service.session_id}-{country}-{run}")
        if row is None:
            return False
        source = row["payload"].get("timeline", 0)
        if source == timeline:
            return True
        cutoff = limits.get(source)
        return cutoff is not None and datetime.fromisoformat(row["created_at"]).timestamp() * 1e9 <= cutoff
    return eligible


def receipt_stores(service, current):
    """Register live ledgers; reopen same-campaign historical ledgers for reads only.

    This returns stores to the save reconciler, never providers, execution
    bindings, authority or Native clients. Old quotes/tokens stay invalid.
    """
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, NativeCapabilityStore

    galaxy = service._observed_galaxy_uuid()
    seen = set()
    for key, store, output in current:
        path = str(store.path.resolve())
        seen.add(path)
        entry = {"session_id":service.session_id, "galaxy_uuid":galaxy,
                 "country_id":int(key[1]), "application_id":key[2],
                 "path":path, "output":str(output), "context":store.context.model_dump(mode="json")}
        service.store.put(NAMESPACE, hashlib.sha256(path.encode()).hexdigest(), entry)
        yield key, store, output
    if not galaxy:
        return
    for entry in service.store.items(NAMESPACE).values():
        if (entry["session_id"] != service.session_id or entry["galaxy_uuid"] != galaxy
                or entry["path"] in seen or not Path(entry["path"]).is_file()):
            continue
        context = NativeCapabilityContext.model_validate(entry["context"])
        if context.country_id != entry["country_id"]:
            raise ValueError("Historical receipt actor differs from its recorded scope")
        key = (service.session_id, str(entry["country_id"]), entry["application_id"])
        yield key, NativeCapabilityStore(entry["path"], context), Path(entry["output"])


def saved_receipts(service, country, requests, current):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityStore

    result = {}
    for key, store, _ in receipt_stores(service, current):
        if int(key[1]) != country or key[2] not in requests:
            continue
        for request_id, receipt in NativeCapabilityStore.saved_receipts(
            store.path, requests[key[2]], include_construction_progress=True
        ).items():
            result.setdefault(request_id, receipt)
    return result
