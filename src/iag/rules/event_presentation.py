"""Localized event prose kept separate from source scripts and selectors."""

from .event_choices import GAME_COLOR_CODE, GAME_TEXT_PLACEHOLDER, LOCALIZATION_ALIAS


def localized_text(rules, key, locale):
    if not key:
        return None
    language = "zh-CN" if locale == "zh-CN" else "en"

    def resolve(key, trail):
        if alias := LOCALIZATION_ALIAS.fullmatch(key):
            key = alias[1]
        if key in trail:
            return None
        row = rules.label(key, language)
        if row is None:
            return None
        text = LOCALIZATION_ALIAS.sub(
            lambda match: resolve(match[1], (*trail, key)) or match[0], row["text"])
        if GAME_TEXT_PLACEHOLDER.search(text):
            return None
        return GAME_COLOR_CODE.sub("", text).replace(r"\n", "\n").strip() or None

    return resolve(key, ())


def event_title(rules, key, locale):
    record = rules._definition(key, "events")
    if record:
        _, event, _ = record
        title = event.scalar("title")
        if title and (localized := localized_text(rules, title, locale)):
            return localized
    return localized_text(rules, key, locale) or key


def event_presentation(rules, key, locale):
    from .event_effects import option_facts, permanent_effects

    record = rules._definition(key, "events")
    if record is None:
        return None
    _, event, _ = record
    descriptions = tuple(event.all("desc"))
    unconditional = [node.value or node.scalar("text") for node in descriptions
                     if not node.all("trigger") and not node.all("triggered_desc")]
    # The live reply carries no selected description variant or variable scope.
    body = (rules.event_text(unconditional[0], locale) if len(descriptions) == len(unconditional) == 1
            else rules.event_text(f"{key}.desc", locale) if not descriptions else None)
    after = event.all("after")
    options = {}
    for ordinal, option in enumerate(event.all("option")):
        nodes = (*(node for node in option.children or () if node.key != "name"),
                 *(child for phase in after for child in phase.children or ()))
        options[ordinal] = {**option_facts(nodes, rules, locale),
                            "permanent_effects": permanent_effects(nodes, event.key)}
    for option in options.values():
        if not option["effect_lines"] and not option["hold_reasons"]:
            option["effect_lines"] = ["脚本未声明直接效果。" if locale == "zh-CN" else "The script declares no direct effect."]
    return {"title": event_title(rules, key, locale), "body": body,
            "body_status": "localized" if body else "runtime_text_unavailable", "options": options}
