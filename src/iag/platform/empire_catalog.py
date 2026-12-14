"""Empire designer: the game's own option lists, one design as plain fields, and its rules.

The lists are read from the installed game, so they follow its version and DLC.
A design is always written by changing named fields of an existing design; text
the designer does not understand stays byte for byte as the game wrote it.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import colorsys
import re

from iag.stellaris.empires.user_designs import _fields
from iag.stellaris.state.saved_names import name_projection, saved_object_name

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|#[^\r\n]*|[{}]|[<>]=?|=|[^\s{}=<>#"]+')
_SCOPES = {"authority", "ethics", "civics", "origin", "species_class", "species_archetype", "country_type"}
_IGNORED = {"text", "show_if_met", "custom_tooltip", "hidden_trigger"}
ETHIC_POINTS = 3
CIVIC_SLOTS = 2
_TRAIT_POINTS = {"BIOLOGICAL": (2, 5), "LITHOID": (2, 5), "ROBOT": (1, 5), "MACHINE": (1, 5)}
AUTHORITY_TRAITS = {"auth_hive_mind": "trait_hive_mind"}
NAME_FIELDS = ("name", "adjective", "ship_prefix", "planet_name", "system_name")
SPECIES_NAMES = {"name": "species_name", "plural": "species_plural", "adjective": "species_adjective"}


def parse(text):
    """Paradox script as nested [(key, value)] rows; a bare value has key None."""
    tokens = [m[0] for m in _TOKEN.finditer(text) if not m[0].startswith("#")]
    at = 0

    def block():
        nonlocal at
        rows = []
        while at < len(tokens) and tokens[at] != "}":
            token = tokens[at]
            at += 1
            if token == "{":
                rows.append((None, block()))
                at += 1
            elif at < len(tokens) and tokens[at] in ("=", "<", ">", "<=", ">="):
                at += 1
                value = tokens[at] if at < len(tokens) else ""
                at += 1
                if value == "{":
                    value = block()
                    at += 1
                elif value in ("hsv", "rgb") and at < len(tokens) and tokens[at] == "{":
                    at += 1
                    value = [(None, value), *block()]
                    at += 1
                else:
                    value = value.strip('"')
                rows.append((token.strip('"'), value))
            else:
                rows.append((None, token.strip('"')))
        return rows

    return block()


def _get(rows, key, default=None):
    return next((value for name, value in rows if name == key), default)


def _all(rows, key):
    return [value for name, value in rows if name == key]


def _bare(rows):
    return [value for name, value in rows or () if name is None and isinstance(value, str)]


def _definitions(root, relative, pattern="*.txt"):
    for path in sorted((root / relative).glob(pattern)):
        try:
            rows = parse(path.read_text("utf-8-sig", errors="replace"))
        except (OSError, IndexError):
            continue
        for key, value in rows:
            if key and isinstance(value, list):
                yield key, value, path.name


def holds(rows, context, triggers, scope=None, mode="all"):
    """True, False, or None when the script uses something this reader does not know."""
    results = []
    for key, value in rows or ():
        if key in _IGNORED:
            continue
        if key == "value" and scope:
            results.append(value in context.get(scope, ()))
        elif key in _SCOPES and isinstance(value, list):
            results.append(holds(value, context, triggers, key))
        elif key in ("NOT", "NOR") and isinstance(value, list):
            results.append(holds(value, context, triggers, scope, "none"))
        elif key in ("OR", "AND", "NAND") and isinstance(value, list):
            limit = holds(_get(value, "limit", []), context, triggers, scope)
            if limit is not True:
                # A limited block applies only while its limit holds.
                results.append(True if limit is False else None)
                continue
            value = [row for row in value if row[0] != "limit"]
            inner = holds(value, context, triggers, scope, "any" if key == "OR" else "all")
            results.append(inner if key != "NAND" or inner is None else not inner)
        elif key == "always":
            results.append(value == "yes")
        elif key in ("host_has_dlc", "local_has_dlc", "has_dlc"):
            results.append(value in context["dlcs"])
        elif key == "is_nomadic" and isinstance(value, str):
            results.append(value == context.get("is_nomadic", "no"))
        elif key and isinstance(value, str) and value in ("yes", "no"):
            known = triggers(key)
            results.append(None if known is None else known == (value == "yes"))
        else:
            results.append(None)
    if mode == "any":
        return True if True in results else None if None in results else False
    if mode == "none":
        return False if True in results else None if None in results else True
    return False if False in results else None if None in results else True


def _color(value):
    numbers = [float(v) for v in _bare(value) if re.fullmatch(r"-?[0-9.]+", v)]
    if len(numbers) < 3:
        return None
    if "hsv" in _bare(value):
        numbers = [c * 255 for c in colorsys.hsv_to_rgb(*numbers[:3])]
    return "#" + "".join(f"{max(0, min(255, round(c))):02x}" for c in numbers[:3])


def _variables(root):
    values = {}
    for path in sorted((root / "common/scripted_variables").glob("*.txt")):
        text = path.read_text("utf-8-sig", errors="replace")
        for name, value in re.findall(r"(?m)^\s*(@\w+)\s*=\s*(-?[0-9.]+)", text):
            values[name] = float(value)
    return values


@lru_cache(maxsize=4)
def _raw(root: Path, dlcs: frozenset):
    """Every definition the designer needs, with its conditions kept as parsed script."""
    from .single_player import _triggers

    triggers = _triggers(root, dlcs)
    context = {"dlcs": dlcs, "country_type": {"default"}}
    variables = _variables(root)

    def playable(rows):
        return holds(_get(rows, "playable", []), context, triggers) is not False

    def number(value, default):
        if isinstance(value, str) and value.startswith("@"):
            return variables.get(value, default)
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    archetypes = {}
    for key, rows, _ in _definitions(root, "common/species_archetypes"):
        base = _TRAIT_POINTS.get(key) or _TRAIT_POINTS.get(_get(rows, "inherit_trait_points_from"), (2, 5))
        archetypes[key] = (int(number(_get(rows, "species_trait_points"), base[0])),
                           int(number(_get(rows, "species_max_traits"), base[1])))
    portraits = {}
    for _, rows, _ in _definitions(root, "common/portrait_sets"):
        found = list(_bare(_get(rows, "portraits", [])))
        for extra in _all(rows, "conditional_portraits"):
            if holds(_get(extra, "playable", []), context, triggers) is not False:
                found += _bare(_get(extra, "portraits", []))
        portraits.setdefault(_get(rows, "species_class"), []).extend(dict.fromkeys(found))
    classes = {}
    for key, rows, _ in _definitions(root, "common/species_classes"):
        archetype = _get(rows, "archetype")
        if archetype in _TRAIT_POINTS and playable(rows) and portraits.get(key):
            classes[key] = dict(archetype=archetype, portraits=list(dict.fromkeys(portraits[key])),
                                possible=_get(rows, "possible", []), auto_trait=_get(rows, "trait"),
                                points=archetypes.get(archetype, _TRAIT_POINTS[archetype]))
    traits = {}
    for key, rows, name in _definitions(root, "common/traits", "*species_traits*.txt"):
        allowed = _bare(_get(rows, "allowed_archetypes", []))
        if (name.startswith(("000_", "01_", "03_")) or _get(rows, "initial") == "no"
                or not set(allowed) & set(_TRAIT_POINTS) or not playable(rows)):
            continue
        traits[key] = dict(cost=int(number(_get(rows, "cost"), 0)), archetypes=allowed,
                           classes=_bare(_get(rows, "species_class", [])),
                           opposites=_bare(_get(rows, "opposites", [])))
    ethics = {}
    for key, rows, _ in _definitions(root, "common/ethics"):
        if "_absolute_" not in key and _get(rows, "cost") and playable(rows):
            ethics[key] = dict(cost=int(number(_get(rows, "cost"), 1)), category=_get(rows, "category"))
    authorities = {key: rows for key, rows, _ in _definitions(root, "common/governments/authorities")
                   if playable(rows) and holds(_get(rows, "potential", []), context, triggers) is not False}
    civics, origins = {}, {}
    for key, rows, name in _definitions(root, "common/governments/civics"):
        if "non_playable" in name or not playable(rows) or _get(rows, "pickable_at_start") == "no":
            continue
        (origins if _get(rows, "is_origin") == "yes" else civics)[key] = rows
    planets = [key for key, rows, _ in _definitions(root, "common/planet_classes") if _get(rows, "initial") == "yes"]
    ships = [key for key, rows, _ in _definitions(root, "common/graphical_culture")
             if holds(_get(rows, "selectable", []), context, triggers) is not False
             and _get(rows, "ship_color") is not None]
    name_lists = [key for key, rows, _ in _definitions(root, "common/name_lists")
                  if holds(_get(rows, "selectable", []), context, triggers) is not False and key != "default"]
    colors = {}
    path = root / "flags/colors.txt"
    if path.is_file():
        for key, rows in _get(parse(path.read_text("utf-8-sig", errors="replace")), "colors", []):
            css = _color(_get(rows, "flag", [])) if key and isinstance(rows, list) else None
            if css:
                colors[key] = css
    flags = {}
    if (root / "flags").is_dir():
        for entry in sorted((root / "flags").iterdir()):
            files = sorted(p.name for p in entry.glob("*.dds")) if entry.is_dir() else []
            if files:
                flags[entry.name] = files
    return dict(classes=classes, traits=traits, ethics=ethics, authorities=authorities, civics=civics,
                origins=origins, planets=planets, ships=ships, name_lists=name_lists, colors=colors,
                flags=flags, triggers=triggers, dlcs=dlcs)


def catalog(root: Path, dlcs, names):
    """The lists the editor shows, in the player's language."""
    raw = _raw(Path(root), frozenset(dlcs))

    def label(key, *alternatives):
        return next((names[k] for k in (key, *alternatives) if names.get(k)), key)

    def described(keys):
        return [dict(id=key, name=label(key), description=names.get(key + "_desc", "")) for key in keys]

    return dict(
        ethic_points=ETHIC_POINTS, civic_slots=CIVIC_SLOTS, authority_traits=AUTHORITY_TRAITS,
        species_classes=[dict(id=key, name=label(key, "SPEC_" + key), archetype=row["archetype"],
                              portraits=row["portraits"], trait_points=row["points"][0], max_traits=row["points"][1],
                              auto_trait=row["auto_trait"])
                         for key, row in raw["classes"].items()],
        traits=[dict(id=key, name=label(key), description=names.get(key + "_desc", ""), cost=row["cost"],
                     archetypes=row["archetypes"], classes=row["classes"], opposites=row["opposites"])
                for key, row in raw["traits"].items()],
        ethics=[dict(id=key, name=label(key), description=names.get(key + "_desc", ""), **row)
                for key, row in raw["ethics"].items()],
        authorities=described(raw["authorities"]), civics=described(raw["civics"]), origins=described(raw["origins"]),
        planets=[dict(id=key, name=label(key)) for key in raw["planets"]],
        ships=[dict(id=key, name=label(key, "graphical_culture_" + key)) for key in raw["ships"]],
        name_lists=[dict(id=key, name=label("name_list_" + key, key)) for key in raw["name_lists"]],
        colors=raw["colors"], flags=raw["flags"],
    )


