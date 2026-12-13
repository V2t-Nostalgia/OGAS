"""Country type is a direct scalar even in a large, heavily nested record."""

import pytest

from iag.platform.observation import country_type


@pytest.mark.parametrize("extra", ["", '# type=default }\n', 'name="a\\"}type=default"\n'])
def test_large_country_skips_nested_types_and_quoted_braces(extra):
    children = 'history={ name="}{太阳" ship={ type=default } }\n' * 2000
    assert country_type(extra + children) is None
    assert country_type(extra + children + 'type="fallen_empire"') == "fallen_empire"
