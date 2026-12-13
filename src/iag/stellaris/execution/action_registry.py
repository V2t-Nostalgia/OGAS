"""Public semantic action contracts for Stellaris side effects.

Applications depend on these models, never on packet fields or runtime hook
addresses.  A backend is responsible for resolving a validated semantic target
to its private transport representation.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, model_serializer, model_validator

from iag.core.contracts import FrozenContract
from .blocker_native_bindings import ClearBlockerTarget as _BlockerTarget
from .army_targets_t378 import RecruitArmyTargetT378 as _ArmyRecruitTarget, CancelArmyRecruitmentTargetT378 as _ArmyCancelTarget
from .terraforming_targets_t378 import StartTerraformingTarget as _StartTerraformingTarget, CancelTerraformingTarget as _CancelTerraformingTarget


ACTION_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
TECHNOLOGY_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
RESOURCE_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class ActionRisk(StrEnum):
    """Stable risk classes used by permission and audit policy."""

    STATE_CHANGE = "state_change"
    DESTRUCTIVE_STATE_CHANGE = "destructive_state_change"
    IRREVERSIBLE_STATE_CHANGE = "irreversible_state_change"
    STATE_CHANGE_REQUIRES_FRESH_SAVE = "state_change_requires_fresh_save"


class VerificationState(StrEnum):
    """Evidence level currently attached to an action implementation."""

    LIVE_VERIFIED = "live_verified"
    NATIVE_VALID = "native_valid"
    BUILD_VALIDATION_PENDING = "build_validation_pending"
    PAIRED_CAPTURE = "paired_capture"


class BackendId(StrEnum):
    """Internal backend identities; Applications select capabilities instead."""

    SESSION_PROXY = "session_proxy"
    CARRIER_CLICK = "carrier_click"
    NATIVE_RUNTIME = "native_runtime"


class SemanticTarget(FrozenContract):
    """Base class for public, transport-independent action targets."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class BuildBuildingTarget(SemanticTarget):
    colony_id: int = Field(ge=0)
    zone_id: int = Field(ge=0)
    building_id: str = Field(min_length=1, max_length=160)


class _BuildingMutationTarget(SemanticTarget):
    colony_id: int = Field(ge=0)
    building_object_id: int = Field(ge=0)
    target_building_id: str = Field(min_length=1, max_length=160)


class UpgradeBuildingTarget(_BuildingMutationTarget):
    zone_id: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)
    queue: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)

    @model_validator(mode="after")
    def check_windows_references(self):
        if (self.zone_id is None) != (self.queue is None):
            raise ValueError("Building upgrades with Windows references require both zone_id and queue.")
        return self

    @model_serializer(mode="wrap")
    def omit_legacy_references(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}


class ReplaceBuildingTarget(_BuildingMutationTarget):
    pass


class DemolishBuildingTarget(SemanticTarget):
    colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    building_object_id: int = Field(ge=0, lt=0xFFFFFFFF)


class BuildDistrictTarget(SemanticTarget):
    colony_id: int = Field(ge=0)
    district_type: str = Field(min_length=1, max_length=160)


class ClearBlockerTarget(_BlockerTarget, SemanticTarget):
    pass


class SetColonyDesignationTarget(SemanticTarget):
    colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    designation: str = Field(min_length=1, max_length=160)


class PrioritizeJobTarget(SemanticTarget):
    colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    job_type: str = Field(min_length=1, max_length=160)


class JobWorkforceChangeTarget(SemanticTarget):
    colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    job_id: int = Field(ge=0, lt=0xFFFFFFFF)
    delta: int = Field(ge=-92233720368547, le=92233720368547)

    @model_validator(mode='after')
    def nonzero_workforce_change(self):
        if self.delta == 0:
            raise ValueError('Workforce change must be nonzero')
        return self


class ResettlePopulationTarget(SemanticTarget):
    source_colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    pop_group_id: int = Field(ge=0, lt=0xFFFFFFFF)
    target_colony_id: int = Field(ge=0, lt=0xFFFFFFFF)

    @model_validator(mode="after")
    def distinct_colonies(self):
        if self.source_colony_id == self.target_colony_id:
            raise ValueError("Population resettlement requires two different colonies")
        return self


class BuildZoneTarget(SemanticTarget):
    colony_id: int = Field(ge=0)
    district_id: int = Field(ge=0)
    slot_index: int = Field(ge=0)
    zone_type: str = Field(min_length=1, max_length=160)


class MoveFleetTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    destination_system_id: int = Field(ge=0)


class MoveFleetToCoordinateTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    system_id: int = Field(ge=0)
    x: int
    y: int


class AttackFleetTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    target_fleet_id: int = Field(ge=0)


class BombardmentStanceTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    stance: Literal["raiding", "selective", "indiscriminate"]


class LandArmiesTarget(SemanticTarget):
    army_fleet_id: int = Field(ge=0)
    target_colony_id: int = Field(ge=0)


class RecruitArmyTarget(_ArmyRecruitTarget, SemanticTarget):
    pass


class CancelArmyRecruitmentTarget(_ArmyCancelTarget, SemanticTarget):
    pass


class StartTerraformingTarget(_StartTerraformingTarget, SemanticTarget):
    pass


class CancelTerraformingTarget(_CancelTerraformingTarget, SemanticTarget):
    pass


class RepairFleetTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)


class UpgradeFleetTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    shipyard_starbase_id: int = Field(ge=0)


class ConfigureShipAutomationTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    options: tuple[str, ...] = Field(min_length=1, max_length=16)


class BuildStarbaseTarget(SemanticTarget):
    construction_fleet_id: int = Field(ge=0)
    target_system_id: int = Field(ge=0)


class OrderColonyShipTarget(SemanticTarget):
    target_planet_id: int = Field(ge=0)
    species_id: int = Field(ge=0)
    colony_designation: str = Field(min_length=1, max_length=160)
    ship_design_id: int = Field(ge=0)
    source_shipyard_starbase_id: int = Field(ge=0)


class ColonizeWithExistingShipTarget(SemanticTarget):
    colony_ship_fleet_id: int = Field(ge=0)
    target_planet_id: int = Field(ge=0)


class UpgradeStarbaseTarget(SemanticTarget):
    starbase_id: int = Field(ge=0)
    target_level: str = Field(min_length=1, max_length=160)
    queue: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)

    @model_serializer(mode="wrap")
    def omit_legacy_queue(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}


class SetStarbaseComponentTarget(SemanticTarget):
    starbase_id: int = Field(ge=0)
    component_id: str = Field(min_length=1, max_length=160)
    slot_index: int = Field(ge=0)