# -- one design as fields ------------------------------------------------------

def _spans(script, start=1, end=None):
    return list(_fields(script, start, len(script) - 1 if end is None else end))


def _text(script, field, a, b, names):
    """A name the player can read and retype: literal text, or the game's own translation."""
    value = script[a:b]
    if not value.startswith("{"):
        value = value.strip('"')
        return names.get(value, value)
    name = saved_object_name("name=" + value)
    return (name_projection(name, names, "")["name"] or name.get("key") or "") if name else ""


def _scalar(script, a, b):
    return script[a:b].strip('"')


def _ruler_name(value, names):
    if not value.startswith("{"):
        value = value.strip('"')
        return names.get(value, value)
    inner = re.search(r"full_names\s*=\s*(\{.*\})\s*\}\s*$", value, re.S)
    name = saved_object_name("name=" + (inner[1] if inner else value))
    return (name_projection(name, names, "")["name"] or name.get("key") or "") if name else ""


def read_design(script, names):
    """The editable fields of one design block '{ ... }'."""
    design = dict(ethics=[], civics=[], species=dict(traits=[]), ruler={}, flag={}, planet={})
    for key, a, b in _spans(script):
        if key in ("name", "adjective", "ship_prefix"):
            design[key] = _text(script, key, a, b, names)
        elif key in ("planet_name", "system_name"):
            design["planet"]["name" if key == "planet_name" else "system"] = _text(script, key, a, b, names)
        elif key in ("authority", "origin", "graphical_culture", "city_graphical_culture", "is_nomadic"):
            design[key] = _scalar(script, a, b)
        elif key == "planet_class":
            design["planet"]["class"] = _scalar(script, a, b)
        elif key == "ethic":
            design["ethics"].append(_scalar(script, a, b))
        elif key == "civics":
            design["civics"] = re.findall(r'"?([\w.]+)"?', script[a + 1:b - 1])
        elif key == "species" and script[a] == "{":
            for inner, c, d in _spans(script, a + 1, b - 1):
                if inner == "trait":
                    design["species"]["traits"].append(_scalar(script, c, d))
                elif inner in ("class", "portrait", "name_list", "gender"):
                    design["species"][inner] = _scalar(script, c, d)
                else:
                    short = next((k for k, v in SPECIES_NAMES.items() if inner in (k, v)), None)
                    if short:
                        design["species"][short] = _text(script, inner, c, d, names)
        elif key == "ruler" and script[a] == "{":
            for inner, c, d in _spans(script, a + 1, b - 1):
                if inner == "gender":
                    design["ruler"]["gender"] = _scalar(script, c, d)
                elif inner == "name":
                    design["ruler"]["name"] = _ruler_name(script[c:d], names)
        elif key == "empire_flag" and script[a] == "{":
            flag = parse(script[a + 1:b - 1])
            for part in ("icon", "background"):
                rows = _get(flag, part, [])
                design["flag"][part] = dict(category=_get(rows, "category", ""), file=_get(rows, "file", ""))
            design["flag"]["colors"] = _bare(_get(flag, "colors", []))
    return design


