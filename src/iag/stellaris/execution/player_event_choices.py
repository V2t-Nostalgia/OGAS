"""Shared decision policy, quote preparation and the event runtime boundary."""
from pydantic import Field, ValidationError

from iag.core.contracts import FrozenContract
from iag.stellaris.game_knowledge import parse_clausewitz
from .action_registry import SelectEventOptionTarget
from .event_product import CATEGORIES, classify_event


ACTION = "select_event_option"
SCHEMA = "ogas.player_event_choices.v1"

DEPARTMENT_BY_CATEGORY = {key: category.department for key, category in CATEGORIES.items()}

# R-36: knowledge gaps (hidden, unparsed or condition-dependent effects) inform
# the quote surface but never refuse an otherwise legal option on their own.
DISCLOSED_ONLY_HOLDS = {"unknown_effect", "followup_effect_unverified"}
BRANCH_KEYS = {"if", "else_if", "else"}
HIDDEN_EFFECT_WRAPPER = "hidden_effect"


def quote_effect_disclosure(facts, indexed, locale):
    """Preserve declared values and conditions without evaluating script branches."""
    audit = facts.get("effect_audit", ()) if facts else ()
    known, conditional, hidden = [], [], []
    matched = set()
    sources = [indexed, *(indexed.get("after_effects") or ())] if indexed else []
    for source_index, source in enumerate(sources):
        for effect in source.get("effects") or ():
            if not isinstance(effect, dict) or "script" not in effect:
                continue
            path = tuple(effect.get("context_path") or ())
            notes = [row for row in audit if row["script"] == effect["script"] and tuple(row["path"]) == path]
            matched.update((row["script"], tuple(row["path"])) for row in notes)
            item = {**effect, "context_path": list(path),
                    "effect_source": "option" if source_index == 0 else "after",
                    "audit_reasons": [row["reason"] for row in notes]}
            item["hidden_or_unparsed"] = HIDDEN_EFFECT_WRAPPER in path or any(
                row["reason"] in DISCLOSED_ONLY_HOLDS for row in notes)
            if any(segment in BRANCH_KEYS for segment in path) or effect.get("declared_limits"):
                conditional.append({**item, "conditions_evaluated": False,
                                    "unevaluated_conditions": list(effect.get("declared_limits") or ())})
            elif not item["hidden_or_unparsed"]:
                known.append(item)
            if item["hidden_or_unparsed"]:
                hidden.append(item)
        if source.get("effect_summary_truncated"):
            hidden.append({"kind": "truncated_effect_summary", "effect_source": source_index,
                           "unlisted_effects_present": True})
    for row in audit:
        if (row["script"], tuple(row["path"])) in matched:
            continue
        item = {"kind": None, "script": row["script"], "context_path": list(row["path"]),
                "audit_reasons": [row["reason"]], "hidden_or_unparsed": True}
        is_conditional = any(segment in BRANCH_KEYS for segment in row["path"])
        if row["reason"] == "major_irreversible_effect":
            item.update(blocking=True, hidden_or_unparsed=HIDDEN_EFFECT_WRAPPER in row["path"])
            if not is_conditional and not item["hidden_or_unparsed"]:
                known.append(item)
        if item["hidden_or_unparsed"]:
            hidden.append(item)
        if is_conditional:
            conditional.append({**item, "conditions_evaluated": False,
                                "unevaluated_conditions": [], "conditions_text_unparsed": True})
    return {"schema": "ogas.event_effect_disclosure.v1",
            "source": "rule_matched_facts" if facts and indexed else
                      "unmatched_option" if not indexed else "presentation_unavailable",
            "conditions_evaluated": False, "known_effects": known,
            "conditional_effects": conditional, "hidden_or_unparsed": hidden}


class LiveEventOption(FrozenContract):
    option_index: int = Field(ge=0, le=63, strict=True)
    option_key: str = Field(max_length=512)
    available: bool = Field(strict=True)
    visible: bool | None = Field(default=None, strict=True)
    reason_code: str | None = Field(default=None, max_length=96)
    reason_text: str | None = Field(default=None, max_length=4096)


class LiveEventScope(FrozenContract):
    type: str = Field(min_length=1, max_length=64)
    id: int = Field(ge=0, lt=0xFFFFFFFF, strict=True)


class LivePlayerEvent(FrozenContract):
    open_event_id: int = Field(ge=0, le=0x7FFFFFFF, strict=True)
    event_key: str = Field(min_length=1, max_length=512)
    country_id: int = Field(ge=0, lt=0xFFFFFFFF, strict=True)
    scope: LiveEventScope | None = None
    chain_key: str | None = Field(default=None, max_length=512)
    options_truncated: bool = Field(default=False, strict=True)
    options: tuple[LiveEventOption, ...]


