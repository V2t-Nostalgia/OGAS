"""One release version: iag.__version__; every other form is derived or locked to it."""
import json
import re
from pathlib import Path

import pytest

import iag
from iag.platform.bridge import PLATFORM_VERSION
from iag.version import semver

ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize("pep440, npm", [("0.6.0a2", "0.6.0-alpha.2"), ("0.6.0b1", "0.6.0-beta.1"),
                                         ("1.0.0rc3", "1.0.0-rc.3"), ("0.6.0", "0.6.0"),
                                         ("0.6.0.01", "0.6.0+hotfix.01"), ("0.6.1.00", "0.6.1")])
def test_npm_form_of_the_release_version(pep440, npm):
    assert semver(pep440) == npm


@pytest.mark.parametrize("bad", ["0.6", "0.6.0-alpha.2", "0.6.0.dev1", "v0.6.0"])
def test_unsupported_versions_are_refused(bad):
    with pytest.raises(ValueError):
        semver(bad)


def test_every_shipped_version_follows_iag_version():
    import ogas_galaxy_meeting

    assert PLATFORM_VERSION == iag.__version__
    assert ogas_galaxy_meeting.__version__ == iag.__version__
    desktop = json.loads((ROOT / "apps/desktop/package.json").read_text(encoding="utf-8"))
    assert desktop["version"] == semver()
    for project, attr in (("pyproject.toml", "iag.__version__"),
                          ("modules/galaxy_meeting/pyproject.toml", "ogas_galaxy_meeting.__version__")):
        text = (ROOT / project).read_text(encoding="utf-8")
        assert 'dynamic = ["version"]' in text and f'version = {{attr = "{attr}"}}' in text, project
        assert not re.search(r'(?m)^version = "', text), project