def _quote(text):
    text = str(text).strip()
    if not text or len(text) > 80 or any(c in text for c in '"\\{}\r\n\t') or not text.isprintable():
        raise ValueError("Names are 1 to 80 characters without quotes, braces or backslashes")
    return '"' + text + '"'


def _identifier(value, allowed=None):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w. -]{1,96}", value)
            or (allowed is not None and value not in allowed)):
        raise ValueError(f"Unknown option {value!r}")
    return value


def write_design(script, wanted, names, raw=None):
    """Apply the fields that differ from the template; leave every other byte alone."""
    current = read_design(script, names)
    edits = []  # (start, end, replacement)
    top = _spans(script)

    def spans(key, source=top):
        return [(a, b) for name, a, b in source if name == key]

    def put(key, text, source=top, close=None, indent="\n\t"):
        found = spans(key, source)
        if found:
            edits.append((*found[0], text))
        else:
            at = (len(script) - 1) if close is None else close
            edits.append((at, at, f"{indent}{key}={text}\n" + ("" if close is None else "\t")))

    def group(key, values, source, close, indent):
        """Replace a run of repeated 'key="value"' entries with the wanted list."""
        found = spans(key, source)
        for a, b in found:
            edits.append((script.rfind(key, 0, a), b, ""))
        at = script.rfind(key, 0, found[0][0]) if found else close
        edits.append((at, at, indent.join(f'{key}="{v}"' for v in values) + ("" if found else indent)))

    def known(kind):
        return None if raw is None else raw[kind]

    for field in ("name", "adjective", "ship_prefix"):
        if field in wanted and wanted[field] != current.get(field):
            put(field, "{ key=" + _quote(wanted[field]) + " }")
    for field, kind in (("authority", "authorities"), ("origin", "origins"),
                        ("graphical_culture", "ships"), ("city_graphical_culture", None)):
        if field in wanted and wanted[field] != current.get(field):
            put(field, '"' + _identifier(wanted[field], known(kind) if kind else None) + '"')
    planet = wanted.get("planet") or {}
    for field, key in (("name", "planet_name"), ("system", "system_name")):
        if field in planet and planet[field] != current["planet"].get(field):
            put(key, "{ key=" + _quote(planet[field]) + " }")
    if "class" in planet and planet["class"] != current["planet"].get("class"):
        put("planet_class", '"' + _identifier(planet["class"]) + '"')
    if "ethics" in wanted and list(wanted["ethics"]) != current["ethics"]:
        group("ethic", [_identifier(e, known("ethics")) for e in wanted["ethics"]], top, len(script) - 1, "\n\t")
    if "civics" in wanted and list(wanted["civics"]) != current["civics"]:
        put("civics", "{ " + " ".join(f'"{_identifier(c, known("civics"))}"' for c in wanted["civics"]) + " }")
    species = wanted.get("species") or {}
    block = spans("species")
    if species and block and script[block[0][0]] == "{":
        a, b = block[0]
        inner = _spans(script, a + 1, b - 1)
        mine = current["species"]
        for field in ("class", "portrait", "name_list"):
            if field in species and species[field] != mine.get(field):
                put(field, '"' + _identifier(species[field]) + '"', inner, b - 1, "\n\t\t")
        for field, key in SPECIES_NAMES.items():
            if field in species and species[field] != mine.get(field):
                existing = field if spans(field, inner) and not spans(key, inner) else key
                put(existing, "{ key=" + _quote(species[field]) + " }", inner, b - 1, "\n\t\t")
        if "traits" in species and list(species["traits"]) != mine["traits"]:
            group("trait", [_identifier(t) for t in species["traits"]], inner, b - 1, "\n\t\t")
    ruler = wanted.get("ruler") or {}
    block = spans("ruler")
    if ruler and block and script[block[0][0]] == "{":
        a, b = block[0]
        inner = _spans(script, a + 1, b - 1)
        if "name" in ruler and ruler["name"] != current["ruler"].get("name"):
            put("name", "{ full_names={ key=" + _quote(ruler["name"]) + " } }", inner, b - 1, "\n\t\t")
        if "gender" in ruler and ruler["gender"] != current["ruler"].get("gender"):
            put("gender", _identifier(ruler["gender"], {"male", "female", "indeterminable", "not_set"}),
                inner, b - 1, "\n\t\t")
    flag = wanted.get("flag")
    if flag and flag != current["flag"]:
        parts = []
        for part in ("icon", "background"):
            row = flag.get(part) or current["flag"].get(part) or {}
            parts.append(f'{part}={{ category="{_identifier(row.get("category", ""))}" '
                         f'file="{_identifier(row.get("file", ""))}" }}')
        colors = [_identifier(c) for c in (flag.get("colors") or current["flag"].get("colors") or [])]
        put("empire_flag", "{ " + " ".join(parts) + " colors={ " + " ".join(f'"{c}"' for c in colors) + " } }")
    if any(wanted.get(f) is not None and wanted[f] != current.get(f) for f in ("authority", "civics", "ethics")):
        # The game derives the government form from these; a stale one would contradict them.
        for a, b in spans("government"):
            edits.append((script.rfind("government", 0, a), b, ""))
    result = script
    for a, b, text in sorted(edits, key=lambda e: (e[0], e[1]), reverse=True):
        result = result[:a] + text + result[b:]
    return result