class ResearchTarget(SemanticTarget):
    """A candidate-backed research choice; country/actor data is authority state."""

    area: Literal["physics", "society", "engineering"]
    technology_id: str = Field(
        min_length=1,
        max_length=160,
        pattern=TECHNOLOGY_ID_RE.pattern,
    )
    expected_current_technology_id: str | None = Field(
        default=None,
        description="Selection precondition checked by the save-backed research executor. Native-domain offers do not populate this guard; it is not an observation of the current research slot.",
        max_length=160,
        pattern=TECHNOLOGY_ID_RE.pattern,
    )


class MarketTradeTarget(SemanticTarget):
    """One immediate market trade expressed in game-defined lots."""

    resource_key: str = Field(
        min_length=1,
        max_length=160,
        pattern=RESOURCE_KEY_RE.pattern,
    )
    lots: int = Field(ge=1, le=0x7FFFFFFF)


class SelectEventOptionTarget(SemanticTarget):
    """Choose a currently legal option from one exact open event instance."""

    open_event_id: int = Field(ge=0, le=0x7FFFFFFF)
    option_index: int = Field(ge=0, le=0x7FFFFFFF)


class CommunityMembershipTarget(SemanticTarget):
    """Change membership for the country bound by the active session."""


class SystemClaimTarget(SemanticTarget):
    system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    claim_count: int = Field(ge=1, le=0x7FFFFFFF)


class DeclareWarTarget(SemanticTarget):
    target_country_id: int = Field(ge=0, lt=0xFFFFFFFF)
    war_goal_type_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class DefenderWarGoalTarget(SemanticTarget):
    war_id: int = Field(ge=0, lt=0xFFFFFFFF)
    war_goal_type_key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class PeaceOfferTarget(SemanticTarget):
    war_id: int = Field(ge=0, lt=0xFFFFFFFF)
    target_country_id: int = Field(ge=0, lt=0xFFFFFFFF)


class GalacticResolutionTarget(SemanticTarget):
    resolution_id: int = Field(ge=0, le=0xFFFFFFFF)


class BorrowDiplomaticWeightTarget(GalacticResolutionTarget):
    target_country_id: int = Field(ge=0, lt=0xFFFFFFFF)
    favors: int = Field(ge=1, le=10)


class GalacticVoteTarget(GalacticResolutionTarget):
    stance: Literal["support", "oppose", "abstain"] = Field(max_length=32)



class RespondDiplomaticActionTarget(SemanticTarget):
    """Accept or reject one currently pending diplomatic action."""

    pending_action_id: int = Field(ge=1, le=0xFFFFFFFFFFFFFFFF)
    accept: bool


class VoteDiplomaticActionTarget(SemanticTarget):
    """Cast this authority country's vote on a pending diplomatic action."""

    pending_action_id: int = Field(ge=1, le=0xFFFFFFFFFFFFFFFF)
    support: bool


class ShipyardDesignTarget(SemanticTarget):
    shipyard_starbase_id: int = Field(ge=0, le=0xFFFFFFFE)
    design_id: int = Field(ge=0, le=0xFFFFFFFE)
    queue: int | None = Field(default=None, ge=0, le=0xFFFFFFFE)
    source_ship: int | None = Field(default=None, ge=0, le=0xFFFFFFFE)

    @model_validator(mode="after")
    def validate_windows_references(self):
        if self.source_ship is not None and self.queue is None:
            raise ValueError("A Windows source_ship fallback requires an expected queue.")
        return self

    @model_serializer(mode="wrap")
    def omit_legacy_references(self, handler):
        fields = handler(self)
        if self.queue is None:
            fields.pop("queue", None)
        if self.source_ship is None:
            fields.pop("source_ship", None)
        return fields


class BuildShipTarget(ShipyardDesignTarget):
    quantity: int = Field(default=1, ge=1, le=1000)

    @model_validator(mode="after")
    def validate_windows_quantity(self):
        if self.queue is not None and self.quantity != 1:
            raise ValueError("A Windows ship order builds exactly one ship.")
        return self


class DefinitionActionTarget(SemanticTarget):
    definition_key: str = Field(min_length=1, max_length=160, pattern=RESOURCE_KEY_RE.pattern)


class EmpirePolicyTarget(SemanticTarget):
    policy_group_key: str = Field(min_length=1, max_length=160, pattern=RESOURCE_KEY_RE.pattern)
    policy_option_key: str = Field(min_length=1, max_length=160, pattern=RESOURCE_KEY_RE.pattern)
    policy_option_index: int | None = Field(default=None, ge=0, le=4096)

    @model_serializer(mode="wrap")
    def omit_unresolved_index(self, handler):
        fields = handler(self)
        if self.policy_option_index is None:
            fields.pop("policy_option_index", None)
        return fields


class PlanetDecisionTarget(DefinitionActionTarget):
    colony_id: int = Field(ge=0, le=0xFFFFFFFE)


class BuildColonyShipTarget(ShipyardDesignTarget):
    species_id: int = Field(ge=0, le=0xFFFFFFFE)


class DisbandFleetTarget(SemanticTarget):
    fleet_id: int = Field(ge=0, le=0xFFFFFFFE)


class MergeFleetsTarget(DisbandFleetTarget):
    other_fleet_id: int = Field(ge=0, le=0xFFFFFFFE,
                               description="Other participant; the game chooses which fleet survives.")

    @model_validator(mode="before")
    @classmethod
    def canonical_participants(cls, value):
        if (isinstance(value, dict) and type(value.get("fleet_id")) is int
                and type(value.get("other_fleet_id")) is int
                and value["fleet_id"] > value["other_fleet_id"]):
            return {**value, "fleet_id": value["other_fleet_id"], "other_fleet_id": value["fleet_id"]}
        return value

    @model_validator(mode="after")
    def distinct_fleets(self):
        if self.fleet_id == self.other_fleet_id:
            raise ValueError("Merge requires two distinct fleets.")
        return self


class ShipDesignComponent(SemanticTarget):
    slot: str = Field(min_length=1, max_length=160)
    component_id: str = Field(min_length=1, max_length=160)


class ShipDesignSection(SemanticTarget):
    template: str = Field(min_length=1, max_length=160)
    slot: str = Field(min_length=1, max_length=80)
    components: tuple[ShipDesignComponent, ...] = ()


class ShipDesignGrowthStage(SemanticTarget):
    ship_size: str = Field(min_length=1, max_length=160)
    sections: tuple[ShipDesignSection, ...] = Field(min_length=1)
    required_components: tuple[ShipDesignComponent, ...] = ()


