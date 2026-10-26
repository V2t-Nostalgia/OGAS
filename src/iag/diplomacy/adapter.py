"""Lazy integration boundary; core startup does not import the optional module."""

from __future__ import annotations

import importlib
from pathlib import Path

from .contracts import SessionConfig


class DiplomacyUnavailable(RuntimeError):
    """The optional Galaxy Meeting module has not been activated."""


class DiplomacyAdapter:
    """One stable service surface for coordinator, desktop routes, and schedulers.

    ``transport_mode`` choices:
    - ``offline``: durable business state, no external transport
    - ``memory``: deterministic local transport for previews/tests
    - ``matrix_http``: lightweight direct Matrix Client-Server API
    """

    def __init__(
        self,
        storage_path: str | Path,
        *,
        transport_mode: str = "local",
        matrix_homeserver: str | None = None,
        matrix_access_token: str | None = None,
        matrix_user_id: str | None = None,
        module_entrypoint: str = "ogas_galaxy_meeting",
    ):
        if transport_mode not in {"local", "offline", "memory", "matrix_http"}:
            raise ValueError("Only OGAS-owned diplomacy transports are supported")
        self.storage_path = Path(storage_path)
        self.transport_mode = transport_mode
        self.matrix_homeserver = matrix_homeserver
        self.matrix_access_token = matrix_access_token
        self.matrix_user_id = matrix_user_id
        self.module_entrypoint = module_entrypoint
        self._module = None
        self._service = None
        self._session_id: str | None = None

    @property
    def available(self) -> bool:
        try:
            self._load_module()
            return True
        except DiplomacyUnavailable:
            return False

    @property
    def version(self) -> str | None:
        try:
            return str(getattr(self._load_module(), "__version__", "unknown"))
        except DiplomacyUnavailable:
            return None

    def _load_module(self):
        if self._module is None:
            try:
                self._module = importlib.import_module(self.module_entrypoint)
            except ImportError as exc:
                raise DiplomacyUnavailable(
                    "Galaxy Meeting is not activated; enable it and restart OGAS"
                ) from exc
        return self._module

    def _submodule(self, name: str):
        self._load_module()
        return importlib.import_module(f"{self.module_entrypoint}.{name}")

    def _db_path(self) -> Path:
        if self.storage_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
            path = self.storage_path
        else:
            path = self.storage_path / "galaxy_meeting.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _transport(self):
        if self.transport_mode == "local":
            return self._submodule("local_transport").LocalTransport(
                self._db_path().with_suffix(".rooms.sqlite3"))
        if self.transport_mode == "offline":
            return None
        if self.transport_mode == "memory":
            return self._submodule("transport").MemoryMatrixTransport()
        if self.transport_mode == "matrix_http":
            return self._submodule("transport").DirectMatrixTransport(
                self.matrix_homeserver or "",
                self.matrix_access_token or "",
                self.matrix_user_id or "",
            )
        raise ValueError(f"unsupported transport mode: {self.transport_mode}")

    def _ensure_service(self):
        module = self._load_module()
        if self._service is None:
            self._service = module.create_service(self._db_path(), transport=self._transport())
        return self._service

    async def start(self, *, background_poll: bool = False, poll_interval_seconds: float = 2.0) -> dict:
        module = self._load_module()
        service = self._ensure_service()
        if service is None:
            raise DiplomacyUnavailable("optional module did not provide create_service")
        await service.recover()
        if background_poll or self.transport_mode == "matrix_http":
            await service.start_polling(interval_seconds=poll_interval_seconds)
        return {
            "available": True,
            "version": getattr(module, "__version__", "unknown"),
            "mode": service.mode,
            "session": service.session_summary(),
        }

    async def configure_session(self, config: SessionConfig) -> dict:
        payload = config.model_dump(mode="json")
        payload["start_date"] = _game_date_dict(config.start_date)
        service = self._ensure_service()
        result = service.configure_session(
            self._submodule("service").SessionConfig.model_validate(payload)
        )
        self._session_id = config.session_id
        return result

    async def update_game_date(self, game_date: str | dict, *, paused: bool = False) -> dict:
        value = _game_date_dict(game_date)
        service = self._ensure_service()
        await service.update_game_date(
            self._submodule("system.gameDate").GameDate.model_validate(value), paused=paused
        )
        return service.session_summary()

    def view(self, country_id: str | int) -> dict:
        return self._require_service().view(str(country_id))

    async def view_async(self, country_id: str | int) -> dict:
        return self._require_service().view(str(country_id))

    async def execute(self, country_id: str | int, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise TypeError("payload must be an object")
        if "actor_mxid" in payload or "country_id" in payload:
            raise PermissionError("desktop actions cannot choose their identity")
        service = self._ensure_service()
        return await service.execute_action(str(country_id), payload)

    async def pending_triggers(self, country_id: str | int) -> list[dict]:
        service = self._ensure_service()
        return service.pending_triggers(str(country_id))

    async def finish_trigger(self, trigger_id: str, country_id: str | int, actions: list[dict]) -> dict:
        service = self._ensure_service()
        return await service.finish_trigger(trigger_id, str(country_id), actions)

    async def record_matrix_message(self, event: dict, *, text: str | None = None) -> dict:
        service = self._ensure_service()
        await service.record_matrix_message(event, text=text)
        return {"ok": True}

    async def poll_transport_once(self, *, timeout_ms: int = 0) -> dict:
        """Called from one scheduler/UI tick; no outbound Matrix event is produced."""
        service = self._ensure_service()
        return await service.poll_transport_once(timeout_ms=timeout_ms)

    async def start_polling(self, *, interval_seconds: float = 2.0, timeout_ms: int = 0) -> None:
        service = self._ensure_service()
        await service.start_polling(interval_seconds=interval_seconds, timeout_ms=timeout_ms)

    async def model_invocations(self, country_id: str | int) -> list[dict]:
        """Scheduler-facing requests. This adapter performs no model call itself."""
        triggers = await self.pending_triggers(country_id)
        output = []
        for trigger in triggers:
            policy = trigger.get("policy")
            output.append(
                {
                    "trigger_id": trigger["id"],
                    "country_id": str(country_id),
                    "kind": trigger["kind"],
                    "model_role": "diplomacy",
                    "system_prompt": policy["text"] if policy else None,
                    "policy_revision": policy["revision"] if policy else None,
                    "policy_provenance": policy["provenance"] if policy else None,
                    "context": trigger["context"],
                    "output_contract": {
                        "actions": "list[dict]",
                        "empty_list_means": "NO_ACTION",
                        "formal_war_protocol": {
                            "ultimatum": {
                                "action": "mail_send",
                                "recipients": ["<country_id>"],
                                "msg_type": "ultimatum",
                                "content": "<formal demands>",
                                "payload": {
                                    "demands": ["<demand>", "<demand>"],
                                    "deadline": {"year": 2300, "month": 2, "day": 1},
                                    "consequenceSequence": ["<stated consequence>"],
                                },
                            },
                            "response": {
                                "action": "mail_send",
                                "recipients": ["<ultimatum sender country_id>"],
                                "msg_type": "response",
                                "reply_to": "<existing ultimatum UUID>",
                                "content": "<formal reply>",
                                "payload": {"decision": "accept|reject"},
                            },
                            "war_declaration": {
                                "action": "mail_send",
                                "recipients": ["<ultimatum recipient country_id>"],
                                "msg_type": "declaration",
                                "content": "<formal declaration>",
                                "payload": {
                                    "declarationType": "war",
                                    "parameters": {
                                        "ultimatum_id": "<existing ultimatum UUID>",
                                        "war_goal_id": "wg_ogas_enforce_demands",
                                    },
                                },
                            },
                            "rules": [
                                "The deadline is the last timely response day; an accept on that date prevents escalation.",
                                "Reject or a later GameDate grants a dispute casus belli for the ultimatum pair.",
                                "Expiry never declares war automatically; a separate DeclarationNote WAR citing ultimatum_id is required.",
                                "Use one sender and one recipient and an existing ultimatum UUID for reply_to and ultimatum_id.",
                            ],
                        },
                    },
                }
            )
        return output

    async def political_context(self, country_id: str | int) -> dict:
        service = self._ensure_service()
        return service.political_context(str(country_id))

    async def ingest_signed_documents(self, country_id: str | int, documents: list[dict]) -> dict:
        """Trusted harness metadata import; no commitment or game action is inferred."""
        service = self._ensure_service()
        return service.ingest_signed_documents(str(country_id), documents)

    async def pending_game_actions(self, country_id: str | int) -> list[dict]:
        """Return the durable, session-scoped war action recovery set.

        Terminal rows stay in the module database for dependency validation,
        but acknowledged ``confirmed_by_save`` / failed / rejected / cancelled
        actions are not returned by this poll.
        """

        service = self._ensure_service()
        return service.pending_game_actions(str(country_id))

    async def record_game_action_result(
        self, country_id: str | int, action_id: str, result: dict
    ) -> dict:
        """Trusted execution-broker acknowledgement; never a player action."""

        if not isinstance(result, dict):
            raise TypeError("game action result must be an object")
        service = self._ensure_service()
        return service.record_game_action_result(str(country_id), str(action_id), result)

    async def record_commitment(
        self,
        country_id: str | int,
        *,
        counterparty_ids: list[str | int],
        text: str,
        provenance: dict,
        due_game_date: str | dict | None = None,
        request_id: str | None = None,
    ) -> dict:
        payload = {
            "action": "commitment_record",
            "counterparty_ids": [str(item) for item in counterparty_ids],
            "text": text,
            "provenance": provenance,
            "due_game_date": _game_date_dict(due_game_date) if due_game_date else None,
        }
        if request_id:
            payload["request_id"] = request_id
        return await self.execute(country_id, payload)

    async def update_commitment(
        self,
        country_id: str | int,
        *,
        commitment_id: str,
        state: str,
        evidence: dict,
    ) -> dict:
        return await self.execute(
            country_id,
            {
                "action": "commitment_update",
                "commitment_id": commitment_id,
                "state": state,
                "evidence": evidence,
            },
        )

    async def set_relation(
        self,
        country_id: str | int,
        *,
        to_country_id: str | int,
        state: str,
        score: int,
        provenance: dict,
    ) -> dict:
        return await self.execute(
            country_id,
            {
                "action": "relation_set",
                "to_country_id": str(to_country_id),
                "state": state,
                "score": score,
                "provenance": provenance,
            },
        )

    async def desktop_post(self, country_id: str | int, payload: dict, *, operator: bool = False) -> dict:
        """HTTP route helper: POST /diplomacy/{country_id}."""
        if payload.get("action") in {"settings_update", "game_session_end"}:
            if not operator:
                raise PermissionError("session administration requires the authenticated desktop operator")
            service = self._require_service()
            if payload["action"] == "game_session_end":
                return await service.end_session()
            changes = payload["settings"]
            if set(changes) - set(type(service.settings).model_fields):
                raise ValueError("unknown diplomacy setting")
            return service.set_settings(**changes).model_dump(mode="json")
        return await self.execute(country_id, payload)

    async def desktop_get(self, country_id: str | int) -> dict:
        """HTTP route helper: GET /diplomacy/{country_id}."""
        return await self.view_async(country_id)

    def _require_service(self):
        service = self._ensure_service()
        if service is None:
            raise DiplomacyUnavailable("remote diplomacy service requires an async operation")
        return service

    async def close(self) -> None:
        if self._service is not None:
            await self._service.stop_polling()
            transport = self._service.transport
            self._service.close()
            if self.transport_mode == "local" and transport is not None:
                transport.close()
            self._service = None


def _game_date_dict(value: str | dict) -> dict[str, int]:
    if isinstance(value, dict):
        return {key: int(value[key]) for key in ("year", "month", "day")}
    parts = value.strip().replace("-", ".").replace("/", ".").split(".")
    if len(parts) != 3:
        raise ValueError("game date must be YYYY.MM.DD")
    year, month, day = map(int, parts)
    return {"year": year, "month": month, "day": day}
