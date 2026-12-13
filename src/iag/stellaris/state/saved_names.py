"""Resolve saved name trees with the caller's Paradox localisation lookup."""
from functools import lru_cache
from collections.abc import Mapping
from pathlib import Path
import re

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.planet_profiles import STRUCTURAL_TOKEN_RE

LOC_LINE = re.compile(r'^\s*([^\s:#]+):\d*\s+"((?:[^"\\]|\\.)*)"')
UNRESOLVED = re.compile(r'%[^%]+%|\$[^$]+\$|\[[^\]]+\]')
NAME_TOKEN = re.compile(r'\$([\w.-]+)\$|\[([\w.]+)\]|%([\w.-]+)%')
NAME_COLOR = re.compile(r'§[A-Za-z0-9!]')
ORDINAL_SELECTOR = re.compile(r'n(\d+)\+(\d+)(?:\+\((\d+)-(\d+)\))?')


@lru_cache(maxsize=4)
def game_localization(game_root: Path, language: str) -> dict[str, str]:
    names = {}
    directory = game_root / "localisation" / language
    for path in sorted(directory.rglob(f"*_l_{language}.yml")):
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            match = LOC_LINE.match(line)
            if match:
                names[match[1]] = match[2].replace(r'\"', '"')
    return names


def english_localization(game_root: Path) -> dict[str, str]:
    return game_localization(game_root, "english")


def anonymous_blocks(block: str):
    """Ordered anonymous child blocks, with nested structures left intact."""
    depth = 0
    start = 0
    for token in STRUCTURAL_TOKEN_RE.finditer(block):
        if token.group() == "{":
            if depth == 0:
                start = token.end()
            depth += 1
        elif token.group() == "}":
            depth -= 1
            if depth == 0:
                yield block[start:token.start()]


def _child_block(text: str, key: str) -> str:
    # These name objects nest key/variables/value; support compact fixtures too.
    for match in re.finditer(rf'(?<![\w"]){re.escape(key)}\s*=\s*(?=\{{)', text):
        if sum(1 if t.group() == "{" else -1 if t.group() == "}" else 0
               for t in STRUCTURAL_TOKEN_RE.finditer(text, 0, match.start())) != 0:
            continue
        return next(anonymous_blocks(text[match.end():]), "")
    return ""


def saved_object_name(block: str) -> dict | None:
    """Preserve a saved name's format tree for rendering in the player's locale."""
    def read(node):
        entries = dict(parse_clausewitz(node))
        key = entries.get("key")
        if not isinstance(key, str) or not key:
            return None
        name = {"key": key}
        if entries.get("literal") == "yes":
            name["literal"] = True
        variables = {}
        for item in anonymous_blocks(_child_block(node, "variables")):
            variable = dict(parse_clausewitz(item)).get("key")
            if isinstance(variable, str) and (value := read(_child_block(item, "value"))):
                variables[variable] = value
        if variables:
            name["variables"] = variables
        return name

    node = _child_block(block, "name")
    if node:
        return read(node)
    for match in re.finditer(r'(?<![\w"])name\s*=\s*("(?:[^"\\]|\\.)*")', block):
        depth = sum(1 if token.group() == "{" else -1 if token.group() == "}" else 0
                    for token in STRUCTURAL_TOKEN_RE.finditer(block, 0, match.start()))
        if depth == 0:
            value = dict(parse_clausewitz(f"name={match[1]}")).get("name")
            if value:
                return {"key": value, "literal": True}
    return None


def _sequence_number(key, value, lookup):
    """Use the game's decimal/ordinal formats used by sequential fleet names."""
    if key == "C" and lookup("C"):
        return str(value)
    pattern = lookup(key)
    if pattern is None:
        return None
    rules = [rule.strip() for rule in pattern.split(",")]
    if rules[0] == "-1":
        value -= 1
        rules = rules[1:]
    for rule in rules:
        selector, sep, display = rule.partition(":")
        if not sep:
            return None
        match = ORDINAL_SELECTOR.fullmatch(selector)
        applies = selector == "def" or (selector.isdecimal() and value == int(selector))
        if match:
            period, start, low, high = match.groups()
            remainder = value % int(period) - int(start)
            applies = int(low or 0) <= remainder <= int(high or 0)
        if applies:
            display = display.replace("$C$", str(value))
            return display if not UNRESOLVED.search(display) else None
    return None