class CreateShipDesignTarget(SemanticTarget):
    name: str = Field(min_length=1, max_length=160)
    entity: str = Field(min_length=1, max_length=160)
    graphical_culture: str = Field(min_length=1, max_length=160)
    upgrade_components_automatically: bool = False
    growth_stages: tuple[ShipDesignGrowthStage, ...] = Field(min_length=1)


class CreateFleetTemplateTarget(SemanticTarget):
    pass


class OwnedFleetTemplateTarget(SemanticTarget):
    fleet_template_id: int = Field(ge=0, lt=0xFFFFFFFF)


class SystemRestrictionTarget(SemanticTarget):
    system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    restricted: bool


class FleetTemplateShipTarget(SemanticTarget):
    fleet_template_id: int = Field(ge=0)
    design_id: int = Field(ge=0)
    quantity: int = Field(default=1, ge=1, le=1000)


class ReinforceFleetTarget(SemanticTarget):
    fleet_template_id: int = Field(ge=0)


class CreateNewFleetTarget(SemanticTarget):
    design_id: int = Field(ge=0)
    target_count: int = Field(ge=1, le=1000)


class ReinforceFleetToTargetTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    design_id: int = Field(ge=0)
    target_count: int = Field(ge=1, le=1000)


class ReturnFleetToBaseTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)


class ResearchAnomalyTarget(SemanticTarget):
    """One science fleet researching the anomaly recorded on one planet."""

    fleet_id: int = Field(ge=0)
    planet_id: int = Field(ge=0)


class ExcavateArchaeologicalSiteTarget(SemanticTarget):
    fleet_id: int = Field(ge=0)
    archaeological_site_id: int = Field(ge=0)


class StartSpecialProjectTarget(SemanticTarget):
    """One country research project, scoped by the authenticated owner and local id."""

    special_project_id: int = Field(ge=0)


class AssignSpecialProjectTarget(SemanticTarget):
    """Assign one owned fleet to one owner-local special project instance."""

    fleet_id: int = Field(ge=0)
    special_project_id: int = Field(ge=0)


class BackendVerification(FrozenContract):
    """Evidence level for one action/backend implementation pair."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    backend_id: BackendId
    verification_state: VerificationState


class ActionSpec(FrozenContract):
    """One versioned semantic action exposed by the platform."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        arbitrary_types_allowed=True,
    )

    action_type: str = Field(pattern=ACTION_TYPE_RE.pattern)
    action_version: int = Field(default=1, ge=1)
    target_model: type[SemanticTarget] = Field(exclude=True)
    risk_class: ActionRisk
    semantic_capability: str
    supported_backends: tuple[BackendId, ...]
    broker_enabled_backends: tuple[BackendId, ...] = ()
    verification_state: VerificationState
    backend_verification: tuple[BackendVerification, ...] = Field(min_length=1)
    migration_note: str | None = None

    @model_validator(mode="after")
    def validate_capability_and_backends(self) -> ActionSpec:
        expected = f"stellaris.action.{self.action_type}.v{self.action_version}"
        if self.semantic_capability != expected:
            raise ValueError(f"Semantic capability must be {expected!r}.")
        unsupported = set(self.broker_enabled_backends) - set(self.supported_backends)
        if unsupported:
            raise ValueError(
                "Broker-enabled backends must be declared as supported: "
                f"{sorted(unsupported)}"
            )
        verification_backends = tuple(
            item.backend_id for item in self.backend_verification
        )
        if len(set(verification_backends)) != len(verification_backends):
            raise ValueError("Backend verification entries must be unique.")
        if set(verification_backends) != set(self.supported_backends):
            raise ValueError(
                "Backend verification must cover every supported backend exactly."
            )
        states = {item.verification_state for item in self.backend_verification}
        if VerificationState.LIVE_VERIFIED in states:
            aggregate = VerificationState.LIVE_VERIFIED
        elif VerificationState.NATIVE_VALID in states:
            aggregate = VerificationState.NATIVE_VALID
        elif VerificationState.BUILD_VALIDATION_PENDING in states:
            aggregate = VerificationState.BUILD_VALIDATION_PENDING
        else:
            aggregate = VerificationState.PAIRED_CAPTURE
        if self.verification_state != aggregate:
            raise ValueError(
                "Action verification must equal the strongest backend evidence."
            )
        return self

    def verification_for(self, backend_id: BackendId) -> VerificationState:
        """Return evidence for one backend without conflating transports."""

        for item in self.backend_verification:
            if item.backend_id == backend_id:
                return item.verification_state
        raise KeyError(
            f"Action {self.action_type!r} does not support backend {backend_id!r}."
        )

    def validate_target(self, value: object) -> SemanticTarget:
        """Validate a target against this action's strict semantic model."""

        if isinstance(value, self.target_model):
            return value
        return self.target_model.model_validate(value)


class ActionRegistry:
    """Immutable-by-convention registry for reviewed semantic actions."""

    def __init__(self, specs: tuple[ActionSpec, ...]) -> None:
        self._specs: dict[tuple[str, int], ActionSpec] = {}
        for spec in specs:
            key = (spec.action_type, spec.action_version)
            if key in self._specs:
                raise ValueError(f"Semantic action is already registered: {key!r}")
            self._specs[key] = spec

    def get(self, action_type: str, action_version: int = 1) -> ActionSpec:
        try:
            return self._specs[(action_type, action_version)]
        except KeyError as error:
            raise KeyError(
                f"Unknown semantic action: {action_type}.v{action_version}"
            ) from error

    def all(self) -> tuple[ActionSpec, ...]:
        return tuple(self._specs[key] for key in sorted(self._specs))

    def capabilities(self) -> tuple[str, ...]:
        return tuple(spec.semantic_capability for spec in self.all())


_ALL_PROXY_BACKENDS = (BackendId.SESSION_PROXY,)
_ECONOMY_BACKENDS = (BackendId.SESSION_PROXY, BackendId.CARRIER_CLICK)
_MIGRATION_NOTE = (
    "Semantic contract is registered, but the existing Application still uses "
    "its verified legacy execution path until a save-backed resolver is migrated."
)


