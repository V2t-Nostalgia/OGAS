"""Keep player-facing prose separate from the model's execution vocabulary."""
from pathlib import Path
import re

from iag.harness.tools import CORE_TOOLS
from iag.stellaris.state.saved_names import UNRESOLVED, game_localization

LANGUAGES = {"zh-CN": ("Simplified Chinese", "simp_chinese"), "en": ("English", "english")}
GAME_KEY = re.compile(r"(?<![A-Za-z0-9_-])`?((?:tech_|building_|starbase_level_|NAME_)[A-Za-z0-9_]+)`?(?![A-Za-z0-9_-])")
DIAGNOSTIC = re.compile(
    r"(?<![A-Za-z0-9_])(?:native_is_valid_[a-z_]+|qualified_[a-z_]+_unavailable|"
    r"multiplayer_autonomy_unavailable|no_candidate_in_current_observed_scope|"
    r"[a-z_]+__(?:[a-z_]+))(?![A-Za-z0-9_])"
)
REASON_LABELS = {
    "native_is_valid_false": ("游戏判定该选项当前不可执行", "the game rejected this option"),
    "qualified_native_navigation_query_unavailable": ("当前无法查询游戏内航路", "route information is unavailable"),
    "no_candidate_in_current_observed_scope": ("当前可见范围内没有可用选项", "no option is available in the current view"),
    "multiplayer_autonomy_unavailable": ("当前决策窗口不可用", "the decision window is unavailable"),
}
INTERNAL_NAMES = {
    "finalize_plan", "inspect_native_instances", "load_tools", "query_observation",
    "economy_governance__search_construction_candidates",
}
PROSE_LABELS = {
    "start_research": ("开始研究", "start research"),
    "build_building": ("建造建筑", "construct a building"),
    "move_fleet": ("调动舰队", "move a fleet"),
    "move_idle": ("停泊待命", "idle"),
    "fleet_id": ("舰队编号", "fleet ID"),
    "system_id": ("星系编号", "system ID"),
    "destination_system_id": ("目标星系编号", "destination system ID"),
    "controller_country_id": ("控制方", "controlling empire"),
    "owner_country_id": ("归属帝国", "owning empire"),
    "military_power": ("军事力量", "military power"),
    "estimated_days": ("预计航行天数", "estimated travel time"),
    "leader_id": ("指挥官编号", "commander ID"),
    "planet_id": ("行星编号", "planet ID"),
    "colony_id": ("殖民地编号", "colony ID"),
    "native_valid": ("游戏已确认该选项当时可执行", "the game validated this option at the time"),
    "live_verified": ("已通过游戏核验", "verified in the running game"),
    "instance_id": ("报价", "offer"),
    "research_total": ("研究总量", "total research"),
    "free_jobs": ("空缺岗位", "available jobs"),
    "slot_status": ("研究槽状态", "research slot status"),
    "consumer_goods": ("消费品", "consumer goods"),
    "max_output": ("优先提高产量", "prioritize output"),
    "starbase_index": ("星港编号", "starbase ID"),
    "$GALAXY_SYSTEMS": ("已知星系表", "known systems"),
    "$GALAXY_GRAPH": ("已知航道表", "known hyperlanes"),
}
RESEARCH_SLOT = re.compile(
    r"(?<![A-Za-z0-9_])(?:\x60?slot_status\x60?|研究槽状态|research slot status)"
    r"\s*[:：=]\s*\x60?(empty|selected|unknown)\x60?(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
RESEARCH_SLOT_LABELS = {
    "empty": ("该研究领域尚未选题", "this research field has no active project"),
    "selected": ("该研究领域已有项目", "this research field has an active project"),
    "unknown": ("尚未观测到该研究领域是否有项目", "the research field's current project status is unknown"),
}
PROSE_TOKEN = re.compile(r"(?<![A-Za-z0-9_])`?(" + "|".join(map(re.escape, PROSE_LABELS)) + r")`?(?![A-Za-z0-9_])")
OFFER_HANDLE = re.compile(r"(?<![A-Za-z0-9_])`?[a-f0-9]{32}`?(?![A-Za-z0-9_])")
REASON_CODE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")


class PlayerLanguage:
    def __init__(self, metadata, tools=(), *, state=None):
        metadata = metadata or {}
        self.locale = metadata.get("player_language")
        self.language, catalog = LANGUAGES.get(self.locale, ("", ""))
        root = metadata.get("player_game_root")
        self.names = game_localization(Path(root), catalog) if isinstance(root, (str, Path)) and root and catalog else {}
        names = sorted(INTERNAL_NAMES | {tool.name for tool in (*CORE_TOOLS, *tools) if "_" in tool.name})
        self.tool_names = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(map(re.escape, names)) + r")(?![A-Za-z0-9_])")
        self.reason_codes = set()
        military = (state or {}).get("domains", {}).get("military") or {}
        systems = military.get("systems") or []
        self.system_names = {
            key: label for row in systems if isinstance(row, dict)
            if (key := row.get("name_key")) and (label := self.label(key))
        }

    def label(self, key):
        label = self.names.get(key, "")
        return label if label and not UNRESOLVED.search(label) and "§" not in label else ""

    def instruction(self):
        if not self.language:
            return ""
        return (
            f"\n\nPlayer interface language: {self.language}. Use {self.language} for every "
            "player-facing prose field, including the reply or brief, titles, objectives, "
            "strategy summary, priorities, constraints, and any revision explanation. "
            "This applies even when the player message, evidence, or an earlier plan uses "
            "a different language. Explain unavailable options and verification in ordinary "
            "language. Keep internal reason codes, tool names, query syntax and evidence "
            "handles out of prose. When naming a technology, building or system, include its "
            "exact in-game key on first mention. Use the localized name if supplied, followed "
            "by the key in parentheses. If no name is supplied, use the exact key so the "
            "application can look it up. Preserve action types, arguments, IDs, references, "
            "claims, and tool calls verbatim in their structured fields."
        )

    def visible_names(self, state_text):
        return {
            **self.system_names,
            **{key: label for key in sorted(set(GAME_KEY.findall(state_text))) if (label := self.label(key))},
        }

    def use_diagnostics(self, value):
        if not self.language:
            return
        if isinstance(value, list):
            for item in value:
                self.use_diagnostics(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in ("reason", "reason_code", "code") and isinstance(item, str) and REASON_CODE.fullmatch(item):
                    self.reason_codes.add(item)
                elif isinstance(item, (list, dict)):
                    self.use_diagnostics(item)

    def prose(self, value):
        if not self.language or not isinstance(value, str):
            return value
        index = 0 if self.locale == "zh-CN" else 1
        explanation = ("当前无法核实该选项", "this option could not be verified")
        value = RESEARCH_SLOT.sub(lambda match: RESEARCH_SLOT_LABELS[match[1].lower()][index], value)
        value = DIAGNOSTIC.sub(lambda match: REASON_LABELS.get(match[0], explanation)[index], value)
        if self.reason_codes:
            codes = "|".join(map(re.escape, sorted(self.reason_codes)))
            value = re.sub(rf"(?<![A-Za-z0-9_])(?:{codes})(?![A-Za-z0-9_])", explanation[index], value)
        value = self.tool_names.sub("当前核对" if self.locale == "zh-CN" else "the current check", value)
        value = OFFER_HANDLE.sub("该次报价" if self.locale == "zh-CN" else "the current offer", value)
        value = PROSE_TOKEN.sub(lambda match: PROSE_LABELS[match[1]][index], value)

        for key, label in self.system_names.items():
            name = rf"(?:{re.escape(label)}(?!\s*[(（]`?{re.escape(key)})|{re.escape(key)})"
            if key == label:
                name = rf"{re.escape(key)}(?!\s*[(（]`?{re.escape(key)})"
            if re.search(rf"{re.escape(label)}\s*[(（]`?{re.escape(key)}[)`），,]", value):
                continue
            value = re.sub(rf"(?<![A-Za-z0-9_])`?{name}`?(?![A-Za-z0-9_])",
                           lambda _: f"{label} ({key})", value, count=1)

        seen = set()

        def display(match):
            key = match[1]
            label = self.label(key)
            if not label or key in seen or key in self.system_names:
                return match[0]
            seen.add(key)
            prefix = value[:match.start()]
            if prefix.rstrip().endswith((f"{label} (", f"{label}（")):
                return match[0]
            if prefix.endswith(("(", "（")):
                return f"{label}, {key}" if self.locale == "en" else f"{label}，{key}"
            return f"{label} ({key})"

        return GAME_KEY.sub(display, value)

    def fields(self, document, *fields):
        if self.language:
            for field in fields:
                value = document.get(field)
                if isinstance(value, list):
                    document[field] = [self.prose(item) for item in value]
                elif isinstance(value, str):
                    document[field] = self.prose(value)
