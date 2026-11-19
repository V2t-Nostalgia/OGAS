"""Bounded, non-submitting native fleet path evidence on the existing session lane."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class NativeBypassState(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    type: str = Field(min_length=1, max_length=160)
    active: bool
    pathfind_usable: bool


class NativeMovementAvailability(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_available: bool | None = None
    source_ref: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)
    fleet_ready: bool | None = None
    fleet_mobile: bool | None = None
    target_possible: bool | None = None
    command_valid: bool | None = None
    available_now: bool
    fleet_reason: str = Field(default="", max_length=4096)
    target_reason: str = Field(default="", max_length=4096)
    command_reason: str = Field(default="", max_length=4096)
    reason: str = ""
    combat_effect: None = None
    cooldown_active: bool | None = None
    cooldown_remaining_days: int | None = Field(default=None, ge=0)
    scatter_radius_raw: int | None = None
    scatter_scale: Literal[100000] | None = None
    arrival_system_guaranteed: Literal[False] | None = None

    @model_validator(mode="after")
    def availability_requires_all_predicates(self):
        if self.available_now and (
            self.source_available is False
            or self.fleet_mobile is False
            or any(
                v is not True
                for v in (self.fleet_ready, self.target_possible, self.command_valid)
            )
        ):
            raise ValueError(
                "Active movement requires fleet, target and queue-command predicates"
            )
        if self.source_available is True and self.source_ref is None:
            raise ValueError("Active movement source identity missing")
        if self.cooldown_active is True and self.cooldown_remaining_days is None:
            raise ValueError("Active cooldown requires a native remaining-days observation")
        if self.cooldown_active is not True and self.cooldown_remaining_days is not None:
            raise ValueError("Remaining days require a current active cooldown")
        return self


class NativeActiveMoves(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["native_predicates", "unqualified_abi", "unqualified_coordinate"]
    execution_authorized: Literal[False]
    jump_drive: NativeMovementAvailability | None = None
    quantum_catapult: NativeMovementAvailability | None = None

    @model_validator(mode="after")
    def evidence_matches_status(self):
        if self.status == "native_predicates":
            if self.jump_drive is None or self.quantum_catapult is None:
                raise ValueError("Movement predicate evidence missing")
            if (
                self.quantum_catapult.available_now
                and self.quantum_catapult.source_available is not True
            ):
                raise ValueError("Catapult availability requires a current native source")
        elif self.jump_drive is not None or self.quantum_catapult is not None:
            raise ValueError("Unqualified movement cannot carry availability claims")
        return self


class NativeNavigationNode(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    native_method: int = Field(ge=0, le=0xFFFFFFFF)
    bypass_ref: int = Field(ge=0, le=0xFFFFFFFF)
    cumulative_before_node_days_raw: int
    bypass: NativeBypassState | None = None


class NativeNavigation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["ogas.native_navigation.v1"] = Field(alias="schema")
    native_type: Literal["CFleet"]
    reference: int = Field(ge=0, lt=0xFFFFFFFF)
    operation: Literal["navigation"]
    accessor: str
    sdk_fingerprint: str
    resolved: Literal[True]
    submitted: Literal[False]
    origin_system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    destination_system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    native_path_found: bool
    native_path_access: bool | None = None
    estimated_days_raw: int
    estimated_days_scale: Literal[100000]
    nodes: list[NativeNavigationNode] = Field(max_length=4096)
    active_jump_included: Literal[False]
    catapult_included: Literal[False]
    execution_authorized: Literal[False]
    active_moves: NativeActiveMoves | None = None
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    game_date_before: int = Field(ge=0)
    game_date_after: int = Field(ge=0)
    tick: int = Field(ge=0)
    actor_country_id: int = Field(ge=0, lt=0xFFFFFFFF)
    frozen_date_required: Literal[True]
    authorization: Literal["research"]

    @model_validator(mode="after")
    def consistent_path(self):
        if self.accessor != str(self.destination_system_id):
            raise ValueError("Navigation target mismatch")
        if self.game_date_before != self.game_date_after:
            raise ValueError("Navigation crossed game dates")
        if self.native_path_found != bool(self.nodes):
            raise ValueError("Navigation completeness mismatch")
        if self.nodes and self.nodes[-1].system_id != self.destination_system_id:
            raise ValueError("Navigation did not reach target")
        return self

    def decision_summary(self):
        """Semantic evidence only; raw session/SDK identities remain in the audit."""
        route = []
        previous_system = self.origin_system_id
        for node in self.nodes:
            method = {0: "hyperlane", 1: "bypass"}.get(node.native_method, "unknown")
            if node.system_id == previous_system:
                method = "within_system"
            route.append(
                {
                    "system_id": node.system_id,
                    "method": method,
                    "bypass": node.bypass.model_dump() if node.bypass else None,
                    "cumulative_before_node_days": node.cumulative_before_node_days_raw
                    / self.estimated_days_scale,
                }
            )
            previous_system = node.system_id
        moves = (
            self.active_moves.model_dump(exclude_none=True)
            if self.active_moves
            else {"status": "unknown"}
        )
        for name in ("jump_drive", "quantum_catapult"):
            if name in moves:
                radius = moves[name].pop("scatter_radius_raw", None)
                scale = moves[name].pop("scatter_scale", None)
                moves[name]["combat_effect"] = None
                if name == "quantum_catapult":
                    # Typed constructor + active04 saved order independently agree
                    # on this circle radius. It is not a probability distribution.
                    moves[name]["native_target_search_radius"] = (
                        {"value": radius / scale, "unit": "galactic_coordinate_units",
                         "meaning": "Native candidate destination search circle around the requested coordinate"}
                        if radius is not None and radius >= 0 and scale == 100000
                        and moves[name].get("source_available") is True else None
                    )
                    moves[name]["arrival_uncertainty"] = "not_quantified"
        return {
            "fleet_id": self.reference,
            "origin_system_id": self.origin_system_id,
            "destination_system_id": self.destination_system_id,
            "route_found": self.native_path_found,
            "route_access": self.native_path_access if self.native_path_found else None,
            "estimated_travel_days": self.estimated_days_raw / self.estimated_days_scale
            if self.native_path_found
            else None,
            "route": route,
            "active_movement": moves,
            "execution_authorized": False,
            "limitations": [
                "Current native route and time estimate, not an arrival guarantee or execution permit.",
                "Automatic navigation excludes separately activated jump-drive and catapult orders.",
                "Combat effects, destination risk and synchronized multi-fleet arrival are not established by this query.",
            ],
        }

    def planning_options(self, authorized_actions, *, active_adapter_qualified):
        """Comparable evidence, not an automatic choice or a new action registry."""
        summary = self.decision_summary()
        target = {'fleet_id': self.reference, 'destination_system_id': self.destination_system_id}
        options = []
        if 'move_fleet' in authorized_actions:
            options.append({'mode': 'ordinary', 'action_type': 'move_fleet', 'target': target,
                'available_now': self.native_path_found and self.native_path_access is True,
                'estimated_travel_days': summary['estimated_travel_days'],
                'channels': sorted({n['bypass']['type'] if n['bypass'] else n['method']
                                    for n in summary['route'] if n['method'] != 'within_system'}),
                'destination_risk': 'unknown', 'combat_effect': 'unknown',
                'route_selection': 'native automatic navigation; not independently forced bypass modes'})
        if 'native_queue_fleet_order_command' in authorized_actions:
            for mode, key in (('jump', 'jump_drive'), ('catapult', 'quantum_catapult')):
                evidence = summary['active_movement'].get(key, {})
                options.append({'mode': mode, 'action_type': 'native_queue_fleet_order_command',
                    'target': {'movement_mode': mode, **target},
                    'available_now': active_adapter_qualified and evidence.get('available_now') is True,
                    'execution_adapter_qualified': active_adapter_qualified,
                    'estimated_travel_days': None, 'destination_risk': 'unknown',
                    'combat_effect': 'unknown', 'replaces_current_orders': True,
                    'native_evidence': evidence})
        return options
