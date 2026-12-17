"""One product description per action; authority remains in Edition, Broker and Native.

Hooks are lazy Python entry points so a vertical slice can supply domain logic
without changing the shared execution machinery. A description never grants
permission or establishes evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module

WINDOWS_460 = "sha256:6b23d65a93d2a96b1544fed649d1f383a23e84dbe31082ee25897ab4cef0971c"
WINDOWS_461 = "sha256:9b78ebc26d2a11e08a9d19bd158cae23e3b01797eb96505c775311f375948c8f"
WINDOWS_462 = "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
WINDOWS_PLAYER_BUILDS = (WINDOWS_460, WINDOWS_461, WINDOWS_462)
QUEUED_GALACTIC_STANCE = "set_galactic_proposal_stance"
WITHDRAW_GALACTIC_PROPOSAL = "withdraw_galactic_proposal"
QUEUED_GALACTIC_COMMAND_CLASSES = {
    "support_proposed_resolution_command": "CSupportProposedResolutionCommand",
    "oppose_proposed_resolution_command": "COpposeProposedResolutionCommand",
    "remove_support_for_proposed_resolution_command": "",
}
PREFIX = "iag.stellaris.execution."


def hook(entry):
    module, name = entry.split(":")
    return getattr(import_module(module), name)


@dataclass(frozen=True)
class ProductAction:
    action_type: str
    role: str
    command: str
    name_zh: str
    name_en: str
    description_zh: str
    description_en: str
    native_class: str = ""
    # Legacy public entry names can differ from the actual recovered command.
    native_commands: tuple[str, ...] = ()
    route: str = "windows_department"
    candidate_source: str = PREFIX + "product_hooks:saved_candidates"
    parameters: str = PREFIX + "department_actions:department_parameters"
    binding_builder: str = PREFIX + "product_hooks:breadth_bindings"
    quote: str = PREFIX + "windows_department:query"
    inspection_tool: str = "inspect_native_instances"
    inspection_arguments: str = PREFIX + "product_hooks:exact_quote_arguments"
    runtime_entry: str = PREFIX + "windows_department:execute"
    effect_reader: str = PREFIX + "department_save_effects:read_department_effect"
    effect_basis: str = PREFIX + "product_hooks:department_basis"
    postcondition_contract: str = "state_delta"
    actor_field: str = "country"
    scope_suffix: bool = False
    optional_parameters: tuple[str, ...] = ()
    presets: tuple[str, ...] = ("all",)
    builds: tuple[str, ...] = WINDOWS_PLAYER_BUILDS
    authorization_group: str | None = None
    category_catalog: str | None = None
    semantic_family: str | None = None
    semantic_model: str | None = None
    semantic_candidate_filters: bool = False
    declared_risk: str = "state_change"
    historical_backend_verification: tuple[tuple[str, str], ...] = ()
    operation: str | None = None
    leader_class: str | None = None
    station_class: str | None = None
    default_enabled: bool = False
    actor_dependencies: tuple[str, ...] = ()
    managed_migrated: bool = True
    managed_capability_group: str | None = None
    native_parameter_map: tuple[tuple[str, str], ...] = ()
    # The S-1 evidence grade applies only to a matching game build. It cannot grant.
    desktop_evidence: str = "qualification_pending"
    desktop_evidence_builds: tuple[str, ...] = (WINDOWS_460,)
    desktop_quote_totals_pending: bool = False
    desktop_price_evidence_pending: bool = False
    desktop_quote_verified_builds: tuple[str, ...] = (WINDOWS_460,)
    native_resource_quote: bool = False
    desktop_baseline_allowed: bool = False
    desktop_hide_until_supported: bool = False
    desktop_picker_field: str | None = None

    def desktop_qualification_for(self, build_id):
        if build_id not in self.builds:
            return "adapter_unsupported"
        return self.desktop_evidence if build_id in self.desktop_evidence_builds else "qualification_pending"

    def quote_totals_pending_for(self, build_id):
        return build_id in self.builds and (
            self.desktop_quote_totals_pending
            or (self.native_resource_quote and build_id not in self.desktop_quote_verified_builds)
        )

    @property
    def application(self):
        if self.route == "windows_player_events":
            return "event_choices"
        return {"economy": "economy_governance", "military": "fleet_operations",
                "diplomacy": "etc"}[self.role]

    @property
    def spec(self):
        from .action_registry import builtin_action_registry
        return builtin_action_registry().get(self.action_type)

    @property
    def parameter_schema(self):
        return self.spec.target_model.model_json_schema()

    @property
    def risk_class(self):
        return self.spec.risk_class.value

    @property
    def name_key(self):
        return "actions." + self.action_type + ".name"

    @property
    def description_key(self):
        return "actions." + self.action_type + ".description"

    def read_effect(self, target, owner, save, posted):
        reader = hook(self.effect_reader)
        if self.route == "legacy":
            return reader(target, owner, save, posted)
        return reader(self.action_type, target, owner, save, posted)


# Existing semantic ActionSpec remains the single parameter/risk definition.
# Legacy rows describe the published contracts without replacing their specialized
# research/build/navigation quote, capture or identity implementations.
def _family(action, name_zh, name_en, model, enabled, picker_field=None):
    resolution = action == "propose_galactic_resolution"
    return ProductAction(action, "diplomacy",
                         "propose_resolution_command" if resolution else "diplo_action_propose_command",
                         name_zh, name_en, name_zh, name_en + " with an exact current Native quote.",
                         native_class="CProposeResolutionCommand" if resolution else "CDiploActionProposeCommand",
                         semantic_model=model, binding_builder=PREFIX+"diplomacy_families:bindings",
                         candidate_source=PREFIX+"diplomacy_families:candidates",
                         effect_basis=PREFIX+"diplomacy_families:effect_basis",
                         effect_reader=PREFIX+"diplomacy_families:read_effect",
                         parameters=PREFIX+("diplomacy_families:resolution_parameters" if resolution
                                            else "department_actions:department_parameters"),
                         actor_field="diplomacy_variant" if resolution else "diplomatic_proposal",
                         builds=(WINDOWS_462,) if enabled else (), presets=(), scope_suffix=True,
                         desktop_hide_until_supported=True, desktop_quote_totals_pending=resolution,
                         desktop_picker_field=picker_field,
                         native_resource_quote=resolution,
                         semantic_candidate_filters=True,
                         actor_dependencies=("exact player, saved membership and current native eligibility",))


def _senate_action(action, command, cls, zh, en):
    borrow = action == "borrow_galactic_diplomatic_weight"
    end = action == "end_senate_session"
    return ProductAction(
        action, "diplomacy", command, zh, en,
        "在会场当前议案上消耗指定国家的人情以借用外交权重。" if borrow else
        "提前结束当前议案的表决，其他国家将不能再修改投票。" if end else zh + "，从当前排队议案中选择。",
        "Call in favors from the selected empire on the current floor resolution." if borrow else
        "Close the current vote early. Other empires can no longer change their votes." if end else en + " from the current proposal queue.",
        native_class=cls, semantic_model="BorrowDiplomaticWeightTarget" if borrow else "GalacticResolutionTarget",
        binding_builder=PREFIX + "senate_actions:bindings",
        candidate_source=PREFIX + "senate_actions:candidates",
        effect_basis=PREFIX + "senate_actions:effect_basis",
        effect_reader=PREFIX + "senate_actions:read_effect",
        actor_field="diplomacy_variant", builds=(WINDOWS_462,), presets=(), scope_suffix=True,
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        native_resource_quote=True, declared_risk="destructive_state_change",
        actor_dependencies=(("current senate floor, voting parties and available favors" if borrow else
                             "current floor resolution and presiding empire" if end else
                             "current community member and exact queued proposal, native council powers"),),
    )


def _situation_log_action(action, zh, en):
    return ProductAction(
        action, "diplomacy", action + "_command", zh, en, zh + "或取消该设置。",
        en + " or turn the setting off for the selected entry.",
        semantic_model="FirstContactTrackingTarget" if action.endswith("first_contact") else "EventChainTrackingTarget",
        binding_builder=PREFIX + "situation_log:bindings",
        candidate_source=PREFIX + "situation_log:candidates",
        effect_basis=PREFIX + "situation_log:effect_basis",
        effect_reader=PREFIX + "situation_log:read_effect",
        actor_field="diplomacy_variant", builds=(WINDOWS_462,), presets=(), scope_suffix=True,
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        actor_dependencies=("active situation-log entry belonging to the current player",),
    )


PRODUCT_ACTIONS = {
    **{action: ProductAction(
        action, "diplomacy", command, zh, en, zh + "，对象限定为本国的间谍网。",
        en + " on a spy network belonging to the current empire.",
        native_class=cls, semantic_model=model,
        candidate_source=PREFIX+"player_espionage:candidates",
        binding_builder=PREFIX+"player_espionage:bindings",
        effect_basis=PREFIX+"player_espionage:effect_basis",
        effect_reader=PREFIX+"player_espionage:read_effect",
        actor_field="object_country.leader" if action == "establish_spy_network" else "diplomacy_variant",
        builds=(WINDOWS_462,), presets=(), scope_suffix=True, semantic_candidate_filters=True,
        native_resource_quote=action == "gather_spy_network_information", desktop_hide_until_supported=True,
        actor_dependencies=({
            "establish_spy_network": "actor-owned envoy, contacted target country and current network assignment",
            "gather_spy_network_information": "actor-owned spy network, target country, current infiltration and operation",
            "cancel_spy_network_operation": "actor-owned spy network and its exact active operation",
            "set_espionage_operation_auto_accept": "actor-owned spy network, exact active operation and current auto-accept setting",
        }[action], "managed scope not migrated"),
        managed_migrated=True,
    ) for action, command, cls, model, zh, en in (
        ("establish_spy_network", "assign_leader_command", "CAssignLeaderCommand",
         "EstablishSpyNetworkTarget", "派遣特使建立间谍网", "Assign an envoy to establish a spy network"),
        ("gather_spy_network_information", "create_espionage_operation_command", "CCreateEspionageOperationCommand",
         "StartEspionageTarget", "发起情报搜集行动", "Start a gather information operation"),
        ("cancel_spy_network_operation", "destroy_espionage_operation_command", "CDestroyEspionageOperationCommand",
         "CancelEspionageTarget", "取消谍报行动", "Cancel an espionage operation"),
        ("set_espionage_operation_auto_accept", "set_espionage_operation_auto_accept_event_command",
         "CSetEspionageOperationAutoAcceptEventCommand", "EspionageAutoAcceptTarget",
         "切换谍报行动事件自动接受", "Toggle automatic acceptance of operation events"),
    )},
    **{action: ProductAction(
        action, "diplomacy", command, zh, en, zh + "；由原版当前规则校验。",
        en + " using the exact current war and native rules.",
        semantic_model=model, native_class=cls,
        candidate_source=PREFIX+"war_diplomacy:candidates",
        binding_builder=PREFIX+"war_diplomacy:bindings",
        effect_basis=PREFIX+"war_diplomacy:effect_basis",
        effect_reader=PREFIX+"war_diplomacy:read_effect",
        actor_field="diplomacy_variant" if action == "set_defender_war_goal" else "diplomatic_proposal",
        builds=(WINDOWS_462,), presets=(), scope_suffix=True,
        declared_risk="irreversible_state_change", desktop_hide_until_supported=True,
        actor_dependencies=({
            "declare_war": "actor, distinct target country, selected war goal and current Native declaration eligibility",
            "set_defender_war_goal": "actor membership among the exact war's defenders and selected war goal",
            "offer_status_quo_peace": "actor and target on opposing sides of the exact current war; status-quo offer eligibility",
            "offer_surrender": "actor and target on opposing sides of the exact current war; surrender offer eligibility",
            "offer_force_demands": "actor and target on opposing sides of the exact current war; force-demands offer eligibility",
        }[action], "managed scope not migrated"),
        managed_migrated=True,
    ) for action, command, cls, model, zh, en in (
        ("declare_war", "diplo_action_propose_command", "CDiploActionProposeCommand",
         "DeclareWarTarget", "宣战并选择战争目标", "Declare war with a chosen goal"),
        ("set_defender_war_goal", "diplo_action_set_defender_war_goal_command", "CDiploActionSetDefenderWarGoalCommand",
         "DefenderWarGoalTarget", "选择防守方战争目标", "Choose defender war goal"),
        ("offer_status_quo_peace", "diplo_action_propose_command", "CDiploActionProposeCommand",
         "PeaceOfferTarget", "提出现状和平", "Offer status quo peace"),
        ("offer_surrender", "diplo_action_propose_command", "CDiploActionProposeCommand",
         "PeaceOfferTarget", "提议投降", "Offer surrender"),
        ("offer_force_demands", "diplo_action_propose_command", "CDiploActionProposeCommand",
         "PeaceOfferTarget", "要求实现战争目标", "Demand surrender"),
    )},
    "track_first_contact": _situation_log_action("track_first_contact", "追踪首次接触", "Track a first contact"),
    "pin_first_contact": _situation_log_action("pin_first_contact", "置顶首次接触", "Pin a first contact"),
    "track_event_chain": _situation_log_action("track_event_chain", "追踪事件链", "Track an event chain"),
    "pin_event_chain": _situation_log_action("pin_event_chain", "置顶事件链", "Pin an event chain"),
    **{action: ProductAction(
        action, "diplomacy", command, zh, en,
        zh + "；由原版校验并读取当前费用。", en + " using current engine rules and resource costs.",
        native_class=cls, semantic_model="SystemClaimTarget",
        candidate_source=PREFIX+"system_claims:candidates",
        binding_builder=PREFIX+"system_claims:bindings",
        effect_basis=PREFIX+"system_claims:effect_basis",
        effect_reader=PREFIX+"system_claims:read_effect",
        actor_field="diplomacy_variant", builds=(WINDOWS_462,), presets=(), scope_suffix=True,
        native_resource_quote=True, desktop_hide_until_supported=True,
        actor_dependencies=({
            "add_system_claim": "actor's current claim level on the exact system, requested claim delta and current Native cost",
            "remove_system_claim": "actor's existing claim level on the exact system and requested claim reduction",
        }[action], "managed scope not migrated"),
        managed_migrated=True,
    ) for action, command, cls, zh, en in (
        ("add_system_claim", "add_system_claim_command", "CAddSystemClaimCommand", "增加星系宣称", "Add system claims"),
        ("remove_system_claim", "remove_system_claim_command", "CRemoveSystemClaimCommand", "撤销星系宣称", "Remove system claims"),
    )},
    "prioritize_job": ProductAction(
        "prioritize_job", "economy", "set_favorite_job_command",
        "优先分配岗位", "Prioritize job", "优先向自有殖民地的指定岗位分配人员。", "Prioritize an existing job type on an owned colony.",
        native_class="CSetFavoriteJobCommand", semantic_model="PrioritizeJobTarget", presets=(),
        actor_dependencies=("actor-owned colony and existing job definition; actor's current favorite-job state; managed scope not migrated",),
        semantic_candidate_filters=True, builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_hide_until_supported=True,
        candidate_source=PREFIX + "job_governance:candidates", parameters=PREFIX + "job_governance:parameters",
        binding_builder=PREFIX + "job_governance:bindings", effect_basis=PREFIX + "job_governance:basis",
        effect_reader=PREFIX + "job_governance:read_effect"),
    "change_job_workforce_limit": ProductAction(
        "change_job_workforce_limit", "economy", "change_job_priority_command",
        "调整岗位工作量上限", "Change job workforce limit", "按指定工作量调整自有岗位的人员上限。", "Change an owned job's workforce limit by an explicit amount.",
        native_class="CChangeJobPriorityCommand", semantic_model="JobWorkforceChangeTarget", presets=(),
        actor_dependencies=("actor-owned colony and existing job; actor's current workforce limit and capacity; managed scope not migrated",),
        semantic_candidate_filters=True, builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_hide_until_supported=True,
        candidate_source=PREFIX + "job_governance:candidates", parameters=PREFIX + "job_governance:parameters",
        binding_builder=PREFIX + "job_governance:bindings", effect_basis=PREFIX + "job_governance:basis",
        effect_reader=PREFIX + "job_governance:read_effect"),
    "change_job_automated_workforce_limit": ProductAction(
        "change_job_automated_workforce_limit", "economy", "change_job_automated_workforce_limit_command",
        "调整自动岗位工作量上限", "Change automated workforce limit", "按指定工作量调整自有岗位的自动工作量上限。", "Change an owned job's automated workforce limit by an explicit amount.",
        native_class="CChangeJobAutomatedWorkforceLimitCommand", semantic_model="JobWorkforceChangeTarget", presets=(),
        actor_dependencies=("actor-owned colony and existing job; actor's current automated workforce and capacity; managed scope not migrated",),
        semantic_candidate_filters=True, builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_hide_until_supported=True,
        candidate_source=PREFIX + "job_governance:candidates", parameters=PREFIX + "job_governance:parameters",
        binding_builder=PREFIX + "job_governance:bindings", effect_basis=PREFIX + "job_governance:basis",
        effect_reader=PREFIX + "job_governance:read_effect"),
    "stop_research": ProductAction(
        "stop_research", "economy", "cancel_research_technology_command",
        "停止研究", "Stop research", "停止指定领域当前正在研究的指定科技。", "Stop the exact active technology in one research area.",
        native_resource_quote=True,
        native_class="CCancelResearchTechnologyCommand", route="native_domain", presets=(),
        builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        declared_risk="destructive_state_change", optional_parameters=("expected_current_technology_id",),
        actor_dependencies=("current actor research state, exact technology and area; no completed technology",),
        candidate_source=PREFIX + "player_legacy_actions:candidates",
        parameters=PREFIX + "legacy_product_routes:parameters",
        binding_builder=PREFIX + "player_legacy_actions:bindings",
        quote=PREFIX + "legacy_product_routes:quote", runtime_entry=PREFIX + "legacy_product_routes:execute",
        effect_basis=PREFIX + "player_legacy_actions:basis", effect_reader=PREFIX + "player_legacy_actions:read_effect"),
    "set_system_restriction": ProductAction(
        "set_system_restriction", "military", "toggle_restricted_system_command",
        "设置星系限行", "Set system restriction", "将本国已知星系设为指定的限行状态。", "Set an actor-known system to the requested restricted state.",
        native_resource_quote=True,
        native_class="CToggleRestrictedSystemCommand", route="native_domain", presets=(),
        builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor, full-generation known system and explicit desired restriction",),
        candidate_source=PREFIX + "player_legacy_actions:candidates", parameters=PREFIX + "legacy_product_routes:parameters",
        binding_builder=PREFIX + "player_legacy_actions:bindings",
        quote=PREFIX + "legacy_product_routes:quote", runtime_entry=PREFIX + "legacy_product_routes:execute",
        effect_basis=PREFIX + "player_legacy_actions:basis", effect_reader=PREFIX + "player_legacy_actions:read_effect"),
    "create_fleet_template": ProductAction(
        "create_fleet_template", "military", "create_new_fleet_template_command",
        "新建舰队模板", "Create fleet template", "新建一个玩家编辑的自有空舰队模板。", "Create one actor-owned empty human-edited fleet template.",
        native_resource_quote=True,
        native_class="CCreateNewFleetTemplateCommand", route="native_domain", presets=(),
        builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor template manager; human-request transfer remains unqualified on Windows",),
        candidate_source=PREFIX + "player_legacy_actions:candidates", parameters=PREFIX + "legacy_product_routes:parameters",
        binding_builder=PREFIX + "player_legacy_actions:bindings",
        quote=PREFIX + "legacy_product_routes:quote", runtime_entry=PREFIX + "legacy_product_routes:execute",
        effect_basis=PREFIX + "player_legacy_actions:basis", effect_reader=PREFIX + "player_legacy_actions:read_effect"),
    "copy_fleet_template": ProductAction(
        "copy_fleet_template", "military", "copy_fleet_template_command",
        "复制空舰队模板", "Copy empty fleet template", "复制指定的自有空舰队模板。", "Copy an exact actor-owned empty fleet template.",
        native_resource_quote=True,
        native_class="CCopyFleetTemplateCommand", route="native_domain", presets=(),
        builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor-owned live empty template, including backing fleet and queue checks",),
        candidate_source=PREFIX + "player_legacy_actions:candidates", parameters=PREFIX + "legacy_product_routes:parameters",
        binding_builder=PREFIX + "player_legacy_actions:bindings",
        quote=PREFIX + "legacy_product_routes:quote", runtime_entry=PREFIX + "legacy_product_routes:execute",
        effect_basis=PREFIX + "player_legacy_actions:basis", effect_reader=PREFIX + "player_legacy_actions:read_effect"),
    "destroy_fleet_template": ProductAction(
        "destroy_fleet_template", "military", "destroy_fleet_template_command",
        "删除空舰队模板", "Destroy empty fleet template", "逻辑删除指定的自有空舰队模板。", "Retire an exact actor-owned empty fleet template.",
        native_resource_quote=True,
        native_class="CDestroyFleetTemplateCommand", route="native_domain", presets=(),
        builds=(WINDOWS_462,), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        declared_risk="destructive_state_change",
        actor_dependencies=("current actor-owned live empty template; logical retirement is not physical deallocation",),
        candidate_source=PREFIX + "player_legacy_actions:candidates", parameters=PREFIX + "legacy_product_routes:parameters",
        binding_builder=PREFIX + "player_legacy_actions:bindings",
        quote=PREFIX + "legacy_product_routes:quote", runtime_entry=PREFIX + "legacy_product_routes:execute",
        effect_basis=PREFIX + "player_legacy_actions:basis", effect_reader=PREFIX + "player_legacy_actions:read_effect"),
    "clear_blocker": ProductAction(
        "clear_blocker", "economy", "add_buildable_to_queue_command",
        "清除地块障碍", "Clear blocker", "清除自有殖民地上的指定地块障碍。",
        "Clear an exact blocker deposit on an owned colony.",
        native_class="CAddBuildableToQueueCommand", presets=(),
        semantic_model="ClearBlockerTarget", semantic_candidate_filters=True,
        builds=(WINDOWS_461, WINDOWS_462), desktop_evidence_builds=(),
        desktop_quote_verified_builds=(), native_resource_quote=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("owned colony, exact current blocker deposit, researched prerequisites, current engine eligibility, cost and time",),
        candidate_source=PREFIX + "blocker_actions:candidates",
        binding_builder=PREFIX + "blocker_native_bindings:bindings",
        effect_basis=PREFIX + "blocker_actions:basis",
        effect_reader=PREFIX + "blocker_actions:read_effect"),

    **{row.action_type: row for row in (
        _family("create_federation", "提议创建联邦", "Propose forming a federation", "FederationInvitationTarget", True, "recipient_country_id"),
        _family("join_federation", "申请加入联邦", "Request to join a federation", "FederationJoinTarget", True, "recipient_country_id"),
        _family("propose_galactic_resolution", "提出银河共同体决议", "Propose a Galactic Community resolution",
                "GalacticProposalTarget", True, "definition"),
        _family("invite_to_federation", "邀请加入联邦", "Invite to a federation", "FederationInvitationTarget", True, "recipient_country_id"),
        _family("leave_federation", "退出联邦", "Leave a federation", "FederationLeaveTarget", True),
        _family("kick_from_federation", "提议逐出联邦成员", "Propose expelling a federation member",
                "FederationKickTarget", True, "target_country_id"),
        _family("propose_federation_law", "提议更改联邦法律", "Propose a federation law", "FederationLawTarget", True),
    )},
    "create_ship_design_value": ProductAction(
        "create_ship_design_value", "military", "create_or_update_ship_design",
        "保存完整舰船设计", "Save a complete ship design", "保存完整舰船设计。", "Save a complete new blueprint in the actor's design catalog.",
        semantic_model="CreateDesignValueTargetT378", semantic_candidate_filters=True,
        presets=(), builds=(WINDOWS_462,), default_enabled=False, scope_suffix=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        native_resource_quote=True,
        candidate_source=PREFIX+"ship_design_integration_t378:candidates",
        parameters=PREFIX+"ship_design_integration_t378:parameters",
        binding_builder=PREFIX+"ship_design_integration_t378:bindings",
        effect_basis=PREFIX+"ship_design_integration_t378:basis",
        effect_reader=PREFIX+"ship_design_integration_t378:read_effect"),
    "update_ship_design_value": ProductAction(
        "update_ship_design_value", "military", "create_or_update_ship_design",
        "更新完整舰船设计", "Update a complete ship design", "更新完整舰船设计。", "Replace the exact owned catalog entry with a complete compatible blueprint.",
        semantic_model="UpdateDesignValueTargetT378", semantic_candidate_filters=True,
        presets=(), builds=(WINDOWS_462,), default_enabled=False, scope_suffix=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        native_resource_quote=True,
        candidate_source=PREFIX+"ship_design_integration_t378:candidates",
        parameters=PREFIX+"ship_design_integration_t378:parameters",
        binding_builder=PREFIX+"ship_design_integration_t378:bindings",
        effect_basis=PREFIX+"ship_design_integration_t378:basis",
        effect_reader=PREFIX+"ship_design_integration_t378:read_effect"),
    "delete_ship_design": ProductAction(
        "delete_ship_design", "military", "remove_ship_design",
        "删除舰船设计", "Delete a ship design",
        "从本国设计目录移除指定设计。", "Remove the exact design from the actor's catalog.",
        semantic_model="DeleteShipDesignTarget",
        actor_dependencies=("actor-owned design catalog and exact current design; managed scope not migrated",),
        presets=(), builds=(WINDOWS_462,), default_enabled=False,
        declared_risk="destructive_state_change", semantic_candidate_filters=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        native_resource_quote=True,
        candidate_source=PREFIX+"ship_design_actions_t378:candidates",
        parameters=PREFIX+"ship_design_actions_t378:parameters",
        binding_builder=PREFIX+"ship_design_actions_t378:bindings",
        effect_basis=PREFIX+"ship_design_actions_t378:basis",
        effect_reader=PREFIX+"ship_design_actions_t378:read_effect"),
    "configure_auto_ship_design": ProductAction(
        "configure_auto_ship_design", "military", "auto_ship_design_command",
        "设置自动舰船设计", "Configure automatic ship designs",
        "将本国自动设计设置为指定状态。", "Set the actor's automatic design flag to the requested state.",
        semantic_model="ConfigureAutoShipDesignTarget",
        actor_dependencies=("actor's own automatic-design setting and design catalog; managed scope not migrated",),
        presets=(), builds=(WINDOWS_462,), default_enabled=False,
        semantic_candidate_filters=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        native_resource_quote=True,
        candidate_source=PREFIX+"ship_design_actions_t378:candidates",
        parameters=PREFIX+"ship_design_actions_t378:parameters",
        binding_builder=PREFIX+"ship_design_actions_t378:bindings",
        effect_basis=PREFIX+"ship_design_actions_t378:basis",
        effect_reader=PREFIX+"ship_design_actions_t378:read_effect"),
    "set_ship_design_upgrade_target": ProductAction(
        "set_ship_design_upgrade_target", "military", "set_ship_design_upgrade_command",
        "设置舰船升级目标", "Set ship upgrade targets",
        "为指定自有舰船设置升级设计。", "Set the target design for the exact owned ships.",
        semantic_model="SetShipDesignUpgradeTarget",
        actor_dependencies=("actor-owned ships by full generation reference and actor-owned target design; managed scope not migrated",),
        actor_field="object_roles.owned.ships", presets=(), builds=(WINDOWS_462,),
        default_enabled=False, semantic_candidate_filters=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        native_resource_quote=True,
        candidate_source=PREFIX+"ship_design_actions_t378:candidates",
        parameters=PREFIX+"ship_design_actions_t378:parameters",
        binding_builder=PREFIX+"ship_design_actions_t378:bindings",
        effect_basis=PREFIX+"ship_design_actions_t378:basis",
        effect_reader=PREFIX+"ship_design_actions_t378:read_effect"),
    "recruit_army": ProductAction(
        "recruit_army", "military", "add_buildable_to_queue_command",
        "征募陆军", "Recruit army", "在本国殖民地征募一支指定物种和类型的陆军。",
        "Queue one army of the exact type and species at an owned colony.",
        native_class="CAddBuildableToQueueCommand", presets=(),
        semantic_model="RecruitArmyTarget", semantic_candidate_filters=True,
        declared_risk="state_change_requires_fresh_save",
        historical_backend_verification=(("session_proxy", "live_verified"),),
        optional_parameters=("quantity",), scope_suffix=True,
        builds=(WINDOWS_462,), desktop_evidence_builds=(),
        desktop_quote_verified_builds=(), native_resource_quote=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("owned colony and army queue; exact species and current army definition; native eligibility and quote",),
        candidate_source=PREFIX + "army_actions_t378:candidates",
        binding_builder=PREFIX + "army_actions_t378:bindings",
        effect_basis=PREFIX + "army_actions_t378:basis",
        effect_reader=PREFIX + "army_actions_t378:read_effect"),
    "cancel_army_recruitment": ProductAction(
        "cancel_army_recruitment", "military", "remove_buildable_from_queue_command",
        "取消陆军征募", "Cancel army recruitment", "移除本国殖民地队列中的指定陆军征募项。",
        "Remove the exact queued army recruitment at an owned colony.",
        native_class="CRemoveBuildableFromQueueCommand", presets=(),
        semantic_model="CancelArmyRecruitmentTarget", semantic_candidate_filters=True,
        scope_suffix=True, builds=(WINDOWS_462,), desktop_evidence_builds=(),
        desktop_quote_verified_builds=(), desktop_quote_totals_pending=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("owned army queue and exact linked, actor-paid recruitment item",),
        candidate_source=PREFIX + "army_actions_t378:candidates",
        binding_builder=PREFIX + "army_actions_t378:bindings",
        effect_basis=PREFIX + "army_actions_t378:basis",
        effect_reader=PREFIX + "army_actions_t378:read_effect"),

    "start_terraforming": ProductAction(
        "start_terraforming", "economy", "start_terraformation",
        "开始环境改造", "Start terraforming", "将本国领土内的行星改造为指定类别。",
        "Start the exact currently valid terraforming link on a planet in owned territory.",
        native_class="CStartTerraformationCommand", actor_field="who", presets=(),
        semantic_model="StartTerraformingTarget", semantic_candidate_filters=True,
        authorization_group="planet_terraforming", builds=(WINDOWS_462,),
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("owned territory, current engine terraform link, current Native IsValid",),
        candidate_source=PREFIX+"terraforming_actions_t378:candidates",
        binding_builder=PREFIX+"terraforming_actions_t378:bindings",
        effect_basis=PREFIX+"terraforming_actions_t378:basis",
        effect_reader=PREFIX+"terraforming_actions_t378:read_effect"),
    "cancel_terraforming": ProductAction(
        "cancel_terraforming", "economy", "cancel_terraformation",
        "取消环境改造", "Cancel terraforming", "取消本国当前正在进行的指定环境改造。",
        "Cancel the player's exact active terraforming process. Refund is not quoted.",
        native_class="CCancelTerraformationCommand", actor_field="who", presets=(),
        semantic_model="CancelTerraformingTarget", semantic_candidate_filters=True,
        authorization_group="planet_terraforming", builds=(WINDOWS_462,),
        declared_risk="destructive_state_change",
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("player-owned active process and current Native IsValid",),
        candidate_source=PREFIX+"terraforming_actions_t378:candidates",
        binding_builder=PREFIX+"terraforming_actions_t378:bindings",
        effect_basis=PREFIX+"terraforming_actions_t378:basis",
        effect_reader=PREFIX+"terraforming_actions_t378:read_effect"),
} | {
    "resettle_population": ProductAction(
        "resettle_population", "economy", "resettle_pop_command",
        "迁移人口", "Resettle population", "将自有殖民地的人口组迁往另一自有殖民地。",
        "Resettle a population group to another owned colony.",
        native_class="CResettlePopCommand", actor_field="country", presets=(),
        semantic_model="ResettlePopulationTarget", semantic_candidate_filters=True,
        builds=(WINDOWS_461, WINDOWS_462), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("live source population group, distinct actor-owned source and destination colonies, current engine eligibility and cost",),
        candidate_source=PREFIX + "population_resettlement_actions:candidates",
        binding_builder=PREFIX + "population_resettlement_actions:bindings",
        effect_basis=PREFIX + "population_resettlement_actions:basis",
        effect_reader=PREFIX + "population_resettlement_actions:read_effect"),
    "set_colony_designation": ProductAction(
        "set_colony_designation", "economy", "set_colony_type_command",
        "设置殖民地定位", "Set colony designation", "为自有殖民地选择当前可用的定位。", "Select a currently valid designation for an owned colony.",
        native_resource_quote=True,
        native_class="CSetColonyTypeCommand", actor_field="country", presets=(),
        semantic_model="SetColonyDesignationTarget", semantic_candidate_filters=True,
        builds=(WINDOWS_461, WINDOWS_462), desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("actor-owned colony, current designation and current engine definition eligibility",),
        candidate_source=PREFIX + "colony_designation_actions:candidates",
        binding_builder=PREFIX + "colony_designation_actions:bindings",
        effect_basis=PREFIX + "colony_designation_actions:basis",
        effect_reader=PREFIX + "colony_designation_actions:read_effect"),
    "demolish_building": ProductAction(
        "demolish_building", "economy", "destroy_building_command",
        "拆除建筑", "Demolish a building", "拆除本国殖民地上的指定建筑，不可撤销。",
        "Remove the exact building at an owned colony; cannot be undone.",
        native_resource_quote=True,
        native_class="CDestroyBuildingCommand", actor_field="building_owner", presets=(),
        semantic_model="DemolishBuildingTarget", semantic_candidate_filters=True,
        declared_risk="destructive_state_change", managed_migrated=True,
        actor_dependencies=("actor-owned colony and exact existing building reference; saved removal and actor resources",),
        candidate_source=PREFIX + "building_removal_actions:candidates",
        binding_builder=PREFIX + "building_removal_actions:bindings",
        effect_basis=PREFIX + "building_removal_actions:basis",
        effect_reader=PREFIX + "building_removal_actions:read_effect"),
    "enable_edict": ProductAction(
        "enable_edict", "economy", "add_edict_command",
        "启用法令", "Enable an edict", "启用当前可用的一项帝国法令。", "Enable one currently available empire edict.",
        native_class="CAddEdictCommand", presets=(), managed_migrated=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("actor edict eligibility, active edicts and current edict resources",),
        candidate_source=PREFIX + "player_empire_actions:empire_candidates",
        binding_builder=PREFIX + "player_empire_actions:edict_bindings",
        effect_basis=PREFIX + "player_empire_actions:empire_basis",
        effect_reader=PREFIX + "player_empire_actions:read_empire_effect"),
    "disable_edict": ProductAction(
        "disable_edict", "economy", "remove_edict_command",
        "停用法令", "Disable an edict", "停用当前激活的一项帝国法令。", "Disable one currently active empire edict.",
        native_class="CRemoveEdictCommand", semantic_model="DefinitionActionTarget", presets=(), managed_migrated=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("actor active edict and revocation state",),
        candidate_source=PREFIX + "player_empire_actions:empire_candidates",
        binding_builder=PREFIX + "player_empire_actions:edict_bindings",
        effect_basis=PREFIX + "player_empire_actions:empire_basis",
        effect_reader=PREFIX + "player_empire_actions:read_empire_effect"),
    "set_empire_policy": ProductAction(
        "set_empire_policy", "economy", "add_policy_command",
        "设置帝国政策", "Set an empire policy", "将政策组切换到当前可用选项。", "Switch a policy group to a currently available option.",
        native_class="CSetPolicyCommand", presets=(), managed_migrated=True, optional_parameters=("policy_option_index",), desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("actor policy eligibility, current option and policy cooldown",),
        candidate_source=PREFIX + "player_empire_actions:empire_candidates",
        binding_builder=PREFIX + "player_empire_actions:policy_bindings",
        effect_basis=PREFIX + "player_empire_actions:empire_basis",
        effect_reader=PREFIX + "player_empire_actions:read_empire_effect"),
    "activate_ascension_perk": ProductAction(
        "activate_ascension_perk", "economy", "activate_ascension_perk_command",
        "激活飞升天赋", "Activate an ascension perk", "激活一项当前可选飞升天赋，不可撤销。", "Activate one currently selectable ascension perk; cannot be undone.",
        semantic_model="DefinitionActionTarget", declared_risk="irreversible_state_change", presets=(), desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("actor ascension slots, completed traditions, technologies and existing perks",),
        candidate_source=PREFIX + "player_empire_actions:empire_candidates",
        binding_builder=PREFIX + "player_empire_actions:ascension_perk_bindings",
        effect_basis=PREFIX + "player_empire_actions:empire_basis",
        effect_reader=PREFIX + "player_empire_actions:read_empire_effect"),
    "build_district": ProductAction(
        "build_district", "economy", "add_buildable_to_queue_command",
        "建造区划", "Build a district", "在本国殖民地排入一个区划建造订单。", "Queue one district at an owned colony.",
        native_class="CAddBuildableToQueueCommand", scope_suffix=True, presets=(), managed_migrated=True, semantic_candidate_filters=True,
        candidate_source=PREFIX + "player_construction_actions:candidates",
        binding_builder=PREFIX + "player_construction_actions:bindings",
        effect_basis=PREFIX + "player_construction_actions:basis",
        effect_reader=PREFIX + "player_construction_actions:read_effect",
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned colony, district capacity and current construction queue",)),
    "build_zone": ProductAction(
        "build_zone", "economy", "add_buildable_to_queue_command",
        "建造或更改区域专精", "Build or change a zone", "在本国殖民地的指定区划槽排入区域专精订单。", "Queue a zone specialization at an exact owned district slot.",
        native_class="CAddBuildableToQueueCommand", scope_suffix=True, presets=(), managed_migrated=True, semantic_candidate_filters=True,
        candidate_source=PREFIX + "player_construction_actions:candidates",
        binding_builder=PREFIX + "player_construction_actions:bindings",
        effect_basis=PREFIX + "player_construction_actions:basis",
        effect_reader=PREFIX + "player_construction_actions:read_effect",
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned colony, district and current zone slot reference",)),
    "set_starbase_module": ProductAction(
        "set_starbase_module", "military", "add_buildable_to_queue_command",
        "安装星基模块", "Install a starbase module", "在本国星基的指定槽安装模块。", "Install a module at an exact owned starbase slot.",
        native_class="CAddBuildableToQueueCommand", scope_suffix=True, presets=(),
        candidate_source=PREFIX + "player_construction_actions:candidates",
        binding_builder=PREFIX + "player_construction_actions:bindings",
        effect_basis=PREFIX + "player_construction_actions:basis",
        effect_reader=PREFIX + "player_construction_actions:read_effect",
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned starbase, current module slot and construction queue",)),
    "set_starbase_building": ProductAction(
        "set_starbase_building", "military", "add_buildable_to_queue_command",
        "安装星基建筑", "Install a starbase building", "在本国星基的指定槽安装建筑。", "Install a building at an exact owned starbase slot.",
        native_class="CAddBuildableToQueueCommand", scope_suffix=True, presets=(),
        candidate_source=PREFIX + "player_construction_actions:candidates",
        binding_builder=PREFIX + "player_construction_actions:bindings",
        effect_basis=PREFIX + "player_construction_actions:basis",
        effect_reader=PREFIX + "player_construction_actions:read_effect",
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        desktop_evidence="test_instance_save_confirmed",
        native_resource_quote=True, builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned starbase, current building slot and construction queue",)),
    "upgrade_fleet": ProductAction(
        "upgrade_fleet", "military", "fleet_upgrade_design_command",
        "升级舰队", "Upgrade a fleet", "在指定本国船坞升级本国舰队的过时设计。", "Upgrade an owned fleet's outdated designs at an exact owned shipyard.",
        native_class="CFleetUpgradeDesignCommand", presets=(), desktop_quote_totals_pending=True,
        native_resource_quote=True, desktop_quote_verified_builds=(),
        desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_fleet_actions:candidates",
        binding_builder=PREFIX + "player_fleet_actions:bindings",
        effect_basis=PREFIX + "player_fleet_actions:basis",
        effect_reader=PREFIX + "player_fleet_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned fleet and ships, current designs, owned shipyard and upgrade queue",)),
    "reinforce_selected_fleet": ProductAction(
        "reinforce_selected_fleet", "military", "reinforce_fleet_command",
        "舰队补员", "Reinforce a fleet", "按本国现有舰队模板补足缺少的舰船。", "Reinforce missing ships of an exact owned fleet template.",
        native_class="CReinforceFleetCommand", presets=(), desktop_quote_totals_pending=True,
        native_resource_quote=True, desktop_quote_verified_builds=(),
        desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_fleet_actions:candidates",
        binding_builder=PREFIX + "player_fleet_actions:bindings",
        effect_basis=PREFIX + "player_fleet_actions:basis",
        effect_reader=PREFIX + "player_fleet_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned fleet template, target design counts, matching owned ships and reinforcement orders",)),
    "repair_fleet": ProductAction(
        "repair_fleet", "military", "queue_fleet_order_command",
        "修理舰队", "Repair a fleet", "命令本国受损舰队前往合法星基修理。", "Send a damaged owned fleet to a valid repair base.",
        native_class="CQueueFleetOrderCommand", presets=(), desktop_quote_totals_pending=True,
        native_resource_quote=True, desktop_quote_verified_builds=(),
        desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_fleet_actions:candidates",
        binding_builder=PREFIX + "player_fleet_actions:bindings",
        effect_basis=PREFIX + "player_fleet_actions:basis",
        effect_reader=PREFIX + "player_fleet_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned fleet, damaged ships and current repair orders",)),
    "return_fleet_to_base": ProductAction(
        "return_fleet_to_base", "military", "queue_fleet_order_command",
        "舰队返回基地", "Return a fleet to base", "命令本国舰队返回引擎选择的合法基地。", "Return an owned fleet to its engine-selected valid base.",
        native_class="CQueueFleetOrderCommand", presets=(), desktop_quote_totals_pending=True,
        native_resource_quote=True, desktop_quote_verified_builds=(),
        candidate_source=PREFIX + "player_fleet_actions:candidates",
        binding_builder=PREFIX + "player_fleet_actions:bindings",
        effect_basis=PREFIX + "player_fleet_actions:basis",
        effect_reader=PREFIX + "player_fleet_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        scope_suffix=True, actor_dependencies=("owned fleet, home base and current return orders",),
        desktop_evidence="test_instance_save_confirmed"),
    "research_anomaly": ProductAction(
        "research_anomaly", "economy", "research_anomaly_order",
        "研究异常", "Research an anomaly", "指派本国有科学家的科研船研究指定行星异常。", "Assign an owned staffed science ship to one planet anomaly.",
        native_class="CFleetResearchAnomalyCommand", actor_field="object_roles.owned.fleet",
        native_resource_quote=True, desktop_quote_verified_builds=(),
        presets=(), desktop_quote_totals_pending=True, desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_science_actions:candidates",
        binding_builder=PREFIX + "player_science_actions:bindings",
        effect_basis=PREFIX + "player_science_actions:basis",
        effect_reader=PREFIX + "player_science_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned staffed science fleet, surveyed planet anomaly and current orders",)),
    "start_special_project": ProductAction(
        "start_special_project", "economy", "research_project_command",
        "开始特殊项目研究", "Start country project research", "在本国研究队列开始一项特殊项目。", "Start a special project in an owned technology research queue.",
        native_class="CResearchSpecialProjectCommand", presets=(), desktop_quote_totals_pending=True,
        native_resource_quote=True, desktop_quote_verified_builds=(),
        desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_science_actions:candidates",
        binding_builder=PREFIX + "player_science_actions:bindings",
        effect_basis=PREFIX + "player_science_actions:basis",
        effect_reader=PREFIX + "player_science_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("country-scoped project identity, type, scope and technology queues",)),
    "assign_special_project": ProductAction(
        "assign_special_project", "economy", "collect_data_fleet_order_command",
        "指派舰船执行特殊项目", "Assign a ship to a project", "指派本国舰船执行所属国的一项特殊项目。", "Assign an owned ship to one country-scoped special project.",
        native_class="CCollectDataFleetOrderCommand", actor_field="object_roles.owned.fleet",
        native_resource_quote=True, desktop_quote_verified_builds=(),
        presets=(), desktop_quote_totals_pending=True, desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_project_assignment:candidates",
        binding_builder=PREFIX + "player_project_assignment:bindings",
        effect_basis=PREFIX + "player_project_assignment:basis",
        effect_reader=PREFIX + "player_project_assignment:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned fleet and country-scoped project identity, type, scope and current orders",)),
    "excavate_archaeological_site": ProductAction(
        "excavate_archaeological_site", "economy", "excavate_archaeological_site_fleet_order_command",
        "发掘考古遗址", "Excavate an archaeological site", "指派本国有科学家的科研船前往指定遗址发掘。", "Assign an owned staffed science ship to excavate an exact site.",
        native_class="CExcavateArchaeologicalSiteFleetOrderCommand", actor_field="object_roles.owned.fleet",
        native_resource_quote=True, desktop_quote_verified_builds=(),
        presets=(), desktop_quote_totals_pending=True, desktop_evidence="test_instance_save_confirmed",
        candidate_source=PREFIX + "player_science_actions:candidates",
        binding_builder=PREFIX + "player_science_actions:bindings",
        effect_basis=PREFIX + "player_science_actions:basis",
        effect_reader=PREFIX + "player_science_actions:read_effect",
        builds=WINDOWS_PLAYER_BUILDS,
        actor_dependencies=("owned staffed science fleet, surveyed site location and current excavation orders",)),
    "start_research": ProductAction("start_research", "economy", "research_session", "开始研究", "Start research", "为一个研究领域选择当前可用科技。", "Choose a currently available technology for one research area.",
        native_commands=("research_technology_command",),
        route="legacy", candidate_source="legacy_native", binding_builder="legacy_native",
        quote="legacy_native", runtime_entry="legacy_native", effect_basis="legacy_native",
        effect_reader=PREFIX + "save_reconciliation:research_effect", presets=("conservative", "standard", "all"),
        desktop_evidence="test_instance_save_confirmed", desktop_baseline_allowed=True, actor_dependencies=('actor research slots and choices; stored science pool and queues',), managed_migrated=True),
    "build_building": ProductAction("build_building", "economy", "construction", "新建建筑", "Construct a building", "在本国行星的精确区域排入一座建筑。", "Queue a building at an exact owned colony zone.",
        native_commands=("add_buildable_to_queue_command",), semantic_candidate_filters=True,
        route="legacy", candidate_source="legacy_native", binding_builder="legacy_native",
        quote="legacy_native", runtime_entry="legacy_native", effect_basis="legacy_native",
        effect_reader=PREFIX + "save_reconciliation:build_building_effect", inspection_tool="search_construction_candidates", presets=("conservative", "standard", "all"),
        desktop_evidence="test_instance_save_confirmed", desktop_baseline_allowed=True, actor_dependencies=('actor colonies/zones and queues; actor resource cost and reservation',), managed_migrated=True),
    "move_fleet": ProductAction("move_fleet", "military", "navigation", "移动舰队", "Move a fleet", "将可控制的舰队移动到当前可达星系。", "Move a controlled fleet to a currently reachable system.",
        route="legacy", candidate_source="legacy_native", binding_builder="legacy_native",
        quote="legacy_native", runtime_entry="legacy_native", effect_basis="legacy_native",
        effect_reader=PREFIX + "save_reconciliation:move_fleet_effect", presets=("conservative", "standard", "all"),
        desktop_evidence="test_instance_save_confirmed", desktop_baseline_allowed=True, actor_dependencies=('actor fleet controller; actor explored space, lanes and movement orders',), managed_migrated=True),
    "activate_tradition": ProductAction("activate_tradition", "economy", "activate_tradition_command", "采纳传统", "Adopt a tradition", "采纳当前可用传统或开启一棵传统树，消耗凝聚力且不可撤销。", "Adopt an available tradition or open a tree; spends unity and cannot be undone.", desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor tradition categories, picks, eligibility and unity',), managed_migrated=True),
    "market_buy_resource": ProductAction("market_buy_resource", "economy", "market_buy_resource_command", "市场买入", "Buy resources", "按资源定义的批量立即买入；使用现时报价，未知时不估算。", "Buy resource-defined lots using current quotes; unknown current prices remain unknown.", native_class="CMarketBuyResourceCommand", inspection_tool="inspect_market_trade",
        inspection_arguments=PREFIX + "product_hooks:market_quote_arguments", desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor trade currency and resource inventory; actor cumulative purchases',), managed_migrated=True),
    "market_sell_resource": ProductAction("market_sell_resource", "economy", "market_sell_resource_command", "市场卖出", "Sell resources", "按资源定义的批量立即卖出；精确报价与实际入账分别显示，收入以存档为准。", "Sell resource-defined lots; exact quote and credited proceeds are distinct and verified from the save.", native_class="CMarketSellResourceCommand", inspection_tool="inspect_market_trade",
        inspection_arguments=PREFIX + "product_hooks:market_quote_arguments", desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor sellable inventory and trade currency; actor cumulative sales',), managed_migrated=True),
    "enact_planet_decision": ProductAction("enact_planet_decision", "economy", "enact_decision_planet_command", "行星决议", "Enact a planet decision", "在本国殖民地执行当前可用决议，可能消耗资源。", "Enact an available decision at an owned colony; may spend resources.",
        native_class="CEnactDecisionCommand", presets=("standard", "all"), desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor planet ownership, eligible decisions and modifiers',), managed_migrated=True),
    "upgrade_building": ProductAction("upgrade_building", "economy", "add_buildable_to_queue_command", "升级建筑", "Upgrade a building", "将指定建筑的升级订单排入本国殖民地队列。", "Queue an upgrade of an exact owned colony building.",
        binding_builder=PREFIX + "product_hooks:upgrade_bindings", presets=("standard", "all"), scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor colony zones, existing building and upgrade queue',), managed_migrated=True),
    "upgrade_starbase": ProductAction("upgrade_starbase", "military", "add_buildable_to_queue_command", "升级星基", "Upgrade a starbase", "将本国星基升级到下一等级的订单排入队列。", "Queue an owned starbase upgrade to its next level.",
        binding_builder=PREFIX + "product_hooks:upgrade_bindings", presets=("standard", "all"), scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor starbase ownership, level, upgrade and resource ledger',), managed_migrated=True),
    "build_ship": ProductAction("build_ship", "military", "add_buildable_to_queue_command", "建造舰船", "Build a ship", "在本国船坞建造一艘指定设计的舰船。", "Queue one ship of an owned design at an owned shipyard.",
        binding_builder=PREFIX + "product_hooks:ship_bindings", presets=("standard", "all"), scope_suffix=True, optional_parameters=("source_ship",), desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor shipyard, design ownership, optional source ship and resources',), managed_migrated=True),
    "build_colony_ship": ProductAction("build_colony_ship", "economy", "add_buildable_to_queue_command", "建造殖民船", "Build a colony ship", "在本国船坞按指定设计和物种建造殖民船。", "Queue a colony ship of an owned design and species at an owned shipyard.",
        binding_builder=PREFIX + "product_hooks:ship_bindings", presets=("standard", "all"), scope_suffix=True, optional_parameters=("source_ship",), desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor shipyard, design and species colonization rights',), managed_migrated=True),
    "colonize_with_existing_ship": ProductAction("colonize_with_existing_ship", "economy", "colonize_planet_order", "殖民星球", "Colonize a planet", "命令本国现有殖民舰队前往目标星球，使用游戏默认名称。", "Send an owned colony fleet to a target planet using the game's default name.",
        presets=("standard", "all"), actor_field="object_roles.controlled.fleet", desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor fleet controller, habitability, species rights and fog',), managed_migrated=True),
    "merge_fleets": ProductAction("merge_fleets", "military", "merge_fleets_command", "合并舰队", "Merge fleets", "合并这两支舰队，由游戏决定保留哪支；回执显示实际保留的舰队。", "Merge these two fleets; the game chooses the survivor, reported in the receipt.", postcondition_contract="object_lifecycle", desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor fleet controllers, ship classes and compatible order/location rules',), managed_migrated=True),
    "survey_system": ProductAction("survey_system", "economy", "survey_planet_order", "勘探星系", "Survey a system", "派遣有科学家的空闲科研舰队。一次指令勘探可达星系内全部符合条件的目标。", "Send an idle staffed science fleet to survey all eligible targets in a reachable system in one order.",
        semantic_family="expansion", semantic_model="ExpansionSystemTarget", station_class=None,
        binding_builder=PREFIX + "product_hooks:expansion_bindings", actor_field="object_roles.owned.fleet", authorization_group="economy", presets=("standard", "all"), desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor scientist/fleet and reachable survey state; actor fog',), managed_migrated=True),
    "build_mining_station": ProductAction("build_mining_station", "economy", "build_orbital_station_order", "建造采矿站", "Build mining stations", "派遣空闲工程舰队。可指定本国星系内的合格轨道矿点，也可选择整个星系。", "Send an idle construction fleet to queue stations at a selected deposit or all eligible orbital deposits in an owned system.",
        semantic_family="expansion", semantic_model="ExpansionSystemTarget", scope_suffix=True, station_class="shipclass_mining_station",
        binding_builder=PREFIX + "product_hooks:expansion_bindings", actor_field="object_roles.owned.fleet", authorization_group="economy", presets=("standard", "all"), desktop_evidence="test_instance_save_confirmed", desktop_quote_totals_pending=True, actor_dependencies=('actor engineering fleet, system ownership and deposits; total cost',), managed_migrated=True),
    "build_research_station": ProductAction("build_research_station", "economy", "build_orbital_station_order", "建造研究站", "Build research stations", "派遣空闲工程舰队。可指定本国星系内的合格轨道研究点，也可选择整个星系。", "Send an idle construction fleet to queue stations at a selected deposit or all eligible orbital research deposits in an owned system.",
        semantic_family="expansion", semantic_model="ExpansionSystemTarget", scope_suffix=True, station_class="shipclass_research_station",
        binding_builder=PREFIX + "product_hooks:expansion_bindings", actor_field="object_roles.owned.fleet", authorization_group="economy", presets=("standard", "all"), desktop_evidence="test_instance_save_confirmed", desktop_quote_totals_pending=True, actor_dependencies=('actor engineering fleet, system ownership and deposits; total cost',), managed_migrated=True),
    "build_outpost": ProductAction("build_outpost", "economy", "build_orbital_station_order", "建造前哨", "Build an outpost", "用空闲工程舰队在相邻、已勘探且无主的星系建造前哨。", "Build an outpost in an adjacent surveyed unclaimed system.",
        semantic_family="expansion", semantic_model="ExpansionSystemTarget", scope_suffix=True, station_class="shipclass_starbase",
        binding_builder=PREFIX + "product_hooks:expansion_bindings", actor_field="object_roles.owned.fleet", authorization_group="economy", presets=("standard", "all"), desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor borders, adjacency, surveyed systems, influence and claims',), managed_migrated=True),
    "hire_scientist": ProductAction("hire_scientist", "economy", "hire_leader", "招募科学家", "Hire a scientist", "招募科学家；费用以当前游戏报价为准。", "Hire a scientist; use the current game cost.",
        semantic_family="leaders", semantic_model="LeaderTarget", operation="hire", leader_class="scientist", declared_risk="state_change",
        native_class="CHireLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="country", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor recruitment pool, capacity and unity',), managed_migrated=True),
    "hire_official": ProductAction("hire_official", "economy", "hire_leader", "招募行政官", "Hire an official", "招募行政官；费用以当前游戏报价为准。", "Hire an official; use the current game cost.",
        semantic_family="leaders", semantic_model="LeaderTarget", operation="hire", leader_class="official", declared_risk="state_change",
        native_class="CHireLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="country", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor recruitment pool, capacity and unity',), managed_migrated=True),
    "hire_commander": ProductAction("hire_commander", "military", "hire_leader", "招募指挥官", "Hire a commander", "招募指挥官；费用以当前游戏报价为准。", "Hire a commander; use the current game cost.",
        semantic_family="leaders", semantic_model="LeaderTarget", operation="hire", leader_class="commander", declared_risk="state_change",
        native_class="CHireLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="country", scope_suffix=True, desktop_evidence="native_validation", actor_dependencies=('actor recruitment pool, capacity and unity',), managed_migrated=True),
    "dismiss_civilian_leader": ProductAction("dismiss_civilian_leader", "economy", "fire_leader_command", "解雇科学家或行政官", "Dismiss a civilian leader", "解雇科学家或行政官，不可撤销。", "Dismiss a civilian leader; cannot be undone.",
        semantic_family="leaders", semantic_model="LeaderTarget", operation="dismiss", leader_class=None, declared_risk="destructive_state_change",
        native_class="CFireLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="country", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor owned leaders, class and occupied posts',), managed_migrated=True),
    "dismiss_commander": ProductAction("dismiss_commander", "military", "fire_leader_command", "解雇指挥官", "Dismiss a commander", "解雇指挥官，不可撤销。", "Dismiss a commander; cannot be undone.",
        semantic_family="leaders", semantic_model="LeaderTarget", operation="dismiss", leader_class="commander", declared_risk="destructive_state_change",
        native_class="CFireLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="country", scope_suffix=True, desktop_evidence="native_validation", actor_dependencies=('actor owned commander and assigned ships',), managed_migrated=True),
    "assign_scientist": ProductAction("assign_scientist", "economy", "assign_leader_command", "任命科研船科学家", "Assign a scientist", "任命科研船科学家；已占岗位由游戏一步替换，原任者自动离任。", "Assign a scientist; the game replaces an occupied post in one command.",
        semantic_family="leaders", semantic_model="LeaderFleetTarget", operation="assign_ship", leader_class="scientist", declared_risk="state_change",
        native_class="CAssignLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="object_country.leader", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor owned scientist and controlled science ship; replace post',), managed_migrated=True),
    "assign_fleet_commander": ProductAction("assign_fleet_commander", "military", "assign_leader_command", "任命舰队指挥官", "Assign a fleet commander", "任命舰队指挥官；已占岗位由游戏一步替换，原任者自动离任。", "Assign a fleet commander; the game replaces an occupied post in one command.",
        semantic_family="leaders", semantic_model="LeaderFleetTarget", operation="assign_ship", leader_class="commander", declared_risk="state_change",
        native_class="CAssignLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="object_country.leader", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor owned commander and controlled fleet; replace post',), managed_migrated=True),
    "assign_governor": ProductAction("assign_governor", "economy", "assign_leader_command", "任命殖民地总督", "Assign a governor", "任命殖民地总督；已占岗位由游戏一步替换，原任者自动离任。", "Assign a governor; the game replaces an occupied post in one command.",
        semantic_family="leaders", semantic_model="LeaderPlanetTarget", operation="assign_planet", leader_class=None, declared_risk="state_change",
        native_class="CAssignLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="object_country.leader", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor owned leader and colony; replace post',), managed_migrated=True),
    "assign_council_leader": ProductAction("assign_council_leader", "economy", "assign_leader_command", "任命内阁成员", "Assign a council leader", "任命内阁成员；已占岗位由游戏一步替换，原任者自动离任。", "Assign a council leader; the game replaces an occupied post in one command.",
        semantic_family="leaders", semantic_model="LeaderCouncilTarget", operation="assign_council", leader_class=None, declared_risk="state_change",
        native_class="CAssignLeaderCommand", binding_builder=PREFIX + "product_hooks:leader_bindings", actor_field="object_country.leader", scope_suffix=True, desktop_evidence="test_instance_save_confirmed", actor_dependencies=('actor owned leader and council seat; replace post',), managed_migrated=True),
    "respond_to_diplomatic_action": ProductAction(
        "respond_to_diplomatic_action", "diplomacy", "diplo_action_respond_command",
        "应答外交提议", "Respond to a diplomatic proposal",
        "接受或拒绝发给该帝国的当前外交提议。", "Accept or reject a current proposal addressed to this empire.",
        route="windows_managed_pending", operation="respond_diplomatic_action",
        native_class="CDiploActionRespondCommand", quote=PREFIX+"managed_pending_product:query",
        runtime_entry=PREFIX+"managed_pending_product:execute", effect_basis=PREFIX+"managed_pending_product:effect_basis",
        effect_reader=PREFIX+"managed_pending_product:read_effect",
        managed_migrated=True, managed_capability_group="pending_diplomacy_control",
        actor_dependencies=("actor diplomatic inbox, recipient ID, relations and agreements",)),
    "vote_on_diplomatic_action": ProductAction(
        "vote_on_diplomatic_action", "diplomacy", "diplo_action_vote_command",
        "联邦表决", "Vote in a federation",
        "对该帝国有权参与的当前联邦提案投票。", "Vote on a current federation proposal for this empire.",
        route="windows_managed_pending", operation="vote_federation_action", native_parameter_map=(("vote", "support"),),
        native_class="CDiploActionVoteCommand", quote=PREFIX+"managed_pending_product:query",
        runtime_entry=PREFIX+"managed_pending_product:execute", effect_basis=PREFIX+"managed_pending_product:effect_basis",
        effect_reader=PREFIX+"managed_pending_product:read_effect",
        managed_migrated=True, managed_capability_group="voting_control",
        actor_dependencies=("actor federation membership, live proposal and vote record",)),
    "cast_galactic_vote": ProductAction(
        "cast_galactic_vote", "diplomacy", "cast_vote_command",
        "银河共同体表决", "Vote in the Galactic Community",
        "为该帝国对当前议案表明支持、反对或弃权。", "Support, oppose or abstain on a current resolution for this empire.",
        route="windows_managed_pending", operation="cast_galactic_vote",
        native_class="CCastVoteCommand", quote=PREFIX+"managed_pending_product:query",
        runtime_entry=PREFIX+"managed_pending_product:execute", effect_basis=PREFIX+"managed_pending_product:effect_basis",
        effect_reader=PREFIX+"managed_pending_product:read_effect",
        managed_migrated=True, managed_capability_group="voting_control",
        actor_dependencies=("actor community membership and exact floor/proposed resolution stance",)),
    "end_senate_session": _senate_action(
        "end_senate_session", "end_senate_session_command", "CEndSenateSessionCommand",
        "提前结束会期", "End Senate session early"),
    "freeze_galactic_proposal": _senate_action(
        "freeze_galactic_proposal", "freeze_proposed_resolution_command", "",
        "冻结银河共同体提案", "Freeze a Galactic Community proposal"),
    "borrow_galactic_diplomatic_weight": _senate_action(
        "borrow_galactic_diplomatic_weight", "borrow_diplo_weight_for_resolution_command",
        "CBorrowDiploWeightForResolutionCommand", "借用外交权重", "Borrow diplomatic weight"),
    "veto_galactic_proposal": _senate_action(
        "veto_galactic_proposal", "veto_resolution_command", "CVetoResolutionCommand",
        "否决银河共同体提案", "Veto a Galactic Community proposal"),
    QUEUED_GALACTIC_STANCE: ProductAction(
        QUEUED_GALACTIC_STANCE, "diplomacy", "support_proposed_resolution_command",
        "表态银河共同体排队议案", "Take a stance on a queued resolution",
        "支持、反对或撤回对当前排队议案的表态。",
        "Support, oppose or withdraw your stance on an exact resolution in the proposal queue.",
        route="windows_managed_pending", operation="cast_galactic_vote",
        managed_capability_group="voting_control", native_commands=tuple(QUEUED_GALACTIC_COMMAND_CLASSES),
        quote=PREFIX+"managed_pending_product:query", runtime_entry=PREFIX+"managed_pending_product:execute",
        effect_basis=PREFIX+"queued_galactic_stance:effect_basis",
        effect_reader=PREFIX+"queued_galactic_stance:read_effect",
        presets=(), builds=(WINDOWS_461, WINDOWS_462), desktop_hide_until_supported=True,
        actor_dependencies=("actor community membership and exact proposed resolution stance",)),
    WITHDRAW_GALACTIC_PROPOSAL: ProductAction(
        WITHDRAW_GALACTIC_PROPOSAL, "diplomacy", "withdraw_proposed_resolution_command",
        "撤回银河共同体提案", "Withdraw Galactic Community proposal",
        "从提案队列撤回本国发起的一项决议。",
        "Withdraw one of this empire's own resolutions from the proposal queue.",
        native_class="CWithdrawProposedResolutionCommand",
        route="windows_managed_pending", operation="cast_galactic_vote",
        managed_capability_group="voting_control", quote=PREFIX+"managed_pending_product:query", runtime_entry=PREFIX+"managed_pending_product:execute",
        effect_basis=PREFIX+"queued_galactic_stance:withdraw_basis",
        effect_reader=PREFIX+"queued_galactic_stance:read_withdrawal",
        presets=(), builds=(WINDOWS_461, WINDOWS_462), desktop_hide_until_supported=True,
        actor_dependencies=("actor community membership and ownership of the exact queued resolution",)),
    "propose_diplomatic_action": ProductAction(
        "propose_diplomatic_action", "diplomacy", "diplo_action_propose_command",
        "发起外交行动", "Initiate a diplomatic action",
        "按当前报价发起协定、保证、边界操作或设立使馆。",
        "Propose an agreement, guarantee, border change or embassy using a current quote.",
        native_class="CDiploActionProposeCommand", semantic_model="DiplomaticProposalTarget",
        binding_builder=PREFIX + "player_diplomacy:bindings",
        candidate_source=PREFIX + "player_diplomacy:candidates",
        effect_basis=PREFIX + "player_diplomacy_receipts:effect_basis",
        effect_reader=PREFIX + "player_diplomacy_receipts:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_461, WINDOWS_462), presets=(),
        semantic_candidate_filters=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor, contacted recipient, exact proposal type and native eligibility",),
    ),
    "join_galactic_community": ProductAction(
        "join_galactic_community", "diplomacy", "join_community_command",
        "加入银河共同体", "Join the Galactic Community", "加入银河共同体。", "Join the Galactic Community when the current game permits it.",
        native_class="CJoinCommunityCommand", semantic_model="CommunityMembershipTarget",
        binding_builder=PREFIX + "community_membership:bindings",
        candidate_source=PREFIX + "community_membership:candidates",
        effect_basis=PREFIX + "community_membership:effect_basis",
        effect_reader=PREFIX + "community_membership:read_effect",
        actor_field="country", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True, native_resource_quote=True,
        actor_dependencies=("current community membership, authenticated player, and native eligibility",),
    ),
    "leave_galactic_community": ProductAction(
        "leave_galactic_community", "diplomacy", "leave_community_command",
        "退出银河共同体", "Leave the Galactic Community", "退出银河共同体。", "Leave the Galactic Community when the current game permits it.",
        native_class="CLeaveCommunityCommand", semantic_model="CommunityMembershipTarget",
        binding_builder=PREFIX + "community_membership:bindings",
        candidate_source=PREFIX + "community_membership:candidates",
        effect_basis=PREFIX + "community_membership:effect_basis",
        effect_reader=PREFIX + "community_membership:read_effect",
        actor_field="country", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True, native_resource_quote=True,
        actor_dependencies=("current community membership, authenticated player, and native eligibility",),
    ),
    "negotiate_subject_agreement": ProductAction(
        "negotiate_subject_agreement", "diplomacy", "diplo_action_propose_command",
        "协商附庸外交权", "Negotiate subject diplomacy",
        "提议修改生效协议中附庸的外交和表决权。对方收到提案与条款生效分别确认。",
        "Propose a change to the subject's diplomatic and voting rights in an active agreement.",
        native_class="CDiploActionProposeCommand", semantic_model="SubjectTermsTarget",
        binding_builder=PREFIX + "subject_terms:bindings",
        candidate_source=PREFIX + "subject_terms:candidates",
        effect_basis=PREFIX + "subject_terms:effect_basis",
        effect_reader=PREFIX + "subject_terms:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        native_resource_quote=True, declared_risk="destructive_state_change",
        actor_dependencies=("exact active agreement, parties, current terms and current native eligibility",),
    ),
    "propose_subject_agreement": ProductAction(
        "propose_subject_agreement", "diplomacy", "diplo_action_propose_command",
        "提出附属协议", "Propose subjugation",
        "按游戏初始条款向对方提出附属协议，分别确认发出与生效。",
        "Propose subjugation in either direction using the game's initial terms. Track the offer separately from an active agreement.",
        native_class="CDiploActionProposeCommand", semantic_model="SubjectProposalTarget",
        binding_builder=PREFIX + "subject_relationship:bindings",
        candidate_source=PREFIX + "subject_relationship:candidates",
        effect_basis=PREFIX + "subject_relationship:effect_basis",
        effect_reader=PREFIX + "subject_relationship:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        native_resource_quote=True, declared_risk="destructive_state_change",
        actor_dependencies=("contacted counterpart, subject direction and current native eligibility",),
    ),
    "change_subject_relationship": ProductAction(
        "change_subject_relationship", "diplomacy", "diplo_action_propose_command",
        "解除附庸关系", "Release a subject or request independence",
        "宗主解除指定附庸，或附庸向宗主请求独立；请求记录与实际独立分别确认。",
        "Release the selected subject or request release from its overlord. Requests and independence have separate receipts.",
        native_class="CDiploActionProposeCommand", semantic_model="SubjectRelationshipTarget",
        binding_builder=PREFIX + "subject_relationship:bindings",
        candidate_source=PREFIX + "subject_relationship:candidates",
        effect_basis=PREFIX + "subject_relationship:effect_basis",
        effect_reader=PREFIX + "subject_relationship:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        native_resource_quote=True, declared_risk="destructive_state_change",
        actor_dependencies=("exact active subject agreement, its parties and current native eligibility",),
    ),
    "change_federation_association": ProductAction(
        "change_federation_association", "diplomacy", "diplo_action_propose_command",
        "处理联邦准成员关系", "Change federal association",
        "申请、提议、撤销或结束联邦准成员关系。",
        "Request, offer, revoke, or end association with a federation.",
        native_class="CDiploActionProposeCommand", semantic_model="FederationAssociationTarget",
        binding_builder=PREFIX + "federation_association:bindings",
        candidate_source=PREFIX + "federation_association:candidates",
        effect_basis=PREFIX + "federation_association:effect_basis",
        effect_reader=PREFIX + "federation_association:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        actor_dependencies=("federation membership, associate identity, native proposal eligibility",),
    ),
    **{name: ProductAction(
        name, "diplomacy", "diplo_action_propose_command", zh, en, detail_zh, detail_en,
        native_class="CDiploActionProposeCommand", semantic_model=model,
        binding_builder=PREFIX + "subject_pacts:bindings",
        candidate_source=PREFIX + "subject_pacts:candidates",
        effect_basis=PREFIX + "subject_pacts:effect_basis",
        effect_reader=PREFIX + "subject_pacts:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        declared_risk="destructive_state_change",
        actor_dependencies=(dependency,),
    ) for name, model, zh, en, detail_zh, detail_en, dependency in (
        ("ask_to_leave_federation", "FederationReleaseRequestTarget", "申请退出联邦", "Request to leave federation",
         "请现任主席批准退出。提议送达不代表已经退出。", "Ask the current president for permission to leave. Sending a request does not end membership.", "current federation and president"),
        ("change_waystation_pact", "WaystationPactTarget", "驿站协定", "Waystation pact",
         "向有驿站网络的帝国提议或终止驿站协定。", "Propose or end a waystation pact.", "waystation network and pact"),
        ("change_imperial_council", "ImperialCouncilTarget", "帝国理事会席位", "Imperial Council seats",
         "任命或撤换一名帝国理事会成员。", "Appoint or remove an Imperial Council member.", "emperor and council membership"),
        ("request_imperium_membership", "JoinImperiumTarget", "申请加入银河帝国", "Request to join the Galactic Imperium",
         "向现任皇帝提出加入申请。", "Ask the current Emperor to join the Imperium.", "emperor and imperium membership"),
        ("reveal_presence", "RevealPresenceTarget", "揭示存在", "Reveal presence",
         "向观测中的前超光速文明公开本国存在，可能造成文化冲击。", "Reveal our presence to the observed civilization. This may cause culture shock.", "owned observation post and awareness"),
        ("change_pre_ftl_trade", "PreFTLTradeTarget", "前超光速贸易", "Pre-FTL trade",
         "提议或终止与观测对象的贸易。", "Offer or end trade with an observed civilization.", "owned observation post and trade pact"),
        ("change_pre_ftl_enlightenment", "EnlightenmentTarget", "前超光速启蒙", "Pre-FTL enlightenment",
         "提议或停止社会启蒙、公开技术启蒙。", "Offer or stop societal or open technological enlightenment.", "owned observation post and enlightenment pact"),
        ("change_ideological_rivalry", "IdeologicalRivalryTarget", "意识形态宿敌", "Ideological rivalry",
         "与另一意识形态的领导国建立或结束宿敌关系。",
         "Declare or end a rivalry with another ideology’s custodian.", "two distinct ideology custodians"),
        ("invite_adopt_ideology", "IdeologyInvitationTarget", "邀请采纳意识形态", "Invite to adopt ideology",
         "邀请对方采纳本国的意识形态。", "Invite another empire to adopt our ideology.", "current ideology and contact"),
        ("support_subject_independence", "IndependenceSupportTarget", "支持附庸独立", "Support independence",
         "支持或撤回对另一帝国附庸独立的支持。", "Support a foreign subject’s independence or withdraw support.",
         "third-country subject and support"),
        ("change_secret_fealty", "SecretFealtyTarget", "秘密效忠", "Secret fealty",
         "向其他帝国秘密效忠、邀请效忠或终止该关系。", "Pledge, request, or end secret fealty.",
         "current subject, overlord and third-country diplomatic relationship"),
        ("change_subject_integration", "SubjectIntegrationTarget", "整合附庸", "Integrate a subject",
         "启动或取消对本国附庸的整合。完成整合会使附庸不再独立存在。",
         "Start or cancel integration. Completing integration absorbs the subject empire.", "owned subject and integration"),
    )},
    **{name: ProductAction(
        name, "diplomacy", "diplo_action_propose_command", zh, en, detail_zh, detail_en,
        native_class="CDiploActionProposeCommand", semantic_model=model,
        binding_builder=PREFIX + "resource_trade:bindings",
        candidate_source=PREFIX + "resource_trade:candidates",
        effect_basis=PREFIX + "resource_trade:effect_basis",
        effect_reader=PREFIX + "resource_trade:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        actor_dependencies=("contact, trade parties and current native eligibility",),
    ) for name, model, zh, en, detail_zh, detail_en in (
        ("offer_trade_deal", "OfferTradeDealTarget", "提出资源交易", "Offer a resource trade",
         "向对方一次性或按月转让指定资源。", "Offer a one-time or monthly resource transfer."),
        ("cancel_trade_deal", "CancelTradeDealTarget", "取消资源交易", "Cancel a resource trade",
         "终止与指定帝国的现有交易。", "End an existing deal with the selected empire."),
    )},
    "change_diplomatic_relationship": ProductAction(
        "change_diplomatic_relationship", "diplomacy", "diplo_action_propose_command",
        "调整双边外交关系", "Change a bilateral diplomatic relationship",
        "侮辱、宣布或结束宿敌关系。", "Send an insult, declare rivalry, or end rivalry with a contacted empire.",
        native_class="CDiploActionProposeCommand", semantic_model="DiplomaticRelationshipTarget",
        binding_builder=PREFIX + "player_diplomacy:bindings",
        candidate_source=PREFIX + "player_diplomacy:candidates",
        effect_basis=PREFIX + "player_diplomacy_receipts:effect_basis",
        effect_reader=PREFIX + "player_diplomacy_receipts:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        actor_dependencies=("contacted recipient, current rivalry and native eligibility",),
    ),
    "end_diplomatic_agreement": ProductAction(
        "end_diplomatic_agreement", "diplomacy", "diplo_action_propose_command",
        "终止外交协定", "End a diplomatic agreement",
        "终止与指定帝国当前生效的协定、独立保证或使馆。", "End an active treaty, independence guarantee, or embassy with the selected empire.",
        native_class="CDiploActionProposeCommand", semantic_model="EndDiplomaticAgreementTarget",
        binding_builder=PREFIX + "player_diplomacy:bindings",
        candidate_source=PREFIX + "player_diplomacy:candidates",
        effect_basis=PREFIX + "player_diplomacy_receipts:effect_basis",
        effect_reader=PREFIX + "player_diplomacy_receipts:read_effect",
        actor_field="diplomatic_proposal", scope_suffix=True, builds=(WINDOWS_462,), presets=(),
        semantic_candidate_filters=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor, active bilateral agreement and native eligibility",),
    ),
    "assign_diplomatic_leader": ProductAction(
        "assign_diplomatic_leader", "diplomacy", "assign_leader_command",
        "指派外交领袖", "Assign a diplomatic leader",
        "指派特使处理关系或首次接触，或派官员代表帝国参与联邦或银河共同体。",
        "Assign an envoy to relations or first contact, or send an official as a federation or galactic delegate.",
        native_class="CAssignLeaderCommand", semantic_model="DiplomaticLeaderTarget",
        binding_builder=PREFIX + "player_diplomacy:bindings",
        candidate_source=PREFIX + "player_diplomacy:candidates",
        effect_basis=PREFIX + "player_diplomacy_receipts:effect_basis",
        effect_reader=PREFIX + "player_diplomacy_receipts:read_effect",
        actor_field="object_country.leader", scope_suffix=True, builds=(WINDOWS_461, WINDOWS_462), presets=(),
        semantic_candidate_filters=True,
        optional_parameters=("destination_id",), desktop_hide_until_supported=True,
        actor_dependencies=("owned leader, current diplomatic destination and native reassignment eligibility",),
    ),
    "select_event_option": ProductAction(
        "select_event_option", "diplomacy", "select_player_event_option",
        "选择事件选项", "Choose an event option",
        "按已授权的类别选择当前事件中选项。报价列明已知、条件与隐藏效果。", "Choose an available option in an authorized category. The quote discloses known, conditional and hidden effects.",
        native_class="CSelectEventOptionCommand", route="windows_player_events",
        candidate_source="iag.platform.player_event_windows:prepare_event_window",
        quote=PREFIX + "windows_player_events:query", runtime_entry=PREFIX + "windows_player_events:execute",
        authorization_group="player_event_categories", category_catalog=PREFIX + "event_product:category_grants",
        presets=(), builds=WINDOWS_PLAYER_BUILDS, actor_dependencies=('actor open events and known effects; host global pause; actor category grants; managed human=-1',), managed_migrated=True, managed_capability_group='event_control'),
}


_FLEET_ACTOR_DEPENDENCIES378 = {
    "set_home_base": "actor-owned template manager entry and exact owned destination starbase",
    "create_fleet": "exact actor-owned ship and its current owned fleet membership",
    "transfer_ships": "actor-owned destination fleet and each selected owned ship with current fleet membership",
    "disband_fleet": "exact actor-owned fleet and its current ship membership",
    "overwrite_fleet_template": "actor-owned template, linked owned fleet and its observed design/stage composition",
    "add_fleet_template_ship": "actor-owned template manager entry, owned design catalog, valid growth stage and requested quota count",
    "remove_fleet_template_ship": "actor-owned template, exact design/stage quota and sufficient current quantity",
    "retrofit_template_design": "actor-owned template with a positive source quota and owned source/destination designs at valid growth stages",
    "split_fleet_template": "actor-owned template, linked fleet and current ships exceeding matching design/stage quotas",
    "upgrade_defense_platforms": "actor-owned starbase, its platform ships and current actor-paid upgrade queue",
}

# Preserve the original SESSION_PROXY evidence/risk without qualifying Native.
_FLEET_HISTORICAL_RISKS378 = {
    "add_fleet_template_ship": "state_change",
    "remove_fleet_template_ship": "destructive_state_change",
}




from .governance_local_t378_targets import descriptor_rows as _governance_local_rows
_GOVERNANCE_LOCAL_CLASSES = {'set_automated_development_command': 'CSetAutomatedDevelopmentCommand', 'set_pending_colony_designation_command': 'CSetPendingColonyDesignationCommand', 'create_sector_command': 'CCreateSectorCommand', 'add_to_sector_command': 'CAddToSectorCommand', 'remove_from_sector_command': 'CRemoveFromSectorCommand', 'toggle_auto_expand_sector_command': 'CToggleAutoExpandSectorCommand', 'move_sector_capital_command': 'CMoveSectorCapitalCommand', 'delete_sector_command': 'CDeleteSectorCommand', 'move_capital_command': 'CMoveCapitalCommand'}
for _local_row in _governance_local_rows():
    PRODUCT_ACTIONS[_local_row["action_type"]] = ProductAction(
        **_local_row, native_class=_GOVERNANCE_LOCAL_CLASSES[_local_row["command"]],
        semantic_family="local_governance", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), scope_suffix=True, default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_quote_totals_pending=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor-owned colony/sector/ship; Native IsValid",))


from .identity_actions_t378_followup import descriptor_rows as _identity_rows, READY_ACTIONS as _IDENTITY_READY
_IDENTITY_CLASSES = {'change_fleet_name_command': 'CChangeFleetNameCommand', 'change_ship_name_command': 'CChangeShipNameCommand', 'change_planet_name_command': 'CChangePlanetNameCommand', 'rename_system_command': 'CRenameSystemCommand', 'change_leader_name_command': 'CChangeLeaderNameCommand', 'rename_country_command': 'CRenameCountryCommand', 'rename_species_command': 'CRenameSpeciesCommand', 'change_army_name_command': 'CChangeArmyNameCommand', 'set_sector_name_command': 'CSetSectorNameCommand', 'change_faction_name_command': 'CChangeFactionNameCommand', 'change_ruler_titles_command': 'CChangeRulerTitlesCommand', 'change_council_position_titles_command': 'CChangeCouncilPositionTitlesCommand', 'set_waystation_network_name_command': 'CSetWasystationNetworkNameCommand'}
for _identity_row in _identity_rows():
    PRODUCT_ACTIONS[_identity_row["action_type"]] = ProductAction(
        **_identity_row, native_class=_IDENTITY_CLASSES[_identity_row["command"]],
        semantic_family="identity_names", semantic_candidate_filters=True,
        builds=(WINDOWS_462,) if _identity_row["action_type"] in _IDENTITY_READY else (),
        presets=(), scope_suffix=True, default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_quote_totals_pending=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current saved reference and current engine command predicate",))

_SPECIES378 = (
    ("set_species_rights", "set_species_right_command", "CSetSpeciesRightCommand", "SetSpeciesRightsTargetT378", "复制物种权利", "Copy species rights",
     "把本国来源物种的整套当前权利复制给本国目标物种。", "Copy the complete current rights of an owned source species to an owned target."),
    ("set_default_species_rights", "set_default_species_right_command", "CSetDefaultSpeciesRightCommand", "SetDefaultSpeciesRightsTargetT378", "复制默认物种权利", "Copy default species rights",
     "把本国来源物种的整套当前权利设为本国默认权利。", "Copy an owned source species complete current rights to the actor default."),
    ("reset_species_rights", "reset_species_rights_command", "CResetSpeciesRightsCommand", "ResetSpeciesRightsTargetT378", "重置物种权利", "Reset species rights",
     "将本国非主体物种的独立权利重置为当前默认权利。", "Reset an owned nonprimary species explicit rights to the current actor default."),
    ("set_default_species", "set_default_species_command", "CSetDefaultSpeciesCommand", "SetDefaultSpeciesTargetT378", "设置首选物种变体", "Set preferred species variant",
     "将本国物种设为其基础物种家族的首选变体。", "Select an owned species as the preferred variant of its base species family."),
    ("set_ai_robot_settings", "set_ai_robot_settings_command", "CSetAiRobotSettingsCommand", "AiRobotSettingsTargetT378", "设置机器人建设参数", "Set robot construction settings",
     "设置本国机器人建造开关及两个原生定点数参数。", "Set the actor robot construction flag and both native fixed-point settings."),
)
for action, command, native_class, model, zh, en, description_zh, description_en in _SPECIES378:
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "economy", command, zh, en, description_zh, description_en,
        native_class=native_class, semantic_model=model, semantic_candidate_filters=True,
        semantic_family="species_rights", actor_field="country",
        parameters=PREFIX+"species_actions_t378:parameters",
        candidate_source=PREFIX+"species_actions_t378:candidates",
        binding_builder=PREFIX+"species_actions_t378:bindings",
        effect_basis=PREFIX+"species_actions_t378:basis",
        effect_reader=PREFIX+"species_actions_t378:read_effect",
        builds=(WINDOWS_462,), presets=(), scope_suffix=True, default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=True, desktop_quote_totals_pending=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor-owned full species references; complete current source configuration; Native IsValid",))

_ARTIFACT378 = (
    ("activate_relic", "activate_relic_command", "ActivateRelicTarget", "激活遗珍", "Activate relic", "country"),
    ("artifact_action", "artifact_action_command", "ArtifactActionTarget", "文物行动", "Artifact action", "country"),
    ("activate_astral_action", "activate_astral_action_command", "ActivateAstralActionTarget", "激活星界行动", "Activate astral action", "country"),
    ("activate_accord", "activate_accord_command", "ActivateAccordTarget", "激活协定", "Activate accord", "object_country.relation"),
)
for action, command, model, zh, en, actor in _ARTIFACT378:
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "economy", command, zh, en,
        "对本国当前目标执行指定行动；当前Native决定资格与费用，回执读取声明的修正、旗标或协定激活日期。",
        "Activate the selected definition using current Native eligibility, prices and declared save effects.",
        native_class=command, actor_field=actor, semantic_model=model,
        semantic_family="science_exploration", semantic_candidate_filters=True,
        authorization_group="artifact_operations", declared_risk="irreversible_state_change",
        builds=(WINDOWS_462,), presets=(), default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        native_resource_quote=True,
        actor_dependencies=("current owned actor/target and current Native IsValid",),
        candidate_source=PREFIX+"artifact_actions_t378:candidates",
        binding_builder=PREFIX+"artifact_actions_t378:bindings",
        effect_basis=PREFIX+"artifact_actions_t378:basis",
        effect_reader=PREFIX+"artifact_actions_t378:read_effect")

_SCIENCE_NEXT378 = (
    ("unlock_exhibit", "unlock_exhibit", "CUnlockExhibitCommand", "UnlockExhibitTarget",
     "解锁展品", "Unlock exhibit", "state_change"),
    ("toggle_exhibit", "toggle_activate_exhibit", "", "ToggleExhibitTarget",
     "启停展品", "Set exhibit activation", "state_change"),
    ("sell_specimen", "sell_specimen", "CSellSpecimenCommand", "SellSpecimenTarget",
     "出售标本", "Sell specimen", "destructive_state_change"),
    ("store_specimen", "move_specimen_to_storage", "CMoveSpecimenToStorageCommand", "StoreSpecimenTarget",
     "标本入库", "Store specimen", "state_change"),
    ("display_specimen", "move_specimen_from_storage", "CMoveSpecimenFromStorageCommand", "DisplaySpecimenTarget",
     "标本出库陈列", "Display stored specimen", "state_change"),
)
for action, command, native_class, model, zh, en, risk in _SCIENCE_NEXT378:
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "economy", command, zh, en,
        "对本国当前标本执行指定操作；资格与报价由当前Native决定，回执读取声明的展品或容器变化。",
        "Act on a current owned archive specimen using Native eligibility, prices and declared save effects.",
        native_class=native_class, actor_field="country", semantic_model=model,
        semantic_candidate_filters=True, semantic_family="science_exploration",
        authorization_group="archive_operations", declared_risk=risk,
        builds=(WINDOWS_462,), presets=(), default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        native_resource_quote=True,
        actor_dependencies=("current owned archive member and current Native IsValid",),
        candidate_source=PREFIX+"science_next_actions_t378:candidates",
        binding_builder=PREFIX+"science_next_actions_t378:bindings",
        effect_basis=PREFIX+"science_next_actions_t378:basis",
        effect_reader=PREFIX+"science_next_actions_t378:read_effect")

_FLEET_MANAGER378 = (
    ("set_home_base", "set_home_base_command", "SetHomeBaseTargetT378", "owner", "设置母港", "Set fleet home base", False),
    ("create_fleet", "create_fleet_command", "CreateFleetFromShipTargetT378", "object_roles.owned.ship", "从舰船创建舰队", "Create fleet from selected ship", False),
    ("transfer_ships", "move_ships_to_fleet_command", "TransferShipsTargetT378", "country", "调动舰船编组", "Transfer selected ships", False),
    ("disband_fleet", "disband_fleets_command", "DisbandFleetTargetT378", "country", "解散舰队", "Disband selected fleet", False),
    ("overwrite_fleet_template", "overwrite_fleet_template_command", "FleetManagerTemplateTargetT378", "country", "按实舰覆盖模板", "Use actual fleet composition", False),
    ("add_fleet_template_ship", "add_design_to_fleet_template_command", "FleetTemplateQuantityTargetT378", "country", "增加模板配额", "Increase template quantity", True),
    ("remove_fleet_template_ship", "remove_design_from_fleet_template_command", "FleetTemplateQuantityTargetT378", "object_roles.owned.fleet_template", "减少模板配额", "Decrease template quantity", True),
    ("retrofit_template_design", "retrofit_design_from_fleet_template", "RetrofitTemplateTargetT378", "object_roles.owned.fleet_template", "替换模板设计", "Retrofit template design", True),
    ("split_fleet_template", "split_fleet_template_command", "FleetManagerTemplateTargetT378", "country", "拆出超额舰船", "Split ships exceeding template quotas", True),
    ("upgrade_defense_platforms", "defensive_platforms_upgrade_design", "UpgradeDefensePlatformsTargetT378", "country", "升级防御平台", "Queue defense platform upgrades", True),
)
for action, command, model, actor, zh, en, composition in _FLEET_MANAGER378:
    module = "fleet_composition_t378_actions" if composition else "fleet_manager_t378_actions"
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "military", command, zh, en,
        "按本国当前舰船、舰队与模板绑定执行指定编组操作，回执核对声明的变化。", en,
        native_class="", actor_field=actor, semantic_model=model, semantic_candidate_filters=True,
        semantic_family="fleet_manager",
        authorization_group="fleet_disband_irreversible" if action == "disband_fleet" else "fleet_management",
        declared_risk=_FLEET_HISTORICAL_RISKS378.get(
            action, "irreversible_state_change" if action == "disband_fleet" else "state_change"),
        historical_backend_verification=(
            (("session_proxy", "paired_capture"),) if action in _FLEET_HISTORICAL_RISKS378 else ()),
        builds=(WINDOWS_462,), presets=(), default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(), desktop_hide_until_supported=True,
        native_resource_quote=True, desktop_price_evidence_pending=True,
        candidate_source=PREFIX+module+":candidates", parameters=PREFIX+module+":parameters",
        binding_builder=PREFIX+module+":bindings", effect_basis=PREFIX+module+":basis",
        effect_reader=PREFIX+module+":read_effect",
        actor_dependencies=(_FLEET_ACTOR_DEPENDENCIES378[action], "managed scope not migrated"),
        managed_migrated=True)

_MEGA_ACTOR_DEPENDENCIES378 = {
    "build_megastructure": "actor-owned construction fleet, exact system/optional planet placement, fixed coordinates and current structure definition",
    "upgrade_megastructure": "actor-owned current megastructure, selected next structure definition and paying country",
    "dismantle_megastructure": "actor-owned current megastructure and its current dismantling state",
    "abort_dismantle_megastructure": "actor-owned megastructure with an observed active dismantling process",
    "build_megastructure_module": "actor-owned megastructure, exact slot and selected module definition",
    "dismantle_megastructure_module": "actor-owned megastructure and exact slot containing the expected current module",
    "overclock_megastructure": "actor-owned megastructure, selected overclock definition and paying country",
    "terraform_fleet": "actor-owned fleet, exact target planet and current Native order eligibility",
}

_MEGA378 = (
    ("build_megastructure", "build_megastructure_command", "CBuildMegaStructureCommand",
     "BuildMegastructureTarget", "object_roles.owned.fleet", "建造巨构", "Build megastructure", "state_change"),
    ("upgrade_megastructure", "upgrade_megastructure_command", "",
     "UpgradeMegastructureTarget", "paying_country", "升级巨构", "Upgrade megastructure", "state_change"),
    ("dismantle_megastructure", "dismantle_megastructure_command", "CDismantleMegastructureCommand",
     "DismantleMegastructureTarget", "actor", "拆除巨构", "Dismantle megastructure", "destructive_state_change"),
    ("abort_dismantle_megastructure", "abort_dismantle_megastructure_command", "CAbortDismantleMegastructureCommand",
     "AbortDismantleMegastructureTarget", "actor", "停止拆除巨构", "Abort megastructure dismantling", "state_change"),
    ("build_megastructure_module", "build_megastructure_module_command", "",
     "BuildMegastructureModuleTarget", "object_country.megastructure", "建造巨构模块", "Build megastructure module", "state_change"),
    ("dismantle_megastructure_module", "dismantle_megastructure_module_command", "",
     "DismantleMegastructureModuleTarget", "object_country.megastructure", "拆除巨构模块", "Dismantle megastructure module", "destructive_state_change"),
    ("overclock_megastructure", "overclock_megastructure_command", "",
     "OverclockMegastructureTarget", "paying_country", "切换巨构超频", "Set megastructure overclock", "state_change"),
    ("terraform_fleet", "terraform_fleet_command", "CTerraformFleetCommand",
     "TerraformFleetTarget", "object_roles.owned.fleet", "舰队环境改造", "Order fleet terraforming", "state_change"),
)
for action, command, native_class, model, actor, zh, en, risk in _MEGA378:
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "economy", command, zh, en,
        "对本国当前目标发出指定操作，资格及报价使用当前游戏校验，结果读取声明的存档字段。",
        "Act on a current owned target using current Native validation and declared save effects.",
        native_class=native_class, actor_field=actor, semantic_model=model,
        semantic_candidate_filters=True, semantic_family="megastructures",
        authorization_group="megastructure_operations", declared_risk=risk,
        builds=(WINDOWS_462,), presets=(), default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        native_resource_quote=True,
        actor_dependencies=(_MEGA_ACTOR_DEPENDENCIES378[action], "managed scope not migrated"),
        managed_migrated=True,
        parameters=PREFIX+"megastructure_actions_t378:parameters",
        candidate_source=PREFIX+"megastructure_actions_t378:candidates",
        binding_builder=PREFIX+"megastructure_actions_t378:bindings",
        effect_basis=PREFIX+"megastructure_actions_t378:basis",
        effect_reader=PREFIX+"megastructure_actions_t378:read_effect")


from .construction_targets_t378 import descriptor_rows as _construction_rows
PRODUCT_ACTIONS.update({
    row["action_type"]: ProductAction(**row)
    for row in _construction_rows() if row["action_type"] != "replace_building"
})

# T-378 navigation family. Source recovery is not live qualification.
from .navigation_actions_t378_targets import descriptor_rows as _navigation378_rows
_NAVIGATION378_CLASSES = {
    "activate_cloaking": "",
    "active_reconnaissance_command": "CActiveReconnaissanceCommand",
    "assist_detection_command": "CAssistDetectionCommand",
    "fleet_cancel_orders": "CFleetCancelOrdersCommand",
    "fleet_cancel_order": "CFleetCancelOrderCommand",
    "deactivate_cloaking": "CDeactivateFleetCloakingCommand",
    "explore_bypass_command": "CExploreBypassCommand",
    "mia_command": "CGoMIACommand",
    "fleet_combat_emergency_ftl_command": "",
    "follow_command": "CFollowFleetCommand",
    "lock_bypass_command": "CLockBypassCommand",
    "fleet_fly_to_coordinates": "CFleetFlyToCoordinatesCommand",
    "fleet_orbit_planet": "CFleetOrbitPlanetCommand",
    "set_fleet_automation_default_command": "CSetFleetAutomationDefaultCommand",
    "switch_fleet_stance_command": "CSwitchFleetStanceCommand",
    "set_force_evasive_pathfinding_command": "CSetForceEvasivePathfindingCommand",
    "switch_space_fauna_growth_stance_command": "CSwitchSpaceFaunaGrowthStanceCommand",
    "switch_mission_command": "CSwitchMissionCommand",
    "use_bypass_command": "CUseBypassCommand",
    "fleet_land_armies_command": "CFleetLandArmiesCommand",
}
for _navigation378 in _navigation378_rows():
    PRODUCT_ACTIONS[_navigation378["action_type"]] = ProductAction(
        **_navigation378, native_class=_NAVIGATION378_CLASSES[_navigation378["command"]],
        semantic_family="navigation_actions_t378", semantic_candidate_filters=True,
        # These two operations had paired packet captures before T-378.
        # Their old wire targets do not qualify the new queued Native targets;
        # _described_action_spec retains evidence per backend and enables none.
        historical_backend_verification=(
            (("session_proxy", "paired_capture"),)
            if _navigation378["action_type"] in ("move_fleet_to_coordinate", "land_armies")
            else ()),
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True,
        scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current full fleet controller; saved visible target; Native IsValid",))

_SCIENCE378 = (
    ("auto_research", "auto_research_technology_command", "CAutoResearchTechnologyCommand",
     "AutoResearchTarget", "country", "切换自动科研", "Set automatic research", "state_change"),
    ("cancel_special_project", "cancel_project_command", "",
     "CancelSpecialProjectTarget", "country", "取消特殊项目研究", "Cancel special project research", "state_change"),
    ("leave_archaeological_site", "leave_archaeological_site_command", "CLeaveArchaeologicalSiteCommand",
     "LeaveArchaeologicalSiteTarget", "object_country.archaeological_site", "退出考古发掘", "Leave archaeological excavation", "state_change"),
    ("configure_auto_buy", "update_auto_buy_settings", "CUpdateAutoBuySettingsCommand",
     "ConfigureAutoBuyTarget", "country", "设置自动采购", "Configure automatic specimen purchasing", "state_change"),
    ("configure_auto_culling", "update_auto_culling_settings", "CUpdateAutoCullSettingsCommand",
     "ConfigureAutoCullingTarget", "country", "设置类别自动淘汰", "Configure automatic category culling", "destructive_state_change"),
)
for action, command, native_class, model, actor, zh, en, risk in _SCIENCE378:
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "economy", command, zh, en,
        "使用本国当前目标与游戏原生资格判定，保存回执只读取所声明的设置或队列变化。",
        "Use current owned targets and Native eligibility; reconcile the declared setting or queue change.",
        native_class=native_class, actor_field=actor, semantic_model=model,
        semantic_candidate_filters=True, semantic_family="science_exploration",
        authorization_group="science_governance", declared_risk=risk,
        builds=(WINDOWS_462,), presets=(), default_enabled=False,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        native_resource_quote=True,
        actor_dependencies=("current own country or current owned excavator fleet; current Native IsValid",),
        candidate_source=PREFIX+"science_actions_t378:candidates",
        binding_builder=PREFIX+"science_actions_t378:bindings",
        effect_basis=PREFIX+"science_actions_t378:basis",
        effect_reader=PREFIX+"science_actions_t378:read_effect")


def department_actions():
    return {key: value for key, value in PRODUCT_ACTIONS.items() if value.route == "windows_department"}


def desktop_applications():
    groups = {}
    for action, entry in PRODUCT_ACTIONS.items():
        if not entry.builds:
            continue
        domain = "general" if entry.route == "windows_player_events" else entry.role
        groups.setdefault((entry.application, domain), []).append(action)
    return tuple((app, role, tuple(actions)) for (app, role), actions in groups.items())


def edition_features(evidence_by_action):
    """Produce declarations only for separately verified, content-hashed evidence."""
    result = []
    for action, evidence_ids in evidence_by_action.items():
        entry = PRODUCT_ACTIONS[action]
        if not entry.builds:
            raise ValueError("The selected action does not have an eligible product build")
        if not evidence_ids:
            raise ValueError("An Edition feature requires evidence IDs")
        result.append({"action": action, "level": "test_instance", "evidence": list(evidence_ids),
                       "qualification": "department_candidate_current_quote_planbook_scheduler_broker_runtime_save_receipt",
                       "authorization": {"action_type": action, "role": entry.role, "default_enabled": False}})
    return result


def authorization_catalog(supported, granted, reason, paused, language="en", *, build_id=None, edition_actions=None,
                          development_actions=()):
    supported, granted = set(supported), set(granted)
    edition_actions = supported if edition_actions is None else set(edition_actions)
    zh = str(language).lower().startswith("zh")
    actions = []
    grouped = {}
    for action, entry in PRODUCT_ACTIONS.items():
        read_only = not entry.builds or entry.category_catalog is not None
        available = not read_only and action in supported
        if read_only:
            qualification = "read_only"
        elif action in edition_actions:
            qualification = "edition"
        elif available and action in development_actions and build_id in entry.builds:
            qualification = "development_build"
        elif build_id not in entry.builds:
            qualification = "adapter_unsupported"
        else:
            qualification = entry.desktop_qualification_for(build_id)
        state = ("unsupported" if not available else "blocked" if reason else
                 "off" if action not in granted else "ready")
        row = {
            "action_type": action, "role": entry.role, "supported": available,
            "granted": not read_only and action in granted, "default_enabled": False,
            "name_key": entry.name_key, "description_key": entry.description_key,
            "name": entry.name_zh if zh else entry.name_en,
            "label": entry.name_zh if zh else entry.name_en,
            "description": entry.description_zh if zh else entry.description_en,
            "text": {"zh-CN": {"name": entry.name_zh, "description": entry.description_zh},
                     "en": {"name": entry.name_en, "description": entry.description_en}},
            "risk_class": entry.risk_class, "status": state,
            "reason": "edition_action_unavailable" if not available else reason,
            "capability": {"edition_action": action, "qualification": qualification,
                           "quote_totals_pending": entry.quote_totals_pending_for(build_id)},
        }
        if entry.desktop_price_evidence_pending and qualification != "edition" and build_id in entry.builds:
            row["capability"]["price_evidence_pending"] = True
        if available or not entry.desktop_hide_until_supported:
            # The desktop has a section per department. A permission family
            # such as science_governance is not itself a department.
            grouped.setdefault(entry.role, []).append(row)
        if not read_only:
            actions.append(row)
    names = {"economy": ("经济", "Economy"), "military": ("军事", "Military"), "diplomacy": ("外交", "Diplomacy")}
    groups = [{"department": role, "name": labels[0] if zh else labels[1],
               "name_key": f"role.{role}",
               "actions": grouped.get(role, [])}
              for role, labels in names.items()]
    presets = [{"id": key, "name": labels[0] if zh else labels[1],
                "defined_actions": [a for a, d in PRODUCT_ACTIONS.items() if key in d.presets],
                "action_types": [a for a, d in PRODUCT_ACTIONS.items() if key in d.presets and a in supported],
                "applied": False}
               for key, labels in (("conservative", ("保守", "Conservative")),
                                   ("standard", ("标准", "Standard")), ("all", ("全部", "All")))]
    return {"schema": "ogas.authorization_catalog.v1", "actions": actions, "groups": groups,
            "presets": presets, "default_enabled": False}


_GOVERNANCE378 = (
    ("select_council_agenda", "set_council_agenda_command", "CSetCouncilAgendaCommand", "SelectCouncilAgendaTargetT378", "country", "选择内阁议程", "Select council agenda", False),
    ("launch_council_agenda", "finish_agenda_command", "CFinishAgendaCommand", "LaunchCouncilAgendaTargetT378", "country", "启动内阁议程", "Launch council agenda", False),
    ("launch_council_agenda_early", "early_finish_agenda_command", "CEarlyFinishAgendaCommand", "EarlyLaunchCouncilAgendaTargetT378", "country", "提前启动内阁议程", "Launch council agenda early", True),
    ("ascend_colony", "increase_planetary_ascension_tier", "CIncreasePlanetaryAscensionTierCommand", "AscendColonyTargetT378", "object_country.colony", "提升殖民地飞升层级", "Ascend colony", True),
    ("set_situation_approach", "set_situation_approach_command", "CSetSituationApproachCommand", "SituationApproachTargetT378", "object_country.situation", "设置局势应对方式", "Set situation approach", True),
)
for action, command, native, model, actor, zh, en, priced in _GOVERNANCE378:
    PRODUCT_ACTIONS[action] = ProductAction(
        action, "economy", command, zh, en,
        "按当前本国对象和明确目标，由引擎判断资格，回执只核对声明效果。", en,
        native_class=native, semantic_model=model, actor_field=actor,
        semantic_candidate_filters=True, semantic_family="empire_governance",
        parameters=PREFIX+"empire_governance_t378:parameters",
        candidate_source=PREFIX+"empire_governance_t378:candidates",
        binding_builder=PREFIX+"empire_governance_t378:bindings",
        effect_basis=PREFIX+"empire_governance_t378:basis",
        effect_reader=PREFIX+"empire_governance_t378:read_effect",
        builds=(WINDOWS_462,), presets=(), default_enabled=False, scope_suffix=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        native_resource_quote=priced, desktop_quote_totals_pending=True,
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current owned country/colony/situation, current definition lookup and Native IsValid",))


PRODUCT_ACTIONS.update({
    "unlock_council_position": ProductAction(
        "unlock_council_position", "economy", "unlock_council_position_command",
        "解锁内阁岗位", "Unlock council position",
        "用当前类型定义解锁本国内阁岗位。", "Unlock an owned council position from a current type definition.",
        native_class="CUnlockCouncilPositionCommand", semantic_model="UnlockCouncilPositionTargetT378",
        semantic_family="council_governance", semantic_candidate_filters=True,
        parameters=PREFIX+"council_governance_t378:parameters",
        candidate_source=PREFIX+"council_governance_t378:candidates",
        binding_builder=PREFIX+"council_governance_t378:bindings",
        effect_basis=PREFIX+"council_governance_t378:basis",
        effect_reader=PREFIX+"council_governance_t378:read_effect",
        builds=(WINDOWS_462,), presets=(), default_enabled=False, scope_suffix=True,
        native_resource_quote=True, desktop_quote_totals_pending=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current actor government, current type definition and Native eligibility",)),
    "add_council_position": ProductAction(
        "add_council_position", "economy", "add_to_council_command",
        "向内阁岗位加入领袖", "Add leader to council position",
        "将本国领袖加入本国现存岗位；两边均核对当前归属。",
        "Add an owned leader to an owned existing seat, checking both current owners.",
        native_class="CAddToCouncilCommand", semantic_model="AddCouncilPositionTargetT378",
        actor_field="object_roles.owned.council_position:owned.leader",
        semantic_family="council_governance", semantic_candidate_filters=True,
        parameters=PREFIX+"council_governance_t378:parameters",
        candidate_source=PREFIX+"council_governance_t378:candidates",
        binding_builder=PREFIX+"council_governance_t378:bindings",
        effect_basis=PREFIX+"council_governance_t378:basis",
        effect_reader=PREFIX+"council_governance_t378:read_effect",
        builds=(WINDOWS_462,), presets=(), default_enabled=False, scope_suffix=True,
        native_resource_quote=True, desktop_quote_totals_pending=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current owned council seat and leader; pair ownership and Native eligibility",)),
    "select_leader_trait": ProductAction(
        "select_leader_trait", "economy", "add_trait_from_pool_command",
        "选择领袖特质", "Select leader trait",
        "从当前引擎可选池为本国领袖选择特质。",
        "Choose a trait for an owned leader through the current native trait pool.",
        native_class="CAddTraitFromPoolCommand", semantic_model="SelectLeaderTraitTargetT378",
        semantic_family="council_governance", semantic_candidate_filters=True,
        parameters=PREFIX+"council_governance_t378:parameters",
        candidate_source=PREFIX+"council_governance_t378:candidates",
        binding_builder=PREFIX+"council_governance_t378:bindings",
        effect_basis=PREFIX+"council_governance_t378:basis",
        effect_reader=PREFIX+"council_governance_t378:read_effect",
        builds=(WINDOWS_462,), presets=(), default_enabled=False, scope_suffix=True,
        native_resource_quote=True, desktop_quote_totals_pending=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current owned leader and Native trait pool/points eligibility",)),
})



PRODUCT_ACTIONS.update({
    "delete_species_template": ProductAction(
        "delete_species_template", "economy", "delete_species_mod_template_command", "删除本国物种模板", "Delete species template", "从本国当前模板目录移除指定身份，不销毁全球物种。", "Delete species template",
        native_class="CDeleteSpeciesModTemplateCommand", semantic_model="DeleteSpeciesTemplateTargetT378", declared_risk="destructive_state_change",
        semantic_family="species_templates", semantic_candidate_filters=True,
        parameters=PREFIX+"species_templates_t378:parameters",
        candidate_source=PREFIX+"species_templates_t378:candidates",
        binding_builder=PREFIX+"species_templates_t378:bindings",
        effect_basis=PREFIX+"species_templates_t378:basis",
        effect_reader=PREFIX+"species_templates_t378:read_effect",
        actor_field="country", builds=(WINDOWS_462,), presets=(), default_enabled=False,
        managed_migrated=True, scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor template/owned species and exact current colony scope; Native IsValid",)),
    "create_species_template": ProductAction(
        "create_species_template", "economy", "create_species_mod_template_command", "复制创建物种模板", "Create species template copy", "复制本国当前物种的完整配置，创建模板且不自动应用。", "Create species template copy",
        native_class="CCreateSpeciesModTemplateCommand", semantic_model="CreateSpeciesTemplateCopyTargetT378", declared_risk="state_change",
        semantic_family="species_templates", semantic_candidate_filters=True,
        parameters=PREFIX+"species_templates_t378_copy:parameters",
        candidate_source=PREFIX+"species_templates_t378_copy:candidates",
        binding_builder=PREFIX+"species_templates_t378_copy:bindings",
        effect_basis=PREFIX+"species_templates_t378_copy:basis",
        effect_reader=PREFIX+"species_templates_t378_copy:read_effect",
        actor_field="country", builds=(WINDOWS_462,), presets=(), default_enabled=False,
        managed_migrated=True, scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor template/owned species and exact current colony scope; Native IsValid",)),
    "update_species_template": ProductAction(
        "update_species_template", "economy", "update_species_mod_template_command", "复制替换物种模板", "Replace species template configuration", "复制当前本国来源配置，创建替代模板身份并移除旧目录身份。", "Replace species template configuration",
        native_class="CUpdateSpeciesModTemplateCommand", semantic_model="UpdateSpeciesTemplateCopyTargetT378", declared_risk="destructive_state_change",
        semantic_family="species_templates", semantic_candidate_filters=True,
        parameters=PREFIX+"species_templates_t378_copy:parameters",
        candidate_source=PREFIX+"species_templates_t378_copy:candidates",
        binding_builder=PREFIX+"species_templates_t378_copy:bindings",
        effect_basis=PREFIX+"species_templates_t378_copy:basis",
        effect_reader=PREFIX+"species_templates_t378_copy:read_effect",
        actor_field="country", builds=(WINDOWS_462,), presets=(), default_enabled=False,
        managed_migrated=True, scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor template/owned species and exact current colony scope; Native IsValid",)),
    "apply_species_template": ProductAction(
        "apply_species_template", "economy", "create_species_mod_special_project", "开始应用物种模板", "Start applying species template", "为当前本国殖民地物种开始模板应用项目；不声明改造完成。", "Start applying species template",
        native_class="CCreateSpeciesModSpecialProject", semantic_model="ApplySpeciesTemplateTargetT378", declared_risk="state_change",
        semantic_family="species_templates", semantic_candidate_filters=True,
        parameters=PREFIX+"species_scope_t378:parameters",
        candidate_source=PREFIX+"species_scope_t378:candidates",
        binding_builder=PREFIX+"species_scope_t378:bindings",
        effect_basis=PREFIX+"species_scope_t378:basis",
        effect_reader=PREFIX+"species_scope_t378:read_effect",
        actor_field="country", builds=(WINDOWS_462,), presets=(), default_enabled=False,
        managed_migrated=True, scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor template/owned species and exact current colony scope; Native IsValid",)),
    "create_and_apply_species_template": ProductAction(
        "create_and_apply_species_template", "economy", "create_species_mod_and_start_special_project", "复制模板并开始应用项目", "Copy template and start applying", "复制完整当前配置，并开始一个精确殖民地物种范围的应用项目。", "Copy template and start applying",
        native_class="CCreateSpeciesModAndStartSpecialProject", semantic_model="CreateAndApplySpeciesTemplateTargetT378", declared_risk="state_change",
        semantic_family="species_templates", semantic_candidate_filters=True,
        parameters=PREFIX+"species_scope_t378:parameters",
        candidate_source=PREFIX+"species_scope_t378:candidates",
        binding_builder=PREFIX+"species_scope_t378:bindings",
        effect_basis=PREFIX+"species_scope_t378:basis",
        effect_reader=PREFIX+"species_scope_t378:read_effect",
        actor_field="country", builds=(WINDOWS_462,), presets=(), default_enabled=False,
        managed_migrated=True, scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor template/owned species and exact current colony scope; Native IsValid",)),
    "uplift_species": ProductAction(
        "uplift_species", "economy", "begin_uplifting_command", "开始物种启蒙项目", "Begin species uplifting project", "为本国殖民地的引擎合格物种开始项目；不声明人口启蒙完成。", "Begin species uplifting project",
        native_class="CBeginUpliftingCommand", semantic_model="UpliftSpeciesTargetT378", declared_risk="state_change",
        semantic_family="species_templates", semantic_candidate_filters=True,
        parameters=PREFIX+"species_scope_t378:parameters",
        candidate_source=PREFIX+"species_scope_t378:candidates",
        binding_builder=PREFIX+"species_scope_t378:bindings",
        effect_basis=PREFIX+"species_scope_t378:basis",
        effect_reader=PREFIX+"species_scope_t378:read_effect",
        actor_field="country", builds=(WINDOWS_462,), presets=(), default_enabled=False,
        managed_migrated=True, scope_suffix=True, native_resource_quote=True,
        desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True,
        desktop_hide_until_supported=True,
        actor_dependencies=("current actor template/owned species and exact current colony scope; Native IsValid",)),
})

# T-378.31: pending, default-off; historical grouped family is split by actual typed producer.
PRODUCT_ACTIONS.update({
    "embark_armies": ProductAction(
        "embark_armies", "military", "move_army_to_orbit_command", "陆军登船", "Embark selected armies", "陆军登船。", "Embark selected armies.",
        native_class="CMoveArmyToOrbitCommand", semantic_model="EmbarkArmiesTargetT378", actor_field="object_roles.owned.army",
        declared_risk="state_change", semantic_family="army_management", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"army_management_t378:parameters",
        candidate_source=PREFIX+"army_management_t378:candidates",
        binding_builder=PREFIX+"army_management_t378:bindings",
        effect_basis=PREFIX+"army_management_t378:basis",
        effect_reader=PREFIX+"army_management_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current exact typed ownership, per-action authorization and Native IsValid",)),
    "disband_army": ProductAction(
        "disband_army", "military", "disband_army_command", "解散陆军", "Disband selected armies", "解散陆军。", "Disband selected armies.",
        native_class="CDisbandArmyCommand", semantic_model="DisbandArmyTargetT378", actor_field="object_roles.owned.army",
        declared_risk="destructive_state_change", semantic_family="army_management", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"army_management_t378:parameters",
        candidate_source=PREFIX+"army_management_t378:candidates",
        binding_builder=PREFIX+"army_management_t378:bindings",
        effect_basis=PREFIX+"army_management_t378:basis",
        effect_reader=PREFIX+"army_management_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current exact typed ownership, per-action authorization and Native IsValid",)),
    "toggle_planet_army_deploy_in_orbit": ProductAction(
        "toggle_planet_army_deploy_in_orbit", "military", "toggle_deploy_in_orbit_command", "切换陆军自动入轨设置", "Toggle planet army deploy in orbit", "切换陆军自动入轨设置。", "Toggle planet army deploy in orbit.",
        native_class="CToggleDeployArmiesInOrbitCommand", semantic_model="TogglePlanetArmyDeployTargetT378", actor_field="country",
        declared_risk="state_change", semantic_family="army_management", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"army_management_t378:parameters",
        candidate_source=PREFIX+"army_management_t378:candidates",
        binding_builder=PREFIX+"army_management_t378:bindings",
        effect_basis=PREFIX+"army_management_t378:basis",
        effect_reader=PREFIX+"army_management_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current exact typed ownership, per-action authorization and Native IsValid",)),
    "toggle_colony_include_in_army_builder": ProductAction(
        "toggle_colony_include_in_army_builder", "military", "toggle_include_in_army_builder_command", "切换殖民地陆军建造器设置", "Toggle colony include in army builder", "切换殖民地陆军建造器设置。", "Toggle colony include in army builder.",
        native_class="CToggleIncludeInArmyBuilderCommand", semantic_model="ToggleColonyArmyBuilderTargetT378", actor_field="country",
        declared_risk="state_change", semantic_family="army_management", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"army_management_t378:parameters",
        candidate_source=PREFIX+"army_management_t378:candidates",
        binding_builder=PREFIX+"army_management_t378:bindings",
        effect_basis=PREFIX+"army_management_t378:basis",
        effect_reader=PREFIX+"army_management_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current exact typed ownership, per-action authorization and Native IsValid",)),
    "toggle_fleet_rally_troops": ProductAction(
        "toggle_fleet_rally_troops", "military", "rally_troops_command", "切换舰队陆军集结设置", "Toggle fleet rally troops", "切换舰队陆军集结设置。", "Toggle fleet rally troops.",
        native_class="CRallyTroopsCommand", semantic_model="ToggleFleetRallyTroopsTargetT378", actor_field="object_roles.owned.fleet",
        declared_risk="state_change", semantic_family="army_management", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"army_management_t378:parameters",
        candidate_source=PREFIX+"army_management_t378:candidates",
        binding_builder=PREFIX+"army_management_t378:bindings",
        effect_basis=PREFIX+"army_management_t378:basis",
        effect_reader=PREFIX+"army_management_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current exact typed ownership, per-action authorization and Native IsValid",)),
})

# T-378.33 exact-build ideology producers; pending and default off.
PRODUCT_ACTIONS.update({
    "adopt_ideology": ProductAction(
        "adopt_ideology", "diplomacy", "ideology_action_command", "Adopt ideology", "Adopt ideology", "Adopt ideology.", "Adopt ideology.",
        native_class="CIdeologyActionCommand", semantic_model="AdoptIdeologyTargetT378", actor_field="country",
        semantic_family="ideology_actions_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"ideology_actions_t378:parameters",
        candidate_source=PREFIX+"ideology_actions_t378:candidates",
        binding_builder=PREFIX+"ideology_actions_t378:bindings",
        effect_basis=PREFIX+"ideology_actions_t378:basis",
        effect_reader=PREFIX+"ideology_actions_t378:read_effect",
        declared_risk="state_change",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality and engine definition/index/IsValid",)),
    "abandon_ideology": ProductAction(
        "abandon_ideology", "diplomacy", "ideology_action_command", "Start ideology abandonment", "Start ideology abandonment", "Start ideology abandonment.", "Start ideology abandonment.",
        native_class="CIdeologyActionCommand", semantic_model="AbandonIdeologyTargetT378", actor_field="country",
        semantic_family="ideology_actions_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"ideology_actions_t378:parameters",
        candidate_source=PREFIX+"ideology_actions_t378:candidates",
        binding_builder=PREFIX+"ideology_actions_t378:bindings",
        effect_basis=PREFIX+"ideology_actions_t378:basis",
        effect_reader=PREFIX+"ideology_actions_t378:read_effect",
        declared_risk="destructive_state_change",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality and engine definition/index/IsValid",)),
    "select_ideology_tenet": ProductAction(
        "select_ideology_tenet", "diplomacy", "select_active_tenet", "Select ideology tenet", "Select ideology tenet", "Select ideology tenet.", "Select ideology tenet.",
        native_class="CSelectActiveTenetCommand", semantic_model="SelectIdeologyTenetTargetT378", actor_field="country",
        semantic_family="ideology_actions_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"ideology_actions_t378:parameters",
        candidate_source=PREFIX+"ideology_actions_t378:candidates",
        binding_builder=PREFIX+"ideology_actions_t378:bindings",
        effect_basis=PREFIX+"ideology_actions_t378:basis",
        effect_reader=PREFIX+"ideology_actions_t378:read_effect",
        declared_risk="state_change",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality and engine definition/index/IsValid",)),
    "reroll_ideology_tenets": ProductAction(
        "reroll_ideology_tenets", "diplomacy", "reroll_tenets", "Reroll ideology tenets", "Reroll ideology tenets", "Reroll ideology tenets.", "Reroll ideology tenets.",
        native_class="CRerollTenetsCommand", semantic_model="RerollIdeologyTenetsTargetT378", actor_field="country",
        semantic_family="ideology_actions_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"ideology_actions_t378:parameters",
        candidate_source=PREFIX+"ideology_actions_t378:candidates",
        binding_builder=PREFIX+"ideology_actions_t378:bindings",
        effect_basis=PREFIX+"ideology_actions_t378:basis",
        effect_reader=PREFIX+"ideology_actions_t378:read_effect",
        declared_risk="state_change",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality and engine definition/index/IsValid",)),
    "cancel_ideology_action": ProductAction(
        "cancel_ideology_action", "diplomacy", "cancel_ideology_action_command", "Cancel an active ideology action", "Cancel an active ideology action", "Cancel an active ideology action.", "Cancel an active ideology action.",
        native_class="CCancelIdeologyActionCommand", semantic_model="CancelIdeologyActionTargetT378", actor_field="country",
        semantic_family="ideology_actions_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"ideology_actions_t378:parameters",
        candidate_source=PREFIX+"ideology_actions_t378:candidates",
        binding_builder=PREFIX+"ideology_actions_t378:bindings",
        effect_basis=PREFIX+"ideology_actions_t378:basis",
        effect_reader=PREFIX+"ideology_actions_t378:read_effect",
        declared_risk="destructive_state_change",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality and engine definition/index/IsValid",)),
    "rename_ideology": ProductAction(
        "rename_ideology", "diplomacy", "rename_ideology_command", "Rename ideology", "Rename ideology", "Rename ideology.", "Rename ideology.",
        native_class="CRenameIdeologyCommand", semantic_model="RenameIdeologyTargetT378", actor_field="country",
        semantic_family="ideology_actions_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"ideology_actions_t378:parameters",
        candidate_source=PREFIX+"ideology_actions_t378:candidates",
        binding_builder=PREFIX+"ideology_actions_t378:bindings",
        effect_basis=PREFIX+"ideology_actions_t378:basis",
        effect_reader=PREFIX+"ideology_actions_t378:read_effect",
        declared_risk="state_change",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality and engine definition/index/IsValid",)),
})


# T-378.35 own exact-build governance producers: pending/default off.
PRODUCT_ACTIONS.update({
    "set_autopick_leader_traits": ProductAction(
        "set_autopick_leader_traits", "diplomacy", "set_autopick_leader_traits_command", "Toggle automatic leader traits", "Toggle automatic leader traits", "Toggle automatic leader traits.", "Toggle automatic leader traits.",
        native_class="CSetAutopickLeaderTraitsCommand", semantic_model="SetAutopickLeaderTraitsTargetT378", actor_field="country",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
    "emergency_election": ProductAction(
        "emergency_election", "diplomacy", "emergency_election_command", "Start an emergency election", "Start an emergency election", "Start an emergency election.", "Start an emergency election.",
        native_class="CEmergencyElectionCommand", semantic_model="EmergencyElectionTargetT378", actor_field="country",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
    "elect_ruler": ProductAction(
        "elect_ruler", "diplomacy", "select_election_winner_command", "Elect the selected ruler", "Elect the selected ruler", "Elect the selected ruler.", "Elect the selected ruler.",
        native_class="CSelectElectionWinnerCommand", semantic_model="ElectRulerTargetT378", actor_field="country",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
    "support_election_candidate": ProductAction(
        "support_election_candidate", "diplomacy", "support_election_candidate_command", "Support the selected election candidate once", "Support the selected election candidate once", "Support the selected election candidate once.", "Support the selected election candidate once.",
        native_class="CSupportElectionCandidateCommand", semantic_model="SupportElectionCandidateTargetT378", actor_field="country",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
    "faction_action": ProductAction(
        "faction_action", "diplomacy", "execute_faction_action_command", "Execute a current faction action by stable key", "Execute a current faction action by stable key", "Execute a current faction action by stable key.", "Execute a current faction action by stable key.",
        native_class="CExecuteFactionActionCommand", semantic_model="FactionActionTargetT378", actor_field="object_roles.owned.faction",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
    "change_civics": ProductAction(
        "change_civics", "diplomacy", "change_government", "Reform authority and the complete civic set", "Reform authority and the complete civic set", "Reform authority and the complete civic set.", "Reform authority and the complete civic set.",
        native_class="CChangeGovernmentCommand", semantic_model="ChangeCivicsTargetT378", actor_field="country",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
    "hire_and_assign_leader": ProductAction(
        "hire_and_assign_leader", "diplomacy", "hire_and_assign_leader", "Hire and assign a leader to a typed destination", "Hire and assign a leader to a typed destination", "Hire and assign a leader to a typed destination.", "Hire and assign a leader to a typed destination.",
        native_class="CHireAndAssignLeaderCommand", semantic_model="HireAndAssignLeaderTargetT378", actor_field="country",
        semantic_family="empire_remainder_t378", semantic_candidate_filters=True,
        builds=(WINDOWS_462,), presets=(), default_enabled=False, managed_migrated=True, scope_suffix=True,
        parameters=PREFIX+"empire_remainder_t378:parameters",
        candidate_source=PREFIX+"empire_remainder_t378:candidates",
        binding_builder=PREFIX+"empire_remainder_t378:bindings",
        effect_basis=PREFIX+"empire_remainder_t378:basis",
        effect_reader=PREFIX+"empire_remainder_t378:read_effect",
        native_resource_quote=True, desktop_evidence_builds=(), desktop_quote_verified_builds=(),
        desktop_quote_totals_pending=True, desktop_price_evidence_pending=True, desktop_hide_until_supported=True,
        actor_dependencies=("current serialized country equality or exact-command current faction owner; Native IsValid",)),
})


# Exact planet branches retain the original action family and omitted-target route.
from dataclasses import replace as _player_parameter_replace
for _action in ("survey_system", "build_mining_station", "build_research_station"):
    PRODUCT_ACTIONS[_action] = _player_parameter_replace(
        PRODUCT_ACTIONS[_action],
        semantic_model="PlayerParameterBranchesTargetT378",
        semantic_candidate_filters=True, optional_parameters=("planet_id", "queue"),
        parameters=PREFIX+"player_parameter_branches_t378:parameters",
        candidate_source=PREFIX+"player_parameter_branches_t378:candidates",
        binding_builder=PREFIX+"player_parameter_branches_t378:bindings",
        effect_basis=PREFIX+"player_parameter_branches_t378:basis",
        effect_reader=PREFIX+"player_parameter_branches_t378:read_effect")
PRODUCT_ACTIONS["build_observation_station"] = ProductAction(
    "build_observation_station", "economy", "build_orbital_station_order",
    "Build observation station", "Build observation station",
    "Build an observation station at the selected primitive planet.",
    "Build an observation station at the selected primitive planet.",
    native_class="CFleetBuildOrbitalStationCommand", semantic_family="expansion",
    semantic_model="PlayerParameterObservationTargetT378",
    station_class="shipclass_observation_station",
    actor_field="object_roles.owned.fleet", authorization_group="economy",
    semantic_candidate_filters=True, optional_parameters=("queue",),
    parameters=PREFIX+"player_parameter_branches_t378:parameters",
    candidate_source=PREFIX+"player_parameter_branches_t378:candidates",
    binding_builder=PREFIX+"player_parameter_branches_t378:bindings",
    effect_basis=PREFIX+"player_parameter_branches_t378:basis",
    effect_reader=PREFIX+"player_parameter_branches_t378:read_effect",
    builds=(WINDOWS_462,), presets=(), default_enabled=False,
    desktop_evidence_builds=(), desktop_quote_verified_builds=(),
    desktop_quote_totals_pending=True, native_resource_quote=True)
PRODUCT_ACTIONS["prioritize_job"] = _player_parameter_replace(
    PRODUCT_ACTIONS["prioritize_job"],
    semantic_model="PlayerParameterFavoriteTargetT378", optional_parameters=("enabled",),
    parameters=PREFIX+"player_parameter_branches_t378_jobs:parameters",
    candidate_source=PREFIX+"player_parameter_branches_t378_jobs:candidates",
    binding_builder=PREFIX+"player_parameter_branches_t378_jobs:bindings",
    effect_basis=PREFIX+"player_parameter_branches_t378_jobs:basis",
    effect_reader=PREFIX+"player_parameter_branches_t378_jobs:read_effect")

from .monthly_trade_t378 import descriptor_row as _monthly_trade_row
PRODUCT_ACTIONS["set_monthly_trade"] = ProductAction(**_monthly_trade_row())
