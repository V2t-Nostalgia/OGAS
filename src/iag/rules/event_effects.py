"""Produce evidence-backed option facts and a conservative delegation decision."""

from decimal import Decimal
import re

from .event_choices import CONDITIONS, PRESENTATION, script


# Literal commands in event scripts. Unrecognized scripted effects and deferred
# execution are also player-only, regardless of whether these names appear.
MAJOR_EFFECT_GROUPS = (
    ({"declare_war", "create_war", "start_war", "set_war_goal"}, "战争动作", "a war-related action"),
    ({"destroy_country", "destroy_colony", "destroy_planet"}, "摧毁国家、殖民地或行星的动作",
     "destruction of a country, colony or planet"),
    ({"kill_pop", "kill_all_pops", "purge_pops", "set_purge_type"}, "杀害或净化人口的动作",
     "killing or purging population"),
    ({"change_government", "set_government", "change_country_type", "change_authority", "set_authority",
      "change_ethic", "shift_ethic", "force_add_civic", "add_ascension_perk", "set_citizenship_type"},
     "改变帝国制度、公民权或飞升路线的动作", "changes to government, citizenship or ascension"),
    ({"set_planet_owner", "set_owner"}, "更改所有权的动作", "changes to ownership"),
)
MAJOR_EFFECTS = {key: (zh, en) for keys, zh, en in MAJOR_EFFECT_GROUPS for key in keys}
PERMANENT_EFFECTS = {
    "destroy_colony", "destroy_planet", "kill_leader", "kill_pop",
    "kill_all_pops", "kill_pop_group", "purge_pops", "set_planet_owner",
}


def permanent_effects(nodes, event_type):
    """Return explicit permanent operations from effective option and after blocks."""
    def visit(siblings, path=(), conditions=(), scope=event_type):
        previous = ()
        for node in siblings:
            key = node.key
            if key in CONDITIONS or key in PRESENTATION and node.children is None:
                continue
            branch = ()
            if key in BRANCHES:
                if key == "if":
                    previous = ()
                limits = node.all("limit")
                branch = (*previous, *(script(limit) for limit in limits))
                previous += tuple(
                    "NOT = { " + " ".join(script(test) for test in limit.children or ()) + " }" for limit in limits
                )
            else:
                previous = ()
            if node.operator == "=" and node.value != "no" and (
                key in PERMANENT_EFFECTS or key == "set_owner" and scope in {"planet_event", "planet"}
            ):
                yield {"kind": key, "script": script(node), "context_path": list(path),
                       "declared_limits": list(conditions)}
            if node.children:
                next_scope = scope if key in BRANCHES | {"hidden_effect", "custom_tooltip"} else (
                    "planet" if key in {"planet", "capital_scope", "every_owned_planet", "random_owned_planet"}
                    else None)
                visit_conditions = (*conditions, *branch) if key in BRANCHES else (
                    *conditions, *(script(limit) for limit in node.all("limit")))
                yield from visit(node.children, (*path, key or "anonymous"), visit_conditions, next_scope)

    return list(visit(nodes))


RESOURCE_EFFECTS = {"add_resource", "add_resources", "remove_resource"}
MODIFIER_EFFECTS = {"add_modifier", "remove_modifier"}
EVENT_EFFECTS = {"country_event", "planet_event", "fleet_event", "ship_event", "pop_event",
                 "leader_event", "starbase_event", "system_event", "first_contact_event", "situation_event"}
FLAG_EFFECTS = {"set_country_flag", "remove_country_flag", "set_planet_flag", "remove_planet_flag",
                "set_first_contact_flag", "remove_first_contact_flag", "set_timed_country_flag", "set_timed_planet_flag"}
BRANCHES = {"if", "else_if", "else"}
SCOPES = {"owner", "root", "from", "prev", "solar_system", "capital_scope"}
NUMBER = re.compile(r"[-+]?[0-9]+(?:\.[0-9]+)?")


def _number(text):
    return Decimal(text) if isinstance(text, str) and NUMBER.fullmatch(text) else None