def event_category(event_key, event_type=None):
    return classify_event(event_key, event_type).key


def saved_event_candidates(observed, rules=None, *, locale=None):
    """Show definitions beside saved evidence, with no claim of a live option."""
    groups = ("scheduled", "other_player_event_records", "delayed", "first_contacts")
    cards = {}
    for group in groups:
        for row in observed[group]["rows"]:
            key = row["event_key"]
            if key and key not in cards:
                definition = rules.event(key, locale) if rules is not None else None
                category = event_category(key, definition["event_type"] if definition else None)
                cards[key] = {"category": category, "department": DEPARTMENT_BY_CATEGORY[category],
                              "definition": definition, "awaiting_player": None}
    return cards


def department_event_evidence(observed, role):
    """Expose a compact dated situation log without turning records into offers."""
    strategic = role == "supreme_leader"
    definitions = observed.get("definitions", {})
    cards = {key: row for key, row in definitions.items() if strategic or row["department"] == role}
    result = {"game_date": observed["game_date"], "awaiting_player": None,
              "availability_source": observed["availability_source"],
              "instructions": "Save rows describe logged or scheduled entries. Live event decisions require "
                              "current Native offers. Tell the player about player-only choices and leave them open."}
    record_groups = ("scheduled", "other_player_event_records", "delayed")
    for group in record_groups:
        result[group] = [row for row in observed[group]["rows"] if row["event_key"] in cards]
    for group, roles in (("event_log", {"economy"}), ("anomalies", {"economy"}), ("archaeology", {"economy"}),
                         ("first_contacts", {"diplomacy"}), ("situations", {"economy"})):
        if strategic or role in roles:
            result[group] = observed[group]
    if strategic:
        result["agenda"] = observed["agenda"]
    result["definitions"] = {
        key: {**row, "definition": {**row["definition"], "options": [
            {k: v for k, v in option.items() if k not in {"effect_script", "condition_sources"}}
            for option in row["definition"]["options"]
        ]} if row["definition"] else None}
        for key, row in cards.items()
    }
    return result


HOLD_TEXT = {
    "unknown_effect": ("效果未知，留给你决定。", "Some effects are unknown. The choice is yours."),
    "followup_effect_unverified": ("后续事件的效果未知，留给你决定。",
                                  "The follow-up event's effects are unknown. The choice is yours."),
    "major_irreversible_effect": ("这项选择有重大且不可逆的后果，留给你决定。",
                                  "This option has major irreversible consequences. The choice is yours."),
    "irreversible_not_granted": ("尚未授权部门替你执行不可逆的事件选项。",
                                 "You have not authorized irreversible event choices."),
    "rule_option_mismatch": ("无法将游戏中的选项与规则定义对应，留给你决定。",
                             "The game option could not be matched to its rule definition. The choice is yours."),
    "category_not_granted": ("你尚未授权部门处理这类事件。",
                             "You have not authorized the department to answer this category."),
    "event_writer_unavailable": ("当前适配包尚未开放部门代选，请在游戏里决定。",
                                 "This edition does not support department selection yet. Decide in the game."),
    "options_incomplete": ("游戏返回的事件或选项列表不完整，留给你决定。",
                           "The game returned an incomplete event or option list. The choice is yours."),
}


def hold_text(reasons, locale):
    return [HOLD_TEXT[reason][0 if locale == "zh-CN" else 1] for reason in reasons]


def runtime_event_rows(state, country_id):
    """Normalize the session-bound Windows wire response without renumbering options."""
    if (state.get("schema") != "ogas.player_events.v1" or type(state.get("country_id")) is not int
            or state["country_id"] != country_id or type(state.get("truncated")) is not bool
            or not isinstance(state.get("events"), list)):
        raise ValueError("Event response differs from the scoped actor or is incomplete.")
    rows = []
    for event in state["events"]:
        try:
            recipient = event.get("country_id", country_id)
            if type(recipient) is not int or not 0 <= recipient < 0xFFFFFFFF:
                raise ValueError("Invalid runtime event recipient.")
            if recipient != country_id:
                continue
            options = [{"option_index": option["option_index"], "option_key": option["option_key"],
                        "available": option["allowed"], **{k: option[k] for k in
                        ("visible", "reason_code", "reason_text") if k in option}} for option in event["options"]]
            row = {name: event[name] for name in ("open_event_id", "event_key", "scope", "chain_key",
                                                  "options_truncated")}
            if type(row["options_truncated"]) is not bool:
                raise ValueError("Invalid event option completeness.")
            row.update(country_id=recipient, options=options)
            rows.append(LivePlayerEvent.model_validate(row).model_dump())
        except (KeyError, TypeError, ValidationError) as error:
            raise ValueError("Malformed runtime event or option.") from error
    return rows, state["truncated"]