def without_fields(script, names):
    for key, a, b in reversed(_spans(script)):
        if key in names:
            script = script[:script.rfind(key, 0, a)] + script[b:]
    return script


def check(root, dlcs, design, baseline=None):
    """What the game's own rules say about a draft: problems, and options that cannot be picked.

    Whatever the design it was copied from already had is accepted as the game
    wrote it; some prescripted empires carry choices no player can pick.
    """
    raw = _raw(Path(root), frozenset(dlcs))
    baseline = baseline or {}
    kept = baseline.get("species") or {}
    species = design.get("species") or {}
    kind = raw["classes"].get(species.get("class"))
    context = dict(dlcs=raw["dlcs"], authority={design.get("authority")}, ethics=set(design.get("ethics") or ()),
                   civics=set(design.get("civics") or ()), origin={design.get("origin")},
                   species_class={species.get("class")}, species_archetype={kind["archetype"]} if kind else set(),
                   country_type={"default"}, is_nomadic=design.get("is_nomadic", "no"))
    triggers = raw["triggers"]

    def fails(rows, part, without=None):
        scoped = context if without is None else {**context, "civics": context["civics"] - {without}}
        return holds(_get(rows, part, []), scoped, triggers) is False

    # The game hides an option whose "potential" fails and greys out one whose "possible" fails.
    hidden = {kind_: [k for k, rows in raw[kind_].items() if fails(rows, "potential", k)]
              for kind_ in ("authorities", "civics", "origins")}
    blocked = dict(
        authorities=[k for k, rows in raw["authorities"].items() if k in hidden["authorities"] or fails(rows, "possible")],
        civics=[k for k, rows in raw["civics"].items() if k in hidden["civics"] or fails(rows, "possible", k)],
        origins=[k for k, rows in raw["origins"].items() if k in hidden["origins"] or fails(rows, "possible")],
        species_classes=[k for k, row in raw["classes"].items()
                         if holds(row["possible"], context, triggers) is False],
        traits=[k for k, row in raw["traits"].items()
                if kind and (kind["archetype"] not in row["archetypes"]
                             or (row["classes"] and species.get("class") not in row["classes"]))],
    )
    problems = []
    ethics = [raw["ethics"].get(e) for e in design.get("ethics") or ()]
    spent = sum(e["cost"] for e in ethics if e)
    same_ethics = sorted(design.get("ethics") or ()) == sorted(baseline.get("ethics") or ()) and baseline.get("ethics")
    if not same_ethics and (None in ethics or spent != ETHIC_POINTS):
        problems.append(dict(field="ethics", code="ethic_points", spent=spent, total=ETHIC_POINTS))
    categories = [e["category"] for e in ethics if e]
    if not same_ethics and len(categories) != len(set(categories)):
        problems.append(dict(field="ethics", code="ethic_conflict"))

    def refused(kind_, value, field=None):
        if value == baseline.get(field or kind_) or value in (baseline.get(field or kind_) or ()):
            return False
        return value not in raw[kind_] or value in blocked[kind_]

    if refused("authorities", design.get("authority"), "authority"):
        problems.append(dict(field="authority", code="not_allowed"))
    civics = list(design.get("civics") or ())
    slots = {CIVIC_SLOTS, len(baseline.get("civics") or ()) or CIVIC_SLOTS}
    if len(civics) not in slots or len(set(civics)) != len(civics):
        problems.append(dict(field="civics", code="civic_count", total=max(slots)))
    for civic in civics:
        if refused("civics", civic):
            problems.append(dict(field="civics", code="not_allowed", id=civic))
    if refused("origins", design.get("origin"), "origin"):
        problems.append(dict(field="origin", code="not_allowed"))
    points = dict(spent=0, total=0, picked=0, max=0)
    same_class = species.get("class") and species.get("class") == kept.get("class")
    if not kind or (species.get("class") in blocked["species_classes"] and not same_class):
        if not same_class:
            problems.append(dict(field="species", code="not_allowed"))
    else:
        if species.get("portrait") not in kind["portraits"] and species.get("portrait") != kept.get("portrait"):
            problems.append(dict(field="portrait", code="not_allowed"))
        chosen = list(species.get("traits") or ())
        picked = [raw["traits"][t] for t in chosen if t in raw["traits"]]
        before = [raw["traits"][t] for t in kept.get("traits") or () if t in raw["traits"]] if same_class else []
        points = dict(spent=sum(t["cost"] for t in picked),
                      total=max(kind["points"][0], sum(t["cost"] for t in before)),
                      picked=sum(1 for t in picked if t["cost"]),
                      max=max(kind["points"][1], sum(1 for t in before if t["cost"])))
        if points["spent"] > points["total"]:
            problems.append(dict(field="traits", code="trait_points", **points))
        if points["picked"] > points["max"]:
            problems.append(dict(field="traits", code="trait_count", **points))
        for trait in chosen:
            if trait in (kept.get("traits") or ()) and same_class:
                continue
            if trait in blocked["traits"] or trait not in raw["traits"]:
                problems.append(dict(field="traits", code="not_allowed", id=trait))
            elif trait in raw["traits"] and set(raw["traits"][trait]["opposites"]) & set(chosen):
                problems.append(dict(field="traits", code="trait_conflict", id=trait))
    for field, value in (("name", design.get("name")), ("species_name", species.get("name")),
                         ("planet_name", (design.get("planet") or {}).get("name"))):
        if not str(value or "").strip():
            problems.append(dict(field=field, code="required"))
    return dict(problems=problems, blocked=blocked, hidden=hidden, trait_points=points,
                ethic_points=dict(spent=spent, total=ETHIC_POINTS))