def option_facts(nodes, rules, locale):
    lines, audit, holds = [], [], set()
    chinese = locale == "zh-CN"

    def label(key):
        return rules.event_text(key, locale)

    def visit(nodes, path=()):
        for node in nodes:
            key = node.key
            if key in CONDITIONS or key == "ai_chance" or key in PRESENTATION and node.children is None:
                continue
            if key in BRANCHES | SCOPES and node.children is not None:
                visit(node.children, (*path, key))
                continue

            # Unsupported scripts can contain explicit major effects themselves.
            # Scan their descendants for the known destructive tokens as well.
            if key in MAJOR_EFFECTS:
                _major(node, audit, holds, lines, path, chinese)
                continue

            tips = []
            if key in RESOURCE_EFFECTS and node.children:
                for member in node.children:
                    amount = _number(member.value)
                    name = label(member.key)
                    if amount is None or name is None or member.operator != "=":
                        break
                    if key == "remove_resource":
                        amount = -amount
                    quantity = format(abs(amount), "f")
                    tips.append(f"{'获得' if amount >= 0 else '扣除'}{quantity} {name}。"
                                if chinese else f"{'Gain' if amount >= 0 else 'Spend'} {quantity} {name}.")
                else:
                    _append(lines, tips, path, chinese)
                    continue
            elif key in MODIFIER_EFFECTS:
                modifier = node.scalar("modifier") if node.children is not None else node.value
                days = node.scalar("days")
                years = node.scalar("years")
                name = label(modifier)
                fields = {child.key for child in node.children or ()}
                valid_duration = ((days is None or _number(days) is not None)
                                  and (years is None or _number(years) is not None)
                                  and not (days and years))
                if name and valid_duration and fields <= {"modifier", "days", "years"}:
                    duration = (f"（{days} 天）" if days else f"（{years} 年）" if years else "") if chinese else (
                        f" for {days} days" if days else f" for {years} years" if years else "")
                    verb = ("添加" if key == "add_modifier" else "移除") if chinese else (
                        "Apply" if key == "add_modifier" else "Remove")
                    _append(lines, [f"{verb}修正「{name}」{duration}。" if chinese
                                    else f"{verb} the modifier “{name}”{duration}."], path, chinese)
                    continue
            elif key in EVENT_EFFECTS and (event_key := node.scalar("id")):
                title = rules.event_title(event_key, locale)
                _append(lines, [f"触发后续事件「{title}」。" if chinese else f"Trigger the follow-up event “{title}”."],
                        path, chinese)
                # The called event owns its own trigger/effects. The option's
                # direct declaration does not establish its full consequences.
                holds.add("followup_effect_unverified")
                audit.append({"reason": "followup_effect_unverified", "script": script(node), "path": path})
                continue
            elif key in FLAG_EFFECTS and node.value:
                # Hidden state can affect later events. It is traceable but
                # the player-facing effect of it depends on separate scripts.
                holds.add("unknown_effect")
                audit.append({"reason": "unknown_effect", "script": script(node), "path": path})
                continue
            holds.add("unknown_effect")
            audit.append({"reason": "unknown_effect", "script": script(node), "path": path})
            if node.children:
                _major_descendants(node.children, audit, holds, lines, (*path, key or "anonymous"), chinese)

    visit(nodes)
    if holds & {"unknown_effect", "followup_effect_unverified"}:
        lines.append("效果未知。" if chinese else "Some effects are unknown.")
    return {"effect_lines": lines, "hold_reasons": sorted(holds), "effect_audit": audit}


def _major(node, audit, holds, lines, path, chinese):
    holds.add("major_irreversible_effect")
    audit.append({"reason": "major_irreversible_effect", "script": script(node), "path": path})
    zh, en = MAJOR_EFFECTS[node.key]
    text = f"脚本包含{zh}。" if chinese else f"The script includes {en}."
    if text not in lines:
        lines.append(text)


def _major_descendants(nodes, audit, holds, lines, path, chinese):
    for node in nodes:
        if node.key in CONDITIONS or node.key == "ai_chance" or node.key in PRESENTATION and node.children is None:
            continue
        if node.key in MAJOR_EFFECTS:
            _major(node, audit, holds, lines, path, chinese)
        if node.children:
            _major_descendants(node.children, audit, holds, lines, (*path, node.key or "anonymous"), chinese)


def _append(lines, rows, path, chinese):
    for row in rows:
        if any(key in BRANCHES for key in path):
            row = ("按事件条件，可能" + row if chinese else "Depending on the event conditions: " + row)
        if any(key in SCOPES for key in path):
            row = ("对事件脚本指定的对象，" + row if chinese else "For the target specified by the event: " + row)
        lines.append(row)
