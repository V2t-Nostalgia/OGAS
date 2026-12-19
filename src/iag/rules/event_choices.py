"""Static event choices from the effective rule AST and installed localization."""
from functools import lru_cache
from hashlib import sha256
import re

from .inline_facts import expand_definition

LANGUAGES = {"en": "english", "zh-CN": "simp_chinese"}
LOCALIZED_LINE = re.compile(r'^\s*([^\s:#]+):\s*\d*\s*"((?:\\.|[^"\\])*)"\s*(?:#.*)?$')
LOCALIZATION_ALIAS = re.compile(r"\$([\w.-]+)\$")
GAME_TEXT_PLACEHOLDER = re.compile(r"\[[^\]]+\]|\$[^$]+\$")
GAME_COLOR_CODE = re.compile(r"§[A-Za-z0-9!]")
CONDITIONS = {"trigger", "allow", "limit"}
PRESENTATION = {"name", "custom_tooltip", "tooltip", "icon", "sound", "ai_chance", "default"}
EFFECT_KEYS = {
    "add_resource": "resources", "add_resources": "resources", "remove_resource": "resources",
    "add_monthly_resource_mult": "resources", "add_modifier": "modifier", "remove_modifier": "modifier",
    "country_event": "followup_event", "planet_event": "followup_event", "fleet_event": "followup_event",
    "ship_event": "followup_event", "first_contact_event": "followup_event", "situation_event": "followup_event",
    "set_first_contact_stage": "first_contact_stage", "start_situation": "situation",
    "set_situation_approach": "situation", "begin_event_chain": "chain", "end_event_chain": "chain",
    "set_country_flag": "flag", "remove_country_flag": "flag", "set_planet_flag": "flag",
    "remove_planet_flag": "flag", "set_global_flag": "flag", "set_first_contact_flag": "flag",
    "set_timed_country_flag": "flag", "set_timed_planet_flag": "flag",
    "add_deposit": "deposit", "clear_deposits": "deposit", "generate_lcluster_clue": "event_chain_clue",
}


def script(node):
    prefix = f"{node.key} {node.operator} " if node.key is not None else ""
    if node.children is not None:
        return prefix + "{ " + " ".join(script(child) for child in node.children) + " }"
    return prefix + (f'"{node.value}"' if node.quoted else node.value or "")


def _labels(nodes):
    def texts(node):
        for child in node.children or ():
            if child.key == "text" and child.value:
                yield child.value
            elif child.key in {"trigger", "if", "else_if", "else"}:
                yield from texts(child)
    return list(dict.fromkeys(key for node in nodes
                             for key in ([node.value] if node.value else texts(node))))


def summarize_effects(nodes, path=(), guards=()):
    for node in nodes:
        key = node.key
        if key in CONDITIONS or key in PRESENTATION:
            continue
        if key in EFFECT_KEYS:
            yield {"kind": EFFECT_KEYS[key], "script": script(node), "context_path": list(path),
                   "declared_limits": list(guards)}
        elif node.children:
            limits = tuple(script(child) for child in node.all("limit"))
            yield from summarize_effects(node.children, (*path, key or "anonymous"), (*guards, *limits))


def _option(option, ordinal):
    effects = list(summarize_effects(option.children or ()))
    names = list(option.all("name"))
    return {"definition_ordinal": ordinal, "text_keys": _labels(names),
            "conditional_label": bool(names) and all(n.children and list(n.all("trigger")) for n in names),
            "scripted_default": option.scalar("default"),
            "conditions": [script(child) for child in option.children or () if child.key in CONDITIONS],
            "effects": effects[:24], "effect_summary_truncated": len(effects) > 24,
            "effect_script": [script(child) for child in option.children or ()
                              if child.key not in CONDITIONS | PRESENTATION]}


def _files(layers, language):
    selected = {}
    for layer in layers:
        for replacement in layer.replace_paths:
            prefix = replacement.rstrip("/") + "/"
            selected = {key: row for key, row in selected.items() if not key.startswith(prefix)}
        directory = layer.root / "localisation" / language
        for path in sorted(directory.rglob(f"*_l_{language}.yml")):
            if path.is_file() and path.resolve().is_relative_to(layer.root.resolve()):
                selected[path.relative_to(layer.root).as_posix()] = (layer.ordinal, path)
    return tuple((key, path) for key, (_, path) in sorted(selected.items(), key=lambda row: (row[1][0], row[0])))


