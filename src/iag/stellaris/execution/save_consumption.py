"""Evidence required for the lower R-36 pending-consumption settlement tier."""
from pathlib import Path


def first_automatic_save(save, posted_unix):
    """Return the earliest retained engine autosave after Post in this campaign."""
    path = Path(save["path"])
    if not path.name.lower().startswith("autosave"):
        return None
    candidates = [p for p in path.parent.glob("*.sav")
                  if p.name.lower().startswith("autosave") and p.stat().st_mtime > posted_unix]
    if not candidates:
        return None
    first = min(candidates, key=lambda p: (p.stat().st_mtime_ns, p.name))
    return save["sha256"] if first == path else None


def consumption_provenance(save, posted):
    native = posted.get("native_post") or {}
    return (native.get("known_reply") is True and native.get("count") == 1
            and bool(native.get("request_id"))
            and posted.get("first_automatic_save_sha256") == save["sha256"])


def consumed(evidence, *, event=False):
    return {**evidence, "verified": True, "settlement_tier": "consumption_verified",
            "reason": "pending_consumed_with_one_known_native_post",
            "settlement_summary": "存档只能确认事件已被消费" if event else "存档只能确认提议已被消费"}
