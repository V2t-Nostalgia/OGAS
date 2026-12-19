"""Forms of the single OGAS release version (``iag.__version__``, PEP 440)."""
from __future__ import annotations

import re

from iag import __version__

_PEP440 = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
_LABELS = {"a": "alpha", "b": "beta", "rc": "rc"}


def semver(version: str = __version__) -> str:
    """``0.6.0a2`` -> ``0.6.0-alpha.2``: the npm / installer / mod-descriptor form."""
    hotfix = re.fullmatch(r"(\d+\.\d+\.\d+)\.(\d+)", version)
    if hotfix and int(hotfix[2]) == 0:
        return hotfix[1]
    if hotfix:
        return f"{hotfix[1]}+hotfix.{hotfix[2]}"
    match = _PEP440.fullmatch(version)
    if match is None:
        raise ValueError(f"Unsupported OGAS release version: {version!r}")
    major, minor, patch, label, number = match.groups()
    core = f"{major}.{minor}.{patch}"
    return f"{core}-{_LABELS[label]}.{number}" if label else core
