"""Trusted, lazy NativePlay composition. Reading configuration never starts a game."""
from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.native import NativeHarnessAdapter
from iag.stellaris.execution.action_registry import ActionRisk, builtin_action_registry
from iag.stellaris.execution.native_play import build_native_play_service


from iag.stellaris.execution.product_actions import desktop_applications

DESKTOP_APPLICATIONS = desktop_applications()
DESKTOP_ROLES = {action: role for _, role, actions in DESKTOP_APPLICATIONS if role != "general" for action in actions}
DESKTOP_ACTION_TYPES = frozenset(action for _, _, actions in DESKTOP_APPLICATIONS for action in actions)


def desktop_roles(actions, categories=()):
    roles = {DESKTOP_ROLES[action] for action in actions if action in DESKTOP_ROLES}
    if "select_event_option" in actions:
        from iag.stellaris.execution.event_product import event_departments
        roles.update(event_departments(categories))
    return roles


def desktop_bindings(root, session_id, country_id, pipe, actions):
    return {"schema_version": "ogas.platform.native_play.v1", "bindings": [
        {"session_id": session_id, "country_id": country_id, "application_id": app,
         "domain": role, "action_types": [a for a in owned if a in actions],
         "risk_classes": sorted({builtin_action_registry().get(a).risk_class.value for a in owned if a in actions}),
         "execution_authorized": True,
         "config": {"native_capability_campaign_id": session_id,
                    "native_capability_session_path": str(root / "session.json"),
                    "native_capability_ledger_path": str(root / f"{app}.sqlite3"),
                    "native_capability_evidence_path": str(root / app),
                    "native_runtime_endpoint": pipe}}
        for app, role, owned in DESKTOP_APPLICATIONS if set(owned) & actions]}


class NativeBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1)
    country_id: int = Field(ge=0, le=0xFFFFFFFE, strict=True)
    application_id: str = Field(min_length=1)
    domain: Literal["economy", "research", "military", "diplomacy", "general"]
    config: dict
    action_types: list[str] = Field(min_length=1)
    risk_classes: list[ActionRisk] = Field(min_length=1)
    execution_authorized: bool = False
    revision: int = Field(default=0, ge=0)


class NativeCompositionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["ogas.platform.native_play.v1"]
    bindings: list[NativeBinding] = Field(min_length=1)