def resolve_saved_object_name(name, lookup):
    """Return localized text and unchanged raw leaf names used along the way."""
    raw_leaves = set()

    def expand(template, variables, path, number=None):
        def substitute(match):
            key = match[1] or match[2] or match[3]
            if key in variables:
                value = resolve(variables[key], path)
            elif match[2] is not None:
                value = None
            elif number is not None:
                value = _sequence_number(key, number, lookup)
            else:
                value = resolve({"key": key}, path, allow_raw=False)
            return value if value is not None else match[0]

        rendered = NAME_COLOR.sub("", NAME_TOKEN.sub(substitute, template)).strip()
        return rendered if rendered and not UNRESOLVED.search(rendered) else None

    def resolve(node, path, *, allow_raw=True):
        key = node["key"]
        if node.get("literal"):
            return key
        # Track localization aliases independently from nested save objects, which can reuse a format.
        if key in path:
            return None
        variables = node.get("variables", {})
        if not variables and (alias := NAME_TOKEN.fullmatch(key)) and alias[1]:
            return resolve({"key": alias[1]}, path | {key}, allow_raw=False)
        if key == "%SEQ%":
            fmt = variables.get("fmt", {}).get("key")
            num = variables.get("num", {}).get("key", "")
            template = lookup(fmt) if fmt else None
            return expand(template, {}, path | {key}, int(num)) if template and num.isascii() and num.isdecimal() else None
        if key == "%ADJ%" and "1" in variables:
            return resolve(variables["1"], path)
        if key == "%ADJECTIVE%" and "adjective" in variables and "1" in variables:
            adjective = resolve(variables["adjective"], path)
            tail = resolve(variables["1"], path)
            template = lookup("adj_format")
            return _adjective(adjective, tail, {"adj_format": template or "adj $1$"}) if adjective and tail else None
        if key == "%ADJECTIVE%" and "adjective" in variables:
            return resolve(variables["adjective"], path)
        if key == "%LEADER_2%" and {"1", "2"} <= variables.keys():
            return expand(lookup("TWO_NAMES_FORMAT") or "$1$ $2$", variables, path)
        template = lookup(key)
        if template is not None:
            rendered = expand(template, variables, path if variables else path | {key})
            if rendered and "1" in variables and rendered == NAME_COLOR.sub("", template).strip():
                tail = resolve(variables["1"], path)
                return _adjective(rendered, tail, {"adj_format": lookup("adj_format") or "adj $1$"}) if tail else None
            return rendered
        if allow_raw and not variables and not UNRESOLVED.search(key) and "_" not in key and not key.isdecimal():
            # Procedural names are often stored as a bare key with no localization entry.
            raw_leaves.add(key)
            return key
        return None

    return resolve(name, frozenset()), sorted(raw_leaves)


def _adjective(adjective: str, name: str, localization: dict[str, str]) -> str:
    # name_system_l_english.yml defines how to join an adjective without $1$.
    return localization.get("adj_format", "adj $1$").replace("adj", adjective, 1).replace("$1$", name)


def country_name(block: str, country_id: int, localization: dict[str, str] | None = None) -> dict:
    name = saved_object_name(block)
    projection = name_projection(name, localization or {}, str(country_id))
    return {key: value for key, value in projection.items() if key != "saved_name"}


def name_projection(name, localization: Mapping[str, str], fallback=None) -> dict:
    display = resolve_saved_object_name(name, localization.get)[0] if name else None
    resolution = "resolved" if display else "unresolved" if name else "missing"
    if name and not display and name["key"] == "PREFIX_NAME_FORMAT":
        variables = name.get("variables", {})
        if variables.get("PREFIX", {}).get("key") == "%ACRONYM%" and "NAME" in variables:
            # The saved base and suffix are reproducible without guessing the game's generated initials.
            display = resolve_saved_object_name(variables["NAME"], localization.get)[0]
            if display:
                resolution = "partial"
    return {"name": display or fallback,
            "name_key": name["key"] if name and not name.get("literal") else None,
            "name_resolution": resolution,
            "saved_name": name}


def leader_name(block: str, leader_id: int, localization: Mapping[str, str]) -> dict:
    name = _child_block(block, "name")
    full_name = _child_block(name, "full_names")
    tree = saved_object_name("name={" + full_name + "}") if full_name else saved_object_name(block)
    return name_projection(tree, localization, str(leader_id))

