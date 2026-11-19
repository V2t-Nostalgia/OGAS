"""Trusted, lazy NativePlay composition. Reading configuration never starts a game."""
from __future__ import annotations

import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.native import NativeHarnessAdapter
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.native_play import build_native_play_service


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

    def __init__(self, config, *, service_factory=None, rules_service_factory=None):
        self.config = NativeCompositionConfig.model_validate(config)
        self.factory = service_factory or build_native_play_service
        self.rules_service_factory = rules_service_factory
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
            required = ("native_capability_session_path", "native_capability_sdk_path",
                        "native_capability_ledger_path", "native_capability_evidence_path",
                        "native_runtime_endpoint")
            if any(not binding.config.get(field) for field in required):
                raise ValueError("Native binding needs endpoint, session, SDK, ledger and evidence paths")
            endpoint = binding.config["native_runtime_endpoint"]
            if self.session_endpoints.setdefault(binding.session_id, endpoint) != endpoint:
                raise ValueError("All empires in one session must use the same Native Runtime endpoint")
            self.bindings[key] = binding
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
            return self.cache[key]

    def preflight(self):
        # No catalog, status, authorization, pause, native validation or Post.
        return {"configured": True, "bound_services": len(self.cache),
                "native_probe_performed": False,
                "bindings": [{"session_id": b.session_id, "country_id": b.country_id,
                                  "application_id": b.application_id,
                                  "execution_authorized": b.execution_authorized,
                                  "path_checks": {name:Path(b.config[name]).exists() for name in (
                                      "native_capability_session_path", "native_capability_sdk_path",
                                      "native_capability_ledger_path")}}
                             for b in self.bindings.values()]}

    def close(self):
        with self.lock:
            for service in self.cache.values():
                service.provider.world.close()
            self.cache.clear()
