"""Top-level country type shared by map visibility and diplomatic targeting."""
import functools
import re

from .planet_profiles import outer_blocks

COUNTRY_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*|[{}=]|[^\s{}=#"]+')


@functools.lru_cache(maxsize=128)
def country_type(block: str) -> str | None:
    """Read only the top-level country type, never a nested government/ship type."""
    # Preserve the token boundaries of every nested value. Comments have
    # their own quoting rules and are consumed by COUNTRY_TOKEN below.
    if "#" not in block and (children := outer_blocks(block)):
        parts = []
        start = 0
        for left, right in children.items():
            parts.append(block[start:left + 1])
            start = right
        block = "".join((*parts, block[start:]))
    depth = 0
    key = None
    expecting_value = False
    for match in COUNTRY_TOKEN.finditer(block):
        value = match.group()
        if value.startswith("#"):
            continue
        if value == "{":
            depth += 1
            key, expecting_value = None, False
        elif value == "}":
            depth -= 1
        elif depth == 0:
            if value == "=":
                expecting_value = True
            elif expecting_value:
                if key == "type":
                    return value.strip('"')
                key, expecting_value = None, False
            else:
                key = value
    return None