def disabled_event_option(report, target):
    """Lookup an exact visible, disabled choice from an actor-scoped report."""
    for event in report["events"]:
        if event["open_event_id"] == target.get("open_event_id"):
            return next((item for item in event["options"]
                         if item["option_index"] == target.get("option_index") and not item["available"]), None)
    return None


def match_runtime_choices(raw, *, country_id, rules, locale=None, categories=(), role=None,
                          truncated=False, paused=False, irreversible_granted=None):
    """Project the inbox and exact eligible targets from the same live response."""
    events = [LivePlayerEvent.model_validate(row) for row in raw]
    if (any(row.country_id != country_id for row in events)
            or len({row.open_event_id for row in events}) != len(events)):
        raise ValueError("Event response differs from the scoped actor or contains duplicate instances.")
    inbox, offers = [], []
    for event in events:
        definition = rules.event(event.event_key, locale) if rules else None
        presentation = rules.event_presentation(event.event_key, locale) if definition else None
        category = classify_event(event.event_key, definition["event_type"] if definition else None)
        if role not in (None, "supreme_leader", category.department):
            continue
        scope = event.scope.model_dump() if event.scope else None
        event_holds = []
        if truncated or event.options_truncated:
            event_holds.append("options_incomplete")
        if category.key not in categories:
            event_holds.append("category_not_granted")
        title = presentation["title"] if presentation else event.event_key
        row = {"event_key": event.event_key, "open_event_id": event.open_event_id, "category": category.key,
               "category_label": category.label(locale), "department": category.department, "awaiting_player": False,
               "title": title if title != event.event_key else category.label(locale),
               "title_status": "localized" if title != event.event_key else "category_fallback",
               "body": presentation["body"] if presentation else None,
               "body_status": presentation["body_status"] if presentation else "runtime_text_unavailable",
               "open_source": "current_runtime_query", "scope": scope, "chain_key": event.chain_key,
               "options_truncated": truncated or event.options_truncated, "options": []}
        rule_options = {option["definition_ordinal"]: option for option in definition["options"]} if definition else {}
        if len({option.option_index for option in event.options}) != len(event.options):
            raise ValueError("Event response contains duplicate option ordinals.")
        for option in event.options:
            # Older runtimes reported a single combined predicate.
            if option.visible is False or (option.visible is None and not option.available):
                continue
            indexed = rule_options.get(option.option_index)
            names = indexed["text_keys"] if indexed else ()
            text_key = next((key for key in names if option.option_key in (
                key, f"{event.event_key}.option.{key}")), None)
            # A conditional name has no scalar key in the running event. Only a unique
            # conditional slot with the same ordinal can identify that placeholder.
            conditional = (option.option_key == f"{event.event_key}.option." and names
                           and indexed.get("conditional_label")
                           and sum(bool(r.get("conditional_label")) for r in rule_options.values()) == 1)
            same = text_key is not None or bool(conditional)
            facts = presentation["options"].get(option.option_index) if same and presentation else None
            option_holds = list(facts["hold_reasons"]) if facts else ["rule_option_mismatch", "unknown_effect"]
            disclosure = quote_effect_disclosure(facts, indexed if same else None, locale)
            permanent = facts.get("permanent_effects", ()) if facts and irreversible_granted is not None else ()
            if permanent:
                identities = {(row["script"], tuple(row["context_path"])) for row in permanent}
                major = {(row["script"], tuple(row["path"])) for row in facts["effect_audit"]
                         if row["reason"] == "major_irreversible_effect"}
                if major and major <= identities:
                    option_holds.remove("major_irreversible_effect")
                unknown = {(row["script"], tuple(row["path"])) for row in facts["effect_audit"]
                           if row["reason"] == "unknown_effect"}
                if unknown and unknown <= identities and not any(
                    HIDDEN_EFFECT_WRAPPER in path for _, path in unknown
                ):
                    option_holds.remove("unknown_effect")
                disclosure["hidden_or_unparsed"] = [
                    row for row in disclosure["hidden_or_unparsed"]
                    if (row.get("script"), tuple(row.get("context_path", ()))) not in identities
                    or HIDDEN_EFFECT_WRAPPER in row.get("context_path", ())
                ]
                if not irreversible_granted:
                    option_holds.append("irreversible_not_granted")
                for effect in permanent:
                    path, limits = effect["context_path"], effect["declared_limits"]
                    conditional = bool(limits or BRANCH_KEYS.intersection(path))
                    group = "conditional_effects" if conditional else "known_effects"
                    disclosure[group] = [
                        prior for prior in disclosure[group]
                        if (prior["script"], prior["context_path"]) != (effect["script"], path)
                    ]
                    declaration = {**effect, "requires_irreversible_authorization": True,
                                   "hidden_or_unparsed": HIDDEN_EFFECT_WRAPPER in path}
                    if conditional:
                        declaration.update(conditions_evaluated=False, unevaluated_conditions=limits)
                    disclosure[group].append(declaration)
            reasons = [*event_holds, *option_holds]
            blocking = sorted(set(reasons) - DISCLOSED_ONLY_HOLDS)
            messages = hold_text(reasons, locale)
            if irreversible_granted is not None and DISCLOSED_ONLY_HOLDS.intersection(reasons):
                messages = hold_text([r for r in reasons if r not in DISCLOSED_ONLY_HOLDS], locale)
                messages.append("效果未知。" if locale == "zh-CN" else "Some effects are unknown.")
            label = text_key or option.option_key
            if conditional:
                label = " / ".join(dict.fromkeys(rules.event_text(key, locale) or key for key in names))
            elif rules:
                label = rules.event_text(label, locale) or label
            choice = {**option.model_dump(),
                      "label": label,
                      "availability_source": "current_runtime_game_predicate",
                      "eligible_for_quote": option.available and not blocking and role == category.department,
                      "hold_reasons": reasons, "hold_messages": messages,
                      "blocking_hold_reasons": blocking,
                      "effect_disclosure": disclosure,
                      "effect_lines": facts["effect_lines"] if facts else
                                      ["效果未知。" if locale == "zh-CN" else "Effects are unknown."],
                      "rule_match": same,
                      "effect_audit": facts["effect_audit"] if facts else []}
            row["options"].append(choice)
            if choice["eligible_for_quote"]:
                target = SelectEventOptionTarget(open_event_id=event.open_event_id, option_index=option.option_index)
                offers.append((target.model_dump(), {"source": "runtime_open_event", "event_key": event.event_key,
                    "option_key": option.option_key, "category": category.key, "scope": scope,
                    "rule_load_fingerprint": definition["rule_load_fingerprint"],
                    "effective_ast_sha256": definition["effective_ast_sha256"],
                    "effect_disclosure": choice["effect_disclosure"],
                    **({"requires_irreversible_authorization": True} if permanent else {}),
                    **receipt_hints(indexed["effects"])}))
        row["hold_reasons"] = sorted(set(event_holds).union(*(option["hold_reasons"] for option in row["options"])))
        row["hold_messages"] = list(dict.fromkeys(hold_text(event_holds, locale) + [
            message for option in row["options"] for message in option["hold_messages"]]))
        row["disposition"] = ("department_review" if any(option["available"] and not option["blocking_hold_reasons"]
                                                         for option in row["options"])
                              else "blocked")
        inbox.append(row)
    return {"schema": SCHEMA, "events": inbox, "truncated": truncated}, offers