def _spec(
    action_type: str,
    target_model: type[SemanticTarget],
    risk_class: ActionRisk,
    verification_state: VerificationState,
    *,
    supported_backends: tuple[BackendId, ...] = _ALL_PROXY_BACKENDS,
    broker_enabled_backends: tuple[BackendId, ...] = (),
    backend_verification: tuple[tuple[BackendId, VerificationState], ...] | None = None,
    migration_note: str | None = _MIGRATION_NOTE,
) -> ActionSpec:
    verification = backend_verification or tuple(
        (backend_id, verification_state) for backend_id in supported_backends
    )
    return ActionSpec(
        action_type=action_type,
        target_model=target_model,
        risk_class=risk_class,
        semantic_capability=f"stellaris.action.{action_type}.v1",
        supported_backends=supported_backends,
        broker_enabled_backends=broker_enabled_backends,
        verification_state=verification_state,
        backend_verification=tuple(
            BackendVerification(
                backend_id=backend_id,
                verification_state=backend_state,
            )
            for backend_id, backend_state in verification
        ),
        migration_note=migration_note,
    )


SaveReference = Annotated[int, Field(ge=0, le=0xFFFFFFFE)]
HallKey = Annotated[str, Field(min_length=1, max_length=160)]


class ExpansionSystemTarget(SemanticTarget):
    fleet_id: SaveReference
    system_id: SaveReference


class IdeologyTarget(SemanticTarget):
    ideology_id: SaveReference


class SelectTenetTarget(IdeologyTarget):
    tenet_id: SaveReference


class RerollTenetsTarget(IdeologyTarget):
    tier: int = Field(ge=1, le=3)


class GalacticHallTarget(SemanticTarget):
    fleet_id: SaveReference
    planet_id: SaveReference
    structure_key: HallKey = Field(pattern=r"^galactic_halls_0_(militarist|pacifist|xenophile|xenophobe|materialist|spiritualist|authoritarian|egalitarian)$")


class GalacticHallModuleTarget(SemanticTarget):
    megastructure_id: SaveReference
    module_key: HallKey = Field(pattern=r"^galactic_hall_module_[a-z_]+$")


class ArkshipHallTarget(SemanticTarget):
    starbase_id: SaveReference
    slot_index: SaveReference
    module_key: HallKey = Field(pattern=r"^arkship_galactic_hall$")


class CulturalEnvoyConversionTarget(SemanticTarget):
    fleet_id: SaveReference
    ship_id: SaveReference
    planet_id: SaveReference


class LeaderTarget(SemanticTarget):
    leader_id: SaveReference


class EstablishSpyNetworkTarget(LeaderTarget):
    spy_network_id: SaveReference


class StartEspionageTarget(SemanticTarget):
    spy_network_id: SaveReference
    operation_type_key: Literal["operation_gather_information"] = Field(max_length=64)


class CancelEspionageTarget(SemanticTarget):
    spy_network_id: SaveReference
    operation_id: SaveReference


class EspionageAutoAcceptTarget(CancelEspionageTarget):
    enabled: bool


class LeaderFleetTarget(LeaderTarget):
    fleet_id: SaveReference


class LeaderPlanetTarget(LeaderTarget):
    planet_id: SaveReference


class LeaderCouncilTarget(LeaderTarget):
    council_position_id: SaveReference


class DiplomaticProposalTarget(SemanticTarget):
    proposal: str = Field(min_length=1, max_length=32)
    target_country_id: SaveReference

    @model_validator(mode="after")
    def supported_proposal(self):
        from .player_diplomacy_receipts import PROPOSALS

        if self.proposal not in PROPOSALS:
            raise ValueError("Unsupported diplomatic proposal.")
        return self


class FirstContactTrackingTarget(SemanticTarget):
    first_contact_id: SaveReference
    enabled: bool


class EventChainTrackingTarget(SemanticTarget):
    event_chain: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    enabled: bool


class FederationAssociationTarget(SemanticTarget):
    operation: Literal["request_association", "offer_association", "revoke_association", "end_association"] = Field(max_length=32)
    target_country_id: SaveReference
    federation_id: SaveReference


class FederationReleaseRequestTarget(SemanticTarget):
    operation: Literal["ask_to_leave_federation"]
    target_country_id: SaveReference


class WaystationPactTarget(SemanticTarget):
    operation: Literal["form_waystation_pact", "break_waystation_pact"]
    target_country_id: SaveReference


class ImperialCouncilTarget(SemanticTarget):
    operation: Literal["add_imperial_council_member", "remove_imperial_council_member"]
    target_country_id: SaveReference


class JoinImperiumTarget(SemanticTarget):
    operation: Literal["ask_to_join_galactic_empire"]
    target_country_id: SaveReference


class RevealPresenceTarget(SemanticTarget):
    operation: Literal["reveal_presence"]
    target_country_id: SaveReference


class PreFTLTradeTarget(SemanticTarget):
    operation: Literal["pre_ftl_trade", "stop_pre_ftl_trade"]
    target_country_id: SaveReference


class EnlightenmentTarget(SemanticTarget):
    operation: Literal["societal_enlightenment", "stop_societal_enlightenment",
                       "open_technological_enlightenment", "stop_open_technological_enlightenment"]
    target_country_id: SaveReference


class IdeologicalRivalryTarget(SemanticTarget):
    operation: Literal["declare_ideological_rival", "end_ideological_rivalry"] = Field(max_length=32)
    target_country_id: SaveReference


class IdeologyInvitationTarget(SemanticTarget):
    operation: Literal["invite_adopt_ideology"] = Field(max_length=32)
    target_country_id: SaveReference


class IndependenceSupportTarget(SemanticTarget):
    operation: Literal["support_independence", "break_support"] = Field(max_length=32)
    target_country_id: SaveReference


class SecretFealtyTarget(SemanticTarget):
    operation: Literal["pledge_secret_fealty", "break_secret_fealty", "propose_secret_fealty",
                       "propose_to_break_secret_fealty"] = Field(max_length=40)
    target_country_id: SaveReference


class SubjectIntegrationTarget(SemanticTarget):
    operation: Literal["integrate_subject", "cancel_subject_integration"] = Field(max_length=32)
    target_country_id: SaveReference


class OfferTradeDealTarget(SemanticTarget):
    target_country_id: SaveReference
    # 4.6.2 common/strategic_resources, tradable = yes (not market availability).
    resource: Literal["energy", "minerals", "food", "trade", "consumer_goods", "alloys",
                      "volatile_motes", "exotic_gases", "rare_crystals", "sr_living_metal",
                      "sr_zro", "sr_dark_matter"] = Field(max_length=48)
    amount: int = Field(strict=True, ge=1, lt=4294967295)
    years: int = Field(strict=True, ge=0, le=30)

    @model_validator(mode="after")
    def validate_term(self):
        if 0 < self.years < 10:
            raise ValueError("Use zero for one-time transfers or a 10–30 year term.")
        return self


