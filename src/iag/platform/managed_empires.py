"""Acknowledged managed empire lifecycle, independent of UI/Harness sessions."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from iag.stellaris.execution.execution_scope import qualify_managed_capabilities, session_scope
from iag.stellaris.execution.native_windows import bind_managed_session
from iag.stellaris.execution.native_runtime import NativeRuntimePrePostRejection


def write_reload_intents(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    countries = sorted(int(key) for key, row in rows.items() if row.get("desired"))
    galaxies = {row["galaxy_uuid"] for row in rows.values() if row.get("desired")}
    if len(galaxies) > 1:
        raise ValueError("One runtime reload intent cannot span campaigns")
    text = "OGAS-MANAGED-CLAIMS-1\n" + (next(iter(galaxies)) if galaxies else "") + "\n"
    text += ",".join(map(str, countries)) + "\n"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    temporary.replace(path)


class ManagedEmpireController:
    def __init__(self, *, client, store, campaign_id, controller_context, root, ordinary_desktop=False):
        self.client, self.store, self.campaign_id = client, store, campaign_id
        self.ordinary_desktop = ordinary_desktop
        self.controller_context = controller_context
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.namespace = "managed_empires/" + campaign_id

    def capabilities(self):
        context = self.controller_context()
        capabilities = qualify_managed_capabilities(self.client.describe_managed_empire_control(),
            build_id=context["build_id"], sdk_fingerprint=context["sdk_fingerprint"])
        if self.ordinary_desktop and capabilities["test_instance_only"]:
            raise ValueError("This runtime supports managed empires only on a test instance")
        if capabilities["control"].get("multiplayer_admission_open") is not True:
            raise ValueError("Managed empire control requires single player")
        if capabilities["control"].get("world_ptr") != context["world_identity"]:
            raise ValueError("Managed capabilities belong to another world")
        return capabilities

    def saved(self):
        return self.store.items(self.namespace)

    @property
    def reload_path(self):
        return self.root / "claims.txt"

    def _persist_reload(self):
        write_reload_intents(self.reload_path, self.saved())

    def reload_environment(self):
        if any(row.get("desired") for row in self.saved().values()):
            self._persist_reload()
            return {"OGAS_MANAGED_EMPIRE_CLAIMS_FILE": str(self.reload_path)}
        return {}

    def change(self, country, operation, *, galaxy_uuid):
        if type(country) is not int or not 0 <= country < 0xffffffff:
            raise ValueError("Country must be a complete generation-bearing reference")
        if operation not in {"claim", "pause", "resume", "release", "retry_restore"}:
            raise ValueError("Unknown managed empire lifecycle operation")
        context = self.controller_context()
        capabilities = self.capabilities()
        if country == context["country_id"]:
            raise ValueError("Human player Country cannot be claimed")
        if not galaxy_uuid or capabilities["control"].get("campaign_uuid") != galaxy_uuid:
            raise ValueError("Managed claim requires the bound campaign UUID")
        if capabilities.get("restore_blocked") and operation in {"claim", "resume"}:
            raise ValueError("Managed claim restore failed: " + str(capabilities["control"].get("restore_error")))
        previous = self.store.get(self.namespace, str(country), {"state": "released", "desired": False})
        if operation in {"pause", "resume"} and not previous.get("desired"):
            raise ValueError("Managed empire is not claimed")
        pending = {**previous, "galaxy_uuid": galaxy_uuid, "pending_operation": operation, "error": None}
        if operation == "claim":
            pending["desired"] = True
        self.store.put(self.namespace, str(country), pending)
        self._persist_reload()
        try:
            ack = self.client.managed_empire_control(context=context, country_id=country, operation=operation)
            if (ack.get("world_ptr") != context["world_identity"]
                    or ack.get("world_generation") != capabilities["world_generation"]
                    or ack.get("multiplayer_admission_open") is not True):
                raise ValueError("Managed control acknowledgement changed identity")
            rows = [row for row in ack["claimed"] if row["country_id"] == country]
            if operation == "release":
                if rows:
                    raise ValueError("Native release is not acknowledged")
                state = {**pending, "desired": False, "state": "released", "pending_operation": None}
            else:
                expected = "decision_paused" if operation in {"pause", "retry_restore"} else "active"
                # Explicitly adopting an already restored claim preserves its pause.
                # A separate acknowledged resume enables decisions; claim grants nothing.
                if operation == "claim" and len(rows) == 1 and rows[0].get("state") == "decision_paused":
                    expected = "decision_paused"
                if len(rows) != 1 or rows[0].get("state") != expected:
                    raise ValueError("Native managed stable state is not acknowledged")
                state = {**pending, "desired": True, "state": expected, "pending_operation": None,
                    "world_generation": ack["world_generation"], "claim_sequence": rows[0]["claim_sequence"]}
            self.store.put(self.namespace, str(country), state)
            self._persist_reload()
            return state
        except Exception as error:
            failed = {**pending, "error": str(error)}
            if (operation == "claim" and not previous.get("desired")
                    and isinstance(error, NativeRuntimePrePostRejection)):
                # The game refused a first claim outright: it is not a claim to
                # restore or reconcile after the next load.
                failed.update(desired=False, pending_operation=None)
            self.store.put(self.namespace, str(country), failed)
            if pending.get("desired") and not failed.get("desired"):
                self._persist_reload()
            raise

    def session_path(self, country, generation, claim_sequence):
        # A fresh incarnation owns separate quotes, resource reservations and receipts.
        context = self.controller_context()
        identity = (context["pid"], context["start_ticks"], context["world_identity"], generation, claim_sequence)
        incarnation = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
        return self.root / str(country) / incarnation / "session.json"

    def bind(self, country, *, read_only=False):
        capabilities = self.capabilities()
        rows = [row for row in capabilities["control"]["claimed"] if row["country_id"] == country]
        allowed = {"active", "decision_paused"} if read_only else {"active"}
        if len(rows) != 1 or rows[0]["state"] not in allowed:
            raise ValueError("Managed empire has no active acknowledged claim")
        if read_only:
            saved = self.saved().get(str(country), {})
            if (capabilities.get("restore_blocked") or not saved.get("desired")
                    or saved.get("pending_operation") is not None or saved.get("state") != rows[0]["state"]
                    or saved.get("world_generation") != capabilities["world_generation"]
                    or saved.get("claim_sequence") != rows[0]["claim_sequence"]):
                raise ValueError("Managed readonly binding requires a matching acknowledged claim")
        path = self.session_path(country, capabilities["world_generation"], rows[0]["claim_sequence"])
        controller = self.controller_context()
        if path.exists():
            context = json.loads(path.read_text(encoding="utf-8"))
            scope = session_scope(context, self.campaign_id)
            if (context["pid"], context["start_ticks"], context["world_identity"]) == (
                    controller["pid"], controller["start_ticks"], controller["world_identity"]):
                if scope.world_generation == capabilities["world_generation"] and scope.claim_sequence == rows[0]["claim_sequence"]:
                    return context, path
        context = bind_managed_session(self.client, controller, country_id=country, path=path,
            **({"read_only": True} if read_only else {}))
        return context, path

    def active_countries(self):
        capabilities = self.capabilities()
        if capabilities.get("restore_blocked"):
            return ()
        saved = self.saved()
        return tuple(row["country_id"] for row in capabilities["control"]["claimed"]
            if row["state"] == "active" and row["generation"] == capabilities["world_generation"]
            and saved.get(str(row["country_id"]), {}).get("state") == "active"
            and saved[str(row["country_id"])].get("pending_operation") is None
            and saved[str(row["country_id"])].get("claim_sequence") == row["claim_sequence"]
            and saved[str(row["country_id"])].get("world_generation") == row["generation"])