class EventChoiceRules:
    def __init__(self, index):
        self.index = index
        self.layers = index.load_plan.layers
        self._localization = lru_cache(maxsize=2)(self._localization)
        self._definition = lru_cache(maxsize=128)(self._definition)
        self._reverse_labels = lru_cache(maxsize=2)(self._reverse_labels)
        self._lines = lru_cache(maxsize=16)(self._lines)

    def _localization(self, locale):
        labels = {}
        for relative, path in _files(self.layers, LANGUAGES[locale]):
            for line in path.read_text("utf-8-sig", errors="replace").splitlines():
                if match := LOCALIZED_LINE.match(line):
                    labels[match[1]] = {"text": match[2].replace(r'\"', '"'), "key": match[1], "language": locale,
                                        "source": relative, "rendering": "static_template"}
        return labels

    def label(self, key, locale):
        if locale not in LANGUAGES or not key:
            return None
        return self._localization(locale).get(key)

    def _reverse_labels(self, locale):
        labels = {}
        for key, label in self._localization(locale).items():
            text = GAME_COLOR_CODE.sub("", label["text"]).strip()
            if text and not GAME_TEXT_PLACEHOLDER.search(text):
                labels.setdefault(" ".join(text.split()).casefold(), []).append(key)
        return labels

    def translate_display_text(self, text, locale, *, key_prefix=""):
        """Reverse an exact static label when the effective translations agree."""
        lookup = " ".join(text.split()).casefold()
        source = "en" if locale == "zh-CN" else "zh-CN"
        values = {label for key in self._reverse_labels(source).get(lookup, ())
                  if key.startswith(key_prefix) and not key.endswith("_desc")
                  and (label := self.display_label(key, locale)) != key}
        return values.pop() if len(values) == 1 else None

    def _definition(self, key, family):
        definitions = self.index.lookup(key, family=family)
        if len(definitions) != 1:
            return None
        definition, = definitions
        root, = self.index.definition_nodes(definition.definition_id)
        expanded, origins = expand_definition(self.index, root, definition.source)
        return definition, expanded, origins

    def _lines(self, source):
        from pathlib import Path

        path = Path(source.absolute_path)
        if not path.is_file():
            return []
        raw = path.read_bytes()
        return raw.decode("utf-8-sig", errors="replace").splitlines() if sha256(raw).hexdigest() == source.sha256 else []

    def _condition_source(self, child, origins, default):
        source, _ = origins.get(id(child), (default, ()))
        end = child.end_line or child.line
        lines = self._lines(source) if child.line > 0 else []
        return {"path": source.relative_path, "start_line": child.line, "end_line": end,
                "source_text": "\n".join(lines[child.line - 1:end]) if lines else None}

    def event_labels(self, key, locale):
        """Resolve display text without reading trigger or effect source lines."""
        record = self._definition(key, "events")
        if record is None:
            return None, None, []
        _, root, _ = record
        title = self.display_label(root.scalar("title"), locale)
        options = []
        for ordinal, option in enumerate(root.all("option")):
            keys = _labels(option.all("name"))
            options.append({"definition_ordinal": ordinal, "labels": [
                {"key": name, "text": self.display_label(name, locale)}
                for name in keys
            ], "available": None})
        return root.key, title, options

    def display_label(self, key, locale):
        if not key:
            return None
        if alias := LOCALIZATION_ALIAS.fullmatch(key):
            key = alias[1]
        text = (self.label(key, locale) or {}).get("text")
        if not text or GAME_TEXT_PLACEHOLDER.search(text):
            return key
        return GAME_COLOR_CODE.sub("", text).strip() or key

    def event_text(self, key, locale):
        from .event_presentation import localized_text

        return localized_text(self, key, locale)

    def event_title(self, key, locale):
        from .event_presentation import event_title

        return event_title(self, key, locale)

    def event_presentation(self, key, locale):
        from .event_presentation import event_presentation

        return event_presentation(self, key, locale)

    def event(self, key, locale=None):
        record = self._definition(key, "events")
        if record is None:
            return None
        definition, root, origins = record
        title = root.scalar("title")
        options = [_option(option, ordinal) for ordinal, option in enumerate(root.all("option"))]
        for row, option in zip(options, root.all("option"), strict=True):
            row["labels"] = [label for key in row["text_keys"] if (label := self.label(key, locale))]
            row["condition_sources"] = [self._condition_source(child, origins, definition.source)
                                        for child in option.children or () if child.key in CONDITIONS]
        return {"event_key": key, "event_type": root.key, "title_key": title, "title": self.label(title, locale),
                "source": f"{definition.source.relative_path}:{root.line}",
                "source_sha256": definition.source.sha256,
                "effective_ast_sha256": sha256(script(root).encode("utf-8")).hexdigest(),
                "rule_load_fingerprint": self.index.load_plan.fingerprint,
                "conditions": [script(child) for child in root.children or () if child.key in {"trigger", "abort_trigger"}],
                "scripted_auto_select": root.scalar("auto_select"),
                "options": options, "availability": None, "effect_summary": "declared_effects_only_no_script_evaluation",
                "ordinal_source": "effective_rule_definition_order_live_runtime_must_confirm"}

    def situation(self, key, locale=None):
        record = self._definition(key, "situations")
        if record is None:
            return None
        definition, root, _ = record
        return [{"key": name, "label": self.label(name, locale),
                 "conditions": [script(child) for child in row.children or () if child.key in {"potential", "allow", "trigger"}],
                 "source": f"{definition.source.relative_path}:{row.line}", "available": None}
                for row in root.all("approach") if (name := row.scalar("name"))]
