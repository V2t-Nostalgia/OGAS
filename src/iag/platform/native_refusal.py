"""Readable presentation of the game's native validation text."""
import re
import unicodedata

COLOR = re.compile(r"[\x11§][A-Za-z0-9!]")
ICON = re.compile(r"(?:\x13|£)([a-zA-Z_][\w.-]*)(?:\|\d+)?(?:\x13|£)?")
TRIGGER = re.compile(r"^\x13trigger_(yes|no)\x13\s*")
TECHNOLOGY = re.compile(r"^\x13(?:physics|society|engineering)\|\d+\s+(.+)$")
RESOURCE = re.compile(r"\x13([a-zA-Z_][\w.-]*)\|\d+\s+([+-]?\d+(?:\.\d+)?)")
HIGHLIGHT = re.compile(r"\x11[YHT]|§[YHT]")
HAN = re.compile(r"[\u3400-\u9fff]")


def _plain(value):
    value = ICON.sub("", COLOR.sub("", value))
    return " ".join("".join(c for c in value if unicodedata.category(c) != "Cc").split())


def raw_native_refusal(receipt, backend=None):
    """Read explicit Runtime text; keep internal classification separate."""
    evidence = receipt.get("evidence") or {}
    native = evidence.get("native_result") or {}
    native_evidence = native.get("evidence") or {}
    for row in (backend or {}, native_evidence.get("backend_evidence") or {}, native_evidence, evidence, receipt):
        validation = row.get("native_validation") or {}
        execution = row.get("execution_receipt") or {}
        for origin in (validation, row, execution.get("native_validation") or {}, execution):
            value = origin.get("native_reason")
            if isinstance(value, str) and value.strip():
                return value
    # Existing receipts can carry the engine string as their only summary field.
    for key in ("error", "summary_zh"):
        value = receipt.get(key)
        if isinstance(value, str) and any(token in value for token in ("\x11", "\x13", "§")):
            return value
    return None


def present_native_refusal(raw, language, labels=None):
    """Render flags, icons and checked localized labels, retaining the raw receipt."""
    zh = language == "zh-CN"
    locale = "zh-CN" if zh else "en"
    original = False

    def quoted(value):
        nonlocal original
        original = True
        return f"游戏原文「{value}」" if zh else f'game text “{value}”'

    def translated(value, prefix=""):
        return labels.translate_display_text(value, locale, key_prefix=prefix) if labels else None

    def source_language(value):
        return bool(re.search(r"[A-Za-z]", value) and not HAN.search(value)) if zh else bool(HAN.search(value))

    def label(value, prefix=""):
        return translated(value, prefix) or (quoted(value) if source_language(value) else value)

    def resource(match):
        key, amount = match.groups()
        display = labels.display_label(key, locale) if labels else None
        name = display if display and display != key else label(key)
        return f"{name} {amount}" if zh else f"{amount} {name}"

    def fragment(line, status):
        clean = COLOR.sub("", line)
        if tech := TECHNOLOGY.fullmatch(clean):
            name = label(_plain(tech[1]), "tech_")
            if status == "yes":
                return f"科技条件已满足（{name}）" if zh else f"technology requirement met ({name})"
            if status == "no":
                return f"需要研究{name}" if zh else f"requires the technology {name}"
            return f"科技条件（{name}）" if zh else f"technology requirement ({name})"
        if resources := list(RESOURCE.finditer(clean)):
            formatted = ("、" if zh else ", ").join(resource(match) for match in resources)
            heading = _plain(clean[:resources[0].start()]).strip(" :：")
            if heading == "Lacking" or heading == "缺少":
                return f"资源不足（{formatted}）" if zh else f"insufficient resources ({formatted})"
            if heading in ("Cost", "花费", "成本"):
                return f"花费（{formatted}）" if zh else f"cost ({formatted})"
            clean = RESOURCE.sub(resource, clean)
        value = _plain(clean).strip(" .。!！:：")
        if not value:
            return ""
        direct = translated(value)
        if direct:
            value = _plain(direct).strip(" .。!！:：")
        else:
            foreign = source_language(value)
            for marker in HIGHLIGHT.finditer(line):
                end = re.search(r"[\x11§]!", line[marker.end():])
                if not end:
                    continue
                selected = _plain(line[marker.end():marker.end()+end.start()])
                if selected and (localized := translated(selected)):
                    value = value.replace(selected, localized, 1)
            if foreign:
                value = quoted(value)
        if status == "yes":
            return f"已满足（{value}）" if zh else f"requirement met ({value})"
        return value

    roots = []
    stack = []
    for line in raw.splitlines():
        indent = len(line) - len(line.lstrip())
        value = line.strip()
        trigger = TRIGGER.match(value)
        status = trigger[1] if trigger else None
        text = fragment(value[trigger.end():] if trigger else value, status)
        if not text:
            continue
        while stack and stack[-1][0] >= indent:
            stack.pop()
        row = (indent, text, [])
        (stack[-1][2] if stack else roots).append(row)
        stack.append(row)

    separator = "、" if zh else " / "

    def flatten(rows):
        return separator.join(text + ((f"（{flatten(children)}）" if zh else f" ({flatten(children)})")
                      if children else "") for _, text, children in rows)

    body = flatten(roots)
    if not body:
        return {"text": "游戏拒绝了这项操作，未给出可读原因。" if zh
                else "The game rejected this action without a readable reason.",
                "source": "game", "contains_game_text": False}
    if not zh and body[0].isalpha():
        body = body[0].upper() + body[1:]
    return {"text": body + ("。" if zh else "."), "source": "game",
            "contains_game_text": original}