class CancelTradeDealTarget(SemanticTarget):
    target_country_id: SaveReference
    deal_id: SaveReference


class DiplomaticRelationshipTarget(SemanticTarget):
    operation: Literal["insult", "declare_rivalry", "end_rivalry"] = Field(max_length=32)
    target_country_id: SaveReference


class SubjectProposalTarget(SemanticTarget):
    operation: Literal["demand_subjugation", "ask_to_become_subjugated"] = Field(max_length=32)
    target_country_id: SaveReference


class SubjectTermsTarget(SemanticTarget):
    agreement_id: SaveReference
    target_country_id: SaveReference
    subject_diplomacy: Literal["subject_can_do_diplomacy", "subject_can_do_diplomacy_but_not_vote",
                               "subject_can_not_do_diplomacy"] = Field(max_length=48)


class SubjectRelationshipTarget(SemanticTarget):
    operation: Literal["release_subject", "ask_to_be_released_subject"] = Field(max_length=32)
    target_country_id: SaveReference
    agreement_id: SaveReference


class EndDiplomaticAgreementTarget(SemanticTarget):
    agreement: Literal["research_agreement", "commercial_pact", "migration_treaty",
                       "non_aggression_pact", "defensive_pact", "guarantee_independence",
                       "embassy"] = Field(max_length=32)
    target_country_id: SaveReference


class DiplomaticLeaderTarget(LeaderTarget):
    duty: str = Field(min_length=1, max_length=32)
    destination_id: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)

    @model_validator(mode="after")
    def supported_destination(self):
        from .player_diplomacy_receipts import DUTY_LOCATIONS

        if self.duty not in DUTY_LOCATIONS or (self.destination_id is None) != (self.duty == "galactic_community"):
            raise ValueError("Unsupported or incomplete diplomatic assignment.")
        return self


class FederationInvitationTarget(SemanticTarget):
    recipient_country_id: SaveReference
    federation_type: str = Field(default="default_federation", min_length=18, max_length=18,
                                 pattern=r"^default_federation$")


class FederationJoinTarget(SemanticTarget):
    recipient_country_id: SaveReference
    federation_id: SaveReference


class FederationLeaveTarget(SemanticTarget):
    federation_id: SaveReference


class FederationKickTarget(FederationLeaveTarget):
    target_country_id: SaveReference


class FederationLawTarget(FederationLeaveTarget):
    law: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_]+$")


class GalacticProposalReference(SemanticTarget):
    kind: Literal["country", "ideology"]
    id: SaveReference


class GalacticProposalTarget(SemanticTarget):
    definition: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_]+$")
    target: GalacticProposalReference | None = None


from .ship_design_targets_t378 import (
    DeleteShipDesignTarget as _DeleteShipDesignTarget,
    ConfigureAutoShipDesignTarget as _ConfigureAutoShipDesignTarget,
    SetShipDesignUpgradeTarget as _SetShipDesignUpgradeTarget,
)


class DeleteShipDesignTarget(_DeleteShipDesignTarget, SemanticTarget):
    pass


class ConfigureAutoShipDesignTarget(_ConfigureAutoShipDesignTarget, SemanticTarget):
    pass


class SetShipDesignUpgradeTarget(_SetShipDesignUpgradeTarget, SemanticTarget):
    pass


from .construction_targets_t378 import target_models as _construction_target_models
globals().update({model.__name__: model
                  for action, model in _construction_target_models(SemanticTarget).items()
                  if action != "replace_building"})


def _pending_native(action_type, target_model, risk_class=ActionRisk.STATE_CHANGE):
    return _spec(action_type, target_model, risk_class, VerificationState.BUILD_VALIDATION_PENDING,
                 supported_backends=(BackendId.NATIVE_RUNTIME,), migration_note="Awaiting Native evidence and edition support.")


from .artifact_targets_t378 import (
    ActivateRelicTarget as _ActivateRelicTarget,
    ArtifactActionTarget as _ArtifactActionTarget,
    ActivateAstralActionTarget as _ActivateAstralActionTarget,
    ActivateAccordTarget as _ActivateAccordTarget,
)
class ActivateRelicTarget(_ActivateRelicTarget, SemanticTarget): pass
class ArtifactActionTarget(_ArtifactActionTarget, SemanticTarget): pass
class ActivateAstralActionTarget(_ActivateAstralActionTarget, SemanticTarget): pass
class ActivateAccordTarget(_ActivateAccordTarget, SemanticTarget): pass

from .science_next_targets_t378 import (
    UnlockExhibitTarget as _UnlockExhibitTarget,
    ToggleExhibitTarget as _ToggleExhibitTarget,
    SellSpecimenTarget as _SellSpecimenTarget,
    StoreSpecimenTarget as _StoreSpecimenTarget,
    DisplaySpecimenTarget as _DisplaySpecimenTarget,
)
class UnlockExhibitTarget(_UnlockExhibitTarget, SemanticTarget): pass
class ToggleExhibitTarget(_ToggleExhibitTarget, SemanticTarget): pass
class SellSpecimenTarget(_SellSpecimenTarget, SemanticTarget): pass
class StoreSpecimenTarget(_StoreSpecimenTarget, SemanticTarget): pass
class DisplaySpecimenTarget(_DisplaySpecimenTarget, SemanticTarget): pass


from .council_governance_t378_targets import (
    UnlockCouncilPositionTargetT378 as _UnlockCouncil378,
    AddCouncilPositionTargetT378 as _AddCouncil378,
    SelectLeaderTraitTargetT378 as _TraitCouncil378,
)

class UnlockCouncilPositionTargetT378(_UnlockCouncil378, SemanticTarget): pass
class AddCouncilPositionTargetT378(_AddCouncil378, SemanticTarget): pass
class SelectLeaderTraitTargetT378(_TraitCouncil378, SemanticTarget): pass


from .species_templates_t378_targets import DeleteSpeciesTemplateTargetT378 as _DeleteTemplate378
from .species_templates_t378_copy_targets import (
    CreateSpeciesTemplateCopyTargetT378 as _CreateTemplate378,
    UpdateSpeciesTemplateCopyTargetT378 as _UpdateTemplate378,
)
from .species_scope_t378_targets import (
    ApplySpeciesTemplateTargetT378 as _ApplyTemplate378,
    CreateAndApplySpeciesTemplateTargetT378 as _InlineTemplate378,
    SpeciesColonyScopeTargetT378 as _UpliftTemplate378,
)
class DeleteSpeciesTemplateTargetT378(_DeleteTemplate378, SemanticTarget): pass
class CreateSpeciesTemplateCopyTargetT378(_CreateTemplate378, SemanticTarget): pass
class UpdateSpeciesTemplateCopyTargetT378(_UpdateTemplate378, SemanticTarget): pass
class ApplySpeciesTemplateTargetT378(_ApplyTemplate378, SemanticTarget): pass
class CreateAndApplySpeciesTemplateTargetT378(_InlineTemplate378, SemanticTarget): pass
class UpliftSpeciesTargetT378(_UpliftTemplate378, SemanticTarget): pass


