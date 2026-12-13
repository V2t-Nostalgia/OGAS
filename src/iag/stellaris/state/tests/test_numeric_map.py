"""Save-table boundaries, including the large-table scanner."""

import pytest

from iag.stellaris.state.planet_profiles import outer_blocks, parse_numeric_map
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.mark.parametrize("copies", [1, 6000])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_table_preserves_nested_unicode_bodies_and_skips_wrappers(copies, newline):
    body = '\tname="太阳🌟"\n' + '\tchild={ value=7 }\n' * copies + '\t9=\n\t{\n\t}'
    section = (
        'wrapper=\n{\n55={ ignored=yes }\n}\n'
        '1=\n{\n' + body + '\n}\n'
        '2=\nnone\n3={ first={ id=2 } }\n4=\n{\n}\n5=\nnone'
    )
    assert parse_numeric_map(section.replace("\n", newline)) == {
        1: body, 2: None, 3: "first={ id=2 }", 4: "", 5: None,
    }


@pytest.mark.parametrize("name", ["{", "}" * 65536, 'escaped \\" {'], ids=["small", "large", "escaped"])
def test_quoted_brace_in_inline_row_does_not_consume_next_object(name):
    inline = f'name="{name}"'
    assert parse_numeric_map("1={ " + inline + " }\n2=\n{\nvalue=3\n}\n") == {1: inline, 2: "value=3"}


def test_unclosed_numeric_body_is_rejected():
    with pytest.raises(ValueError, match="Unclosed numeric entry: 7"):
        parse_numeric_map("7=\n{\n8={ nested=yes }\n")


def test_section_index_tracks_quoted_braces_across_chunks():
    body = 'nested={ name="' + '界' * (1024 * 1024) + '}{}}" }'
    text = 'first={' + body + '}\nsecond={ok}'
    assert len(outer_blocks(text)) == 2
    index = WorldStateIndex(text)
    assert index.section("first") == body
    assert index.section("second") == "ok"


def test_escaped_quotes_use_the_same_section_boundaries():
    body = ' name="escaped \\" }" ' + 'x' * 65536
    index = WorldStateIndex("first={" + body + "}\nsecond={ok}")
    assert index.section("first") == body
    assert index.section("second") == "ok"
