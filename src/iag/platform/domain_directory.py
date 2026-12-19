"""Shared, read-only domain directory for PlatformTools and the desktop."""
from __future__ import annotations

from typing import NamedTuple


class Query(NamedTuple):
    key: str
    domain: str
    zh: str
    en: str
    kinds: str = ""
    actions: str = ""


E, M = "economy", "military"
QUERIES = [
    Query("system", M, "星系、天体与通道", "System, bodies and bypasses"),
    Query("megastructure", E, "巨构状态与升级", "Megastructures and upgrades", "megastructure", "upgrade_megastructure build_megastructure_module overclock_megastructure"),
    Query("buildable_megastructures", E, "巨构建造与选址", "Construction ships and megastructure sites", "megastructure_definition", "build_megastructure"),
    Query("situation_log", E, "局势、异常与特殊项目", "Situations, anomalies and special projects", "anomaly special_project", "start_special_project assign_special_project research_anomaly set_situation_approach"),
    Query("government", E, "政府、议会与议程", "Government, council and agendas", "government agenda agenda_definition", "select_council_agenda launch_council_agenda_early"),
    Query("civics", E, "理念与政府改革", "Civics and reform", "government civic_definition authority_definition", "change_civics"),
    Query("traditions", E, "传统与飞升", "Traditions and ascension", "tradition_adoptions tradition_tree_definition tradition_definition", "activate_tradition activate_ascension_perk"),
    Query("edicts", E, "法令与基金", "Edicts and fund", "edict_state edict_definition", "enable_edict disable_edict"),
    Query("leaders", E, "领袖名册与招募池", "Leaders and recruitment pool", "leader leader_trait_definition", "hire_scientist hire_official hire_commander select_leader_trait"),
    Query("leader_assignments", E, "领袖职务与空缺", "Leader posts and vacancies", "", "assign_scientist assign_council_leader assign_governor assign_fleet_commander hire_and_assign_leader"),
    Query("species", E, "物种与权利", "Species and rights", "species species_rights_defaults", "set_species_rights set_default_species_rights"),
    Query("species_modification_info", E, "物种改造与特质", "Species modification and traits", "species species_trait_definition species_class_definition species_archetype_definition", "create_species_template apply_species_template uplift_species"),
    Query("ship_designs", M, "现役舰船设计与槽位", "Owned ship designs and slots"),
    Query("ship_design_catalog", M, "舰体、分段与组件系列", "Hull, section and component catalog"),
    Query("component_details", M, "组件尺寸与属性", "Component variants and statistics"),
    Query("market", E, "市场价格与月度订单", "Market prices and monthly orders", "", "market_buy_resource market_sell_resource"),
    Query("discoveries", E, "大档案馆标本、自动采购与淘汰、遗珍、星界与小文物", "Grand Archive specimens, culling, relics, astral and artifact actions", "", "configure_auto_buy configure_auto_culling activate_relic activate_astral_action artifact_action"),
    Query("outliner", M, "帝国总览", "Empire outliner"),
    Query("sectors", E, "星区与殖民地指标", "Sectors and colony indicators", "sector"),
    Query("armies", M, "驻军与运输陆军", "Garrisons and transported armies"),
    Query("planetary_features", E, "行星特征与障碍", "Planetary features and blockers", "", "clear_blocker"),
    Query("planet_armies", M, "行星驻军、招募与部署", "Planetary armies, recruitment and deployment", "", "recruit_army"),
    Query("fleet_orders", M, "舰队任务与自动化", "Fleet orders and automation"),
    Query("construction_queues", E, "殖民地、恒星基地及船坞队列", "Colony and starbase construction and shipyard queues"),
]
DIRECTORY = {q.key: q for q in QUERIES}


def directory():
    return [dict(key=q.key, zh=q.zh, en=q.en, domain=q.domain, actions=q.actions.split()) for q in QUERIES]


def tools(department=None):
    for q in QUERIES:
        if department and department != q.domain:
            continue
        fields = {
            "search": {"type": "string", "maxLength": 120, "description": "Exact object ID or text filter"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 32},
            "offset": {"type": "integer", "minimum": 0},
        }
        if q.actions:
            fields["action"] = {"type": "string", "enum": q.actions.split(),
                                "description": "Use action with where for a quote. Use search and offset only for records."}
            fields["where"] = {"type": "object", "description": "Exact action parameter filters for engine observations."}
        yield {"name": "inspect_domain_" + q.key, "description": q.en + " / " + q.zh,
               "domain": q.domain, "tags": ["observation_detail", q.key], "read_only": True,
               "parameters": {"type": "object", "additionalProperties": False, "properties": fields}}