from .empire_governance_t378_targets import AgendaTargetT378 as _Agenda378, AscendColonyTargetT378 as _Ascend378, SituationApproachTargetT378 as _Situation378
class SelectCouncilAgendaTargetT378(_Agenda378, SemanticTarget): pass
class LaunchCouncilAgendaTargetT378(_Agenda378, SemanticTarget): pass
class EarlyLaunchCouncilAgendaTargetT378(_Agenda378, SemanticTarget): pass
class AscendColonyTargetT378(_Ascend378, SemanticTarget): pass
class SituationApproachTargetT378(_Situation378, SemanticTarget): pass

from .fleet_manager_t378_targets import (
    SetHomeBaseTarget as _HomeBaseT378, CreateNewFleetTarget as _FleetFromShipT378,
    TransferShipsTarget as _TransferShipsT378, DisbandFleetTarget as _DisbandFleetT378,
    TemplateTarget as _TemplateT378,
)
from .fleet_composition_t378_targets import (
    QuantityTarget as _TemplateQuantityT378, RetrofitTemplateTarget as _RetrofitTemplateT378,
    UpgradeDefensePlatformsTarget as _PlatformsT378,
)
class SetHomeBaseTargetT378(_HomeBaseT378, SemanticTarget): pass
class CreateFleetFromShipTargetT378(_FleetFromShipT378, SemanticTarget): pass
class TransferShipsTargetT378(_TransferShipsT378, SemanticTarget): pass
class DisbandFleetTargetT378(_DisbandFleetT378, SemanticTarget): pass
class FleetManagerTemplateTargetT378(_TemplateT378, SemanticTarget): pass
class FleetTemplateQuantityTargetT378(_TemplateQuantityT378, SemanticTarget): pass
class RetrofitTemplateTargetT378(_RetrofitTemplateT378, SemanticTarget): pass
class UpgradeDefensePlatformsTargetT378(_PlatformsT378, SemanticTarget): pass

from .megastructure_targets_t378 import (
    BuildMegastructureTarget as _BuildMegastructureTarget,
    UpgradeMegastructureTarget as _UpgradeMegastructureTarget,
    DismantleMegastructureTarget as _DismantleMegastructureTarget,
    AbortDismantleMegastructureTarget as _AbortDismantleMegastructureTarget,
    BuildMegastructureModuleTarget as _BuildMegastructureModuleTarget,
    DismantleMegastructureModuleTarget as _DismantleMegastructureModuleTarget,
    OverclockMegastructureTarget as _OverclockMegastructureTarget,
    TerraformFleetTarget as _TerraformFleetTarget,
)

class BuildMegastructureTarget(_BuildMegastructureTarget, SemanticTarget): pass
class UpgradeMegastructureTarget(_UpgradeMegastructureTarget, SemanticTarget): pass
class DismantleMegastructureTarget(_DismantleMegastructureTarget, SemanticTarget): pass
class AbortDismantleMegastructureTarget(_AbortDismantleMegastructureTarget, SemanticTarget): pass
class BuildMegastructureModuleTarget(_BuildMegastructureModuleTarget, SemanticTarget): pass
class DismantleMegastructureModuleTarget(_DismantleMegastructureModuleTarget, SemanticTarget): pass
class OverclockMegastructureTarget(_OverclockMegastructureTarget, SemanticTarget): pass
class TerraformFleetTarget(_TerraformFleetTarget, SemanticTarget): pass


from .science_targets_t378 import (
    AutoResearchTarget as _AutoResearchTarget,
    CancelSpecialProjectTarget as _CancelSpecialProjectTarget,
    LeaveArchaeologicalSiteTarget as _LeaveArchaeologicalSiteTarget,
    ConfigureAutoBuyTarget as _ConfigureAutoBuyTarget,
    ConfigureAutoCullingTarget as _ConfigureAutoCullingTarget,
)
class AutoResearchTarget(_AutoResearchTarget, SemanticTarget): pass
class CancelSpecialProjectTarget(_CancelSpecialProjectTarget, SemanticTarget): pass
class LeaveArchaeologicalSiteTarget(_LeaveArchaeologicalSiteTarget, SemanticTarget): pass
class ConfigureAutoBuyTarget(_ConfigureAutoBuyTarget, SemanticTarget): pass
class ConfigureAutoCullingTarget(_ConfigureAutoCullingTarget, SemanticTarget): pass


from .species_targets_t378 import (
    SetSpeciesRightsTargetT378 as _SetSpeciesRightsTargetT378,
    SetDefaultSpeciesRightsTargetT378 as _SetDefaultSpeciesRightsTargetT378,
    SpeciesTargetT378 as _SpeciesTargetT378,
    AiRobotSettingsTargetT378 as _AiRobotSettingsTargetT378,
)
class SetSpeciesRightsTargetT378(_SetSpeciesRightsTargetT378, SemanticTarget): pass
class SetDefaultSpeciesRightsTargetT378(_SetDefaultSpeciesRightsTargetT378, SemanticTarget): pass
class ResetSpeciesRightsTargetT378(_SpeciesTargetT378, SemanticTarget): pass
class SetDefaultSpeciesTargetT378(_SpeciesTargetT378, SemanticTarget): pass
class AiRobotSettingsTargetT378(_AiRobotSettingsTargetT378, SemanticTarget): pass


from .governance_local_t378_targets import target_models as _governance_local_models
globals().update({model.__name__: model for model in _governance_local_models(SemanticTarget).values()})

from .identity_actions_t378_targets import target_models as _identity_models
globals().update({model.__name__: model for model in _identity_models(SemanticTarget).values()})

from .ship_design_integration_t378_targets import (
    CreateDesignValueTargetT378 as _CreateDesignValueTargetT378,
    UpdateDesignValueTargetT378 as _UpdateDesignValueTargetT378,
)


class CreateDesignValueTargetT378(_CreateDesignValueTargetT378, SemanticTarget):
    pass


class UpdateDesignValueTargetT378(_UpdateDesignValueTargetT378, SemanticTarget):
    pass


from .product_actions import PRODUCT_ACTIONS