def runtime_choice_payload(target):
    """One seam for the T-116 request; scope and actor remain Runtime-owned."""
    selected = SelectEventOptionTarget.model_validate(target)
    return selected.open_event_id, selected.option_index


def receipt_hints(effects):
    """Declared secondary evidence for direct country effects, never settlement proof."""
    followups, flags, modifiers, resources = set(), set(), set(), set()
    scoped_modifiers = []
    for effect in effects:
        if not isinstance(effect, dict):
            continue
        [(key, value)] = parse_clausewitz(effect["script"])
        members = dict(value) if isinstance(value, list) else {}
        path = effect["context_path"]
        if (key in {"add_modifier", "remove_modifier"} and len(path) in {1,2}
                and path[-1].startswith("event_target:") and path[:-1] in ([],["owner"])):
            marker = value if isinstance(value,str) else members.get("modifier")
            if marker:
                scoped_modifiers.append({"modifier":marker,"context_path":path,"operation":key})
        if path not in ([],["owner"]):
            continue
        if key == "country_event" and members.get("id"):
            followups.add(members["id"])
        elif key in {"set_country_flag", "remove_country_flag"} and isinstance(value, str):
            flags.add(value)
        elif key in {"add_modifier", "remove_modifier"}:
            marker = value if isinstance(value, str) else members.get("modifier")
            if marker:
                modifiers.add(marker)
        elif key in {"add_resource", "add_resources", "remove_resource"}:
            resources.update(key for key, amount in members.items()
                             if isinstance(amount, str) and amount.lstrip("-").replace(".", "", 1).isdecimal())
    return {"followups": sorted(followups), "country_flags": sorted(flags), "country_modifiers": sorted(modifiers),
            "resource_keys": sorted(resources), "scoped_modifiers":scoped_modifiers}