class ConfiguredNativeServices(Mapping):
    """Only the trusted operator file grants this upper bound of authority.

    PlatformService separately enforces current empire grants before dispatch.
    This object neither adopts a process nor loads a Runtime. Lazy binding still
    performs the existing exact process/build/world/SDK and OS access checks.
    """

    def __init__(self, config, *, windows_desktop=False, service_factory=None, rules_service_factory=None, queue_source=None, fleet_source=None,
                 edition_actions=None, department_snapshot_source=None, event_window_source=None, event_categories_source=None,
                 event_irreversible_source=None):
        self.config = NativeCompositionConfig.model_validate(config)
        self.factory = service_factory or build_native_play_service
        self.rules_service_factory = rules_service_factory
        self.windows_desktop = windows_desktop
        # callable(country_id) -> save-backed construction queue context (T-047), or None.
        self.queue_source = queue_source
        self.fleet_source = fleet_source
        self.edition_actions = edition_actions
        self.department_snapshot_source = department_snapshot_source
        self.event_window_source = event_window_source
        self.event_categories_source = event_categories_source
        self.event_irreversible_source = event_irreversible_source
        self.bindings, self.cache = {}, {}
        self.session_endpoints = {}
        self.lock = threading.RLock()
        domains = {}
        for binding in self.config.bindings:
            key = (binding.session_id, str(binding.country_id), binding.application_id)
            if key in self.bindings:
                raise ValueError("Duplicate native session/Country/Application binding")
            if domains.setdefault(binding.application_id, binding.domain) != binding.domain:
                raise ValueError("Application has inconsistent tool domains")
            if binding.config.get("native_capability_campaign_id") != binding.session_id:
                raise ValueError("Native campaign and Platform session must match")
            required = ("native_capability_session_path",
                        "native_capability_ledger_path", "native_capability_evidence_path",
                        "native_runtime_endpoint")
            if not windows_desktop:
                required += ("native_capability_sdk_path",)
            if any(not binding.config.get(field) for field in required):
                raise ValueError("Native binding needs endpoint, session, SDK, ledger and evidence paths")
            endpoint = binding.config["native_runtime_endpoint"]
            if self.session_endpoints.setdefault(binding.session_id, endpoint) != endpoint:
                raise ValueError("All empires in one session must use the same Native Runtime endpoint")
            self.bindings[key] = binding
        if windows_desktop:
            # Table-declared adapters may receive a separately acknowledged managed binding later.
            # No actor binding, action grant or Edition support is created here.
            for app, domain, _ in DESKTOP_APPLICATIONS:
                domains.setdefault(app, domain)
        self.adapters = tuple(NativeHarnessAdapter(self, application_id=app, domain=domain)
                              for app, domain in domains.items())

    @classmethod
    def from_path(cls, path, **kwargs):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), **kwargs)

    def __iter__(self):
        return iter(self.bindings)

    def __len__(self):
        return len(self.bindings)

    def __getitem__(self, key):
        with self.lock:
            binding = self.bindings[key]
            if key not in self.cache:
                enricher = None
                if binding.config.get("candidate_evidence_enabled") is True:
                    from iag.stellaris.execution.candidate_evidence import CandidateEvidenceEnricher
                    if self.rules_service_factory is None:
                        raise ValueError("Candidate evidence requires the configured RuleService")
                    enricher = CandidateEvidenceEnricher(self.rules_service_factory,
                        recorded_binding=binding.config.get("candidate_evidence_binding"))
                self.cache[key] = self.factory(binding.config, binding.application_id, {
                    "country_id": binding.country_id,
                    "action_types": binding.action_types,
                    "risk_classes": [risk.value for risk in binding.risk_classes],
                    "execution_authorized": binding.execution_authorized,
                    "revision": binding.revision,
                })
                self.cache[key].evidence_enricher = enricher
                self.cache[key].construction_rules = self.rules_service_factory
                self.cache[key].construction_binding = dict(binding.config.get('candidate_evidence_binding') or {})
                self.cache[key].construction_queue_source = self.queue_source
                self.cache[key].windows_fleet_source = self.fleet_source
                from iag.stellaris.execution.execution_scope import MANAGED_ACTIONS, is_managed_session

                play = self.cache[key]
                play.edition_actions = ((lambda: MANAGED_ACTIONS) if self.windows_desktop and is_managed_session(play.provider.context)
                                        else self.edition_actions)
                play.department_snapshot_source = self.department_snapshot_source
                play.store.live_receipts.world_source = (
                    lambda actor, action, **scope: self.department_snapshot_source(actor, fresh=action, **scope))
                self.cache[key].event_window_source = self.event_window_source
                self.cache[key].event_categories_source = self.event_categories_source
                self.cache[key].event_irreversible_source = self.event_irreversible_source
                if self.windows_desktop:
                    service = self.cache[key]
                    service.provider.native_domain_provider.windows_save_basis = service.windows_save_basis
                    service.provider.native_domain_provider.live_research_source = self.department_snapshot_source
            return self.cache[key]

    def extend(self, config):
        """Replace one acknowledged actor incarnation without touching other services."""
        incoming = NativeCompositionConfig.model_validate(config)
        with self.lock:
            for binding in incoming.bindings:
                endpoint = self.session_endpoints.get(binding.session_id)
                if endpoint != binding.config["native_runtime_endpoint"]:
                    raise ValueError("Managed scope uses another runtime endpoint")
                if not any(adapter.application_id == binding.application_id and adapter.domain == binding.domain
                           for adapter in self.adapters):
                    raise ValueError("Managed scope requires an existing Application and department")
                key = (binding.session_id, str(binding.country_id), binding.application_id)
                prior = self.bindings.get(key)
                if prior is not None and prior.config != binding.config and key in self.cache:
                    self.cache.pop(key).provider.world.close()
                self.bindings[key] = binding

    def preflight(self):
        # No catalog, status, authorization, pause, native validation or Post.
        return {"configured": True, "bound_services": len(self.cache),
                "native_probe_performed": False,
                "bindings": [{"session_id": b.session_id, "country_id": b.country_id,
                                  "application_id": b.application_id,
                                  "execution_authorized": b.execution_authorized,
                                  "path_checks": {name:Path(b.config[name]).exists() for name in (
                                      "native_capability_session_path", "native_capability_sdk_path",
                                      "native_capability_ledger_path") if name in b.config}}
                             for b in self.bindings.values()]}

    def close(self):
        with self.lock:
            for service in self.cache.values():
                service.provider.world.close()
            self.cache.clear()