def _described_action_spec(action, row):
    """Keep historical wire evidence distinct from the new Native slice."""
    if not row.historical_backend_verification:
        return _pending_native(action, globals()[row.semantic_model], ActionRisk(row.declared_risk))
    evidence = (
        (BackendId.NATIVE_RUNTIME, VerificationState.BUILD_VALIDATION_PENDING),
        *((BackendId(backend), VerificationState(state))
          for backend, state in row.historical_backend_verification),
    )
    # Historical transport evidence does not enable any Broker backend.
    strongest = next(state for state in (
        VerificationState.LIVE_VERIFIED, VerificationState.NATIVE_VALID,
        VerificationState.BUILD_VALIDATION_PENDING, VerificationState.PAIRED_CAPTURE,
    ) if any(value == state for _, value in evidence))
    return _spec(action, globals()[row.semantic_model], ActionRisk(row.declared_risk),
                 strongest, supported_backends=tuple(backend for backend, _ in evidence),
                 backend_verification=evidence,
                 migration_note="Historical transport evidence retained; Native qualification remains build-specific.")


from .army_management_t378_targets import (
    EmbarkArmiesTargetT378 as _ArmyManagement0,
    DisbandArmyTargetT378 as _ArmyManagement1,
    TogglePlanetArmyDeployTargetT378 as _ArmyManagement2,
    ToggleColonyArmyBuilderTargetT378 as _ArmyManagement3,
    ToggleFleetRallyTroopsTargetT378 as _ArmyManagement4,
)
class EmbarkArmiesTargetT378(_ArmyManagement0, SemanticTarget): pass
class DisbandArmyTargetT378(_ArmyManagement1, SemanticTarget): pass
class TogglePlanetArmyDeployTargetT378(_ArmyManagement2, SemanticTarget): pass
class ToggleColonyArmyBuilderTargetT378(_ArmyManagement3, SemanticTarget): pass
class ToggleFleetRallyTroopsTargetT378(_ArmyManagement4, SemanticTarget): pass


from .ideology_actions_t378_targets import (
    AdoptIdeologyTargetT378 as _IdeologyActions0,
    AbandonIdeologyTargetT378 as _IdeologyActions1,
    SelectIdeologyTenetTargetT378 as _IdeologyActions2,
    RerollIdeologyTenetsTargetT378 as _IdeologyActions3,
    CancelIdeologyActionTargetT378 as _IdeologyActions4,
    RenameIdeologyTargetT378 as _IdeologyActions5,
)
class AdoptIdeologyTargetT378(_IdeologyActions0, SemanticTarget): pass
class AbandonIdeologyTargetT378(_IdeologyActions1, SemanticTarget): pass
class SelectIdeologyTenetTargetT378(_IdeologyActions2, SemanticTarget): pass
class RerollIdeologyTenetsTargetT378(_IdeologyActions3, SemanticTarget): pass
class CancelIdeologyActionTargetT378(_IdeologyActions4, SemanticTarget): pass
class RenameIdeologyTargetT378(_IdeologyActions5, SemanticTarget): pass


from .empire_remainder_t378_targets import (
    SetAutopickLeaderTraitsTargetT378 as _EmpireRemainder0,
    EmergencyElectionTargetT378 as _EmpireRemainder1,
    ElectRulerTargetT378 as _EmpireRemainder2,
    SupportElectionCandidateTargetT378 as _EmpireRemainder3,
    FactionActionTargetT378 as _EmpireRemainder4,
    ChangeCivicsTargetT378 as _EmpireRemainder5,
    HireAndAssignLeaderTargetT378 as _EmpireRemainder6,
)
class SetAutopickLeaderTraitsTargetT378(_EmpireRemainder0, SemanticTarget): pass
class EmergencyElectionTargetT378(_EmpireRemainder1, SemanticTarget): pass
class ElectRulerTargetT378(_EmpireRemainder2, SemanticTarget): pass
class SupportElectionCandidateTargetT378(_EmpireRemainder3, SemanticTarget): pass
class FactionActionTargetT378(_EmpireRemainder4, SemanticTarget): pass
class ChangeCivicsTargetT378(_EmpireRemainder5, SemanticTarget): pass
class HireAndAssignLeaderTargetT378(_EmpireRemainder6, SemanticTarget): pass


from .navigation_actions_t378_targets import target_models as _navigation378_models
globals().update({m.__name__: m for m in _navigation378_models(SemanticTarget).values()})

from .player_parameter_branches_t378 import (
    PlayerParameterBranchesTargetT378 as _PlanetBranchTargetT378,
    PlayerParameterObservationTargetT378 as _ObservationBranchTargetT378,
)
class PlayerParameterBranchesTargetT378(_PlanetBranchTargetT378, SemanticTarget):
    pass
class PlayerParameterObservationTargetT378(_ObservationBranchTargetT378, SemanticTarget):
    pass

from .player_parameter_branches_t378_jobs import PlayerParameterFavoriteTargetT378 as _FavoriteBranchTargetT378
class PlayerParameterFavoriteTargetT378(_FavoriteBranchTargetT378, SemanticTarget):
    pass

from .monthly_trade_t378 import MonthlyTradeTargetT378 as _MonthlyTargetT378
class MonthlyTradeTargetT378(_MonthlyTargetT378, SemanticTarget):
    pass

BUILTIN_ACTION_SPECS: tuple[ActionSpec, ...] = (
    *(_described_action_spec(action, row)
      for action, row in PRODUCT_ACTIONS.items() if row.semantic_model),
    _spec(
        "create_new_fleet",
        CreateNewFleetTarget,
        ActionRisk.STATE_CHANGE_REQUIRES_FRESH_SAVE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _pending_native("build_galactic_hall", GalacticHallTarget),
    _pending_native("build_galactic_hall_module", GalacticHallModuleTarget),
    _pending_native("build_arkship_galactic_hall", ArkshipHallTarget),
    _pending_native("order_cultural_envoy_conversion", CulturalEnvoyConversionTarget),
    _pending_native("enable_edict", DefinitionActionTarget),
    _pending_native("set_empire_policy", EmpirePolicyTarget),
    _pending_native("activate_tradition", DefinitionActionTarget, ActionRisk.IRREVERSIBLE_STATE_CHANGE),
    _pending_native("enact_planet_decision", PlanetDecisionTarget),
    _pending_native("build_colony_ship", BuildColonyShipTarget),
    _pending_native("merge_fleets", MergeFleetsTarget),
    _spec(
        "build_building",
        BuildBuildingTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=_ECONOMY_BACKENDS,
    ),
    _spec(
        "upgrade_building",
        UpgradeBuildingTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=_ECONOMY_BACKENDS,
    ),
    _spec(
        "replace_building",
        ReplaceBuildingTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=_ECONOMY_BACKENDS,
    ),
    _spec(
        "build_district",
        BuildDistrictTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=_ECONOMY_BACKENDS,
    ),
    _spec(
        "build_zone",
        BuildZoneTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=_ECONOMY_BACKENDS,
    ),
    _spec(
        "move_fleet",
        MoveFleetTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.SESSION_PROXY, BackendId.NATIVE_RUNTIME),
        broker_enabled_backends=(
            BackendId.SESSION_PROXY,
            BackendId.NATIVE_RUNTIME,
        ),
        backend_verification=(
            (BackendId.SESSION_PROXY, VerificationState.LIVE_VERIFIED),
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "attack_fleet",
        AttackFleetTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.SESSION_PROXY, BackendId.NATIVE_RUNTIME),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=(
            (BackendId.SESSION_PROXY, VerificationState.PAIRED_CAPTURE),
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=(
            "The native runtime path is live verified. The fleet Application "
            "still uses its existing path until its candidate resolver is "
            "migrated to the Broker."
        ),
    ),
    _spec(
        "set_orbital_bombardment_stance",
        BombardmentStanceTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
    ),
    _spec(
        "repair_fleet",
        RepairFleetTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "upgrade_fleet",
        UpgradeFleetTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "configure_ship_automation",
        ConfigureShipAutomationTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "build_starbase",
        BuildStarbaseTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "order_colony_ship_and_colonize",
        OrderColonyShipTarget,
        ActionRisk.STATE_CHANGE_REQUIRES_FRESH_SAVE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "colonize_with_existing_ship",
        ColonizeWithExistingShipTarget,
        ActionRisk.STATE_CHANGE_REQUIRES_FRESH_SAVE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "upgrade_starbase",
        UpgradeStarbaseTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "set_starbase_module",
        SetStarbaseComponentTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "set_starbase_building",
        SetStarbaseComponentTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "start_research",
        ResearchTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
        broker_enabled_backends=(BackendId.SESSION_PROXY,),
        migration_note=None,
    ),
    _spec(
        "stop_research",
        ResearchTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.SESSION_PROXY, BackendId.NATIVE_RUNTIME),
        broker_enabled_backends=(
            BackendId.SESSION_PROXY,
            BackendId.NATIVE_RUNTIME,
        ),
        backend_verification=(
            (BackendId.SESSION_PROXY, VerificationState.PAIRED_CAPTURE),
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "market_buy_resource",
        MarketTradeTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=(
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "market_sell_resource",
        MarketTradeTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=(
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "cast_galactic_vote", GalacticVoteTarget, ActionRisk.STATE_CHANGE,
        VerificationState.NATIVE_VALID, supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=((BackendId.NATIVE_RUNTIME, VerificationState.NATIVE_VALID),),
        migration_note="Managed empires in qualified Windows test instances only.",
    ),
    _spec(
        "set_galactic_proposal_stance", GalacticVoteTarget, ActionRisk.STATE_CHANGE,
        VerificationState.NATIVE_VALID, supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=((BackendId.NATIVE_RUNTIME, VerificationState.NATIVE_VALID),),
        migration_note="Current player-owned stance on an exact queued resolution; requires build qualification.",
    ),
    _spec(
        "withdraw_galactic_proposal", GalacticResolutionTarget, ActionRisk.STATE_CHANGE,
        VerificationState.NATIVE_VALID, supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=((BackendId.NATIVE_RUNTIME, VerificationState.NATIVE_VALID),),
        migration_note="Withdraw one currently queued resolution owned by the bound player.",
    ),
    _spec(
        "select_event_option",
        SelectEventOptionTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=(
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "respond_to_diplomatic_action",
        RespondDiplomaticActionTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=(
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "vote_on_diplomatic_action",
        VoteDiplomaticActionTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.LIVE_VERIFIED,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        broker_enabled_backends=(BackendId.NATIVE_RUNTIME,),
        backend_verification=(
            (BackendId.NATIVE_RUNTIME, VerificationState.LIVE_VERIFIED),
        ),
        migration_note=None,
    ),
    _spec(
        "build_ship",
        BuildShipTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "create_ship_design",
        CreateShipDesignTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "create_fleet_template",
        CreateFleetTemplateTarget,
        ActionRisk.STATE_CHANGE_REQUIRES_FRESH_SAVE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "copy_fleet_template",
        OwnedFleetTemplateTarget,
        ActionRisk.STATE_CHANGE_REQUIRES_FRESH_SAVE,
        VerificationState.BUILD_VALIDATION_PENDING,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        migration_note="Empty, currently owned templates only; activation requires exact-build native evidence.",
    ),
    _spec(
        "destroy_fleet_template",
        OwnedFleetTemplateTarget,
        ActionRisk.DESTRUCTIVE_STATE_CHANGE,
        VerificationState.BUILD_VALIDATION_PENDING,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        migration_note="Empty, currently owned templates only; logical retirement is not physical deallocation.",
    ),
    _spec(
        "set_system_restriction",
        SystemRestrictionTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.BUILD_VALIDATION_PENDING,
        supported_backends=(BackendId.NATIVE_RUNTIME,),
        migration_note="Current native system references and explicit desired membership; not a blind toggle.",
    ),
    _spec(
        "reinforce_selected_fleet",
        ReinforceFleetTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "reinforce_fleet_to_target",
        ReinforceFleetToTargetTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "return_fleet_to_base",
        ReturnFleetToBaseTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.PAIRED_CAPTURE,
    ),
    _spec(
        "research_anomaly",
        ResearchAnomalyTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.BUILD_VALIDATION_PENDING,
    ),
    _spec(
        "excavate_archaeological_site",
        ExcavateArchaeologicalSiteTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.BUILD_VALIDATION_PENDING,
    ),
    _spec(
        "start_special_project",
        StartSpecialProjectTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.BUILD_VALIDATION_PENDING,
    ),
    _spec(
        "assign_special_project",
        AssignSpecialProjectTarget,
        ActionRisk.STATE_CHANGE,
        VerificationState.BUILD_VALIDATION_PENDING,
    ),
)


_BUILTIN_ACTION_REGISTRY = ActionRegistry(BUILTIN_ACTION_SPECS)


def builtin_action_registry() -> ActionRegistry:
    """Return the reviewed built-in semantic action registry."""

    return _BUILTIN_ACTION_REGISTRY
