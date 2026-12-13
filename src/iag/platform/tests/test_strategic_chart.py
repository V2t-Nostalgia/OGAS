from iag.platform.strategic_chart import charted_geometry
from iag.stellaris.state.state_index import WorldStateIndex


SAVE = """
country={
  0=
  {
    terra_incognita={ systems={ 0 1 } }
    visited_objects={ 0 }
  }
  1=
  {
    terra_incognita={ systems={ 2 3 } }
  }
}
galactic_object={
  0=
  {
    coordinate={ x=0 y=0 }
    hyperlane={ { to=1 } }
  }
  1=
  {
    coordinate={ x=5 y=10 }
    hyperlane={ { to=0 } { to=2 } }
  }
  2=
  {
    coordinate={ x=20 y=5 }
    hyperlane={ { to=1 } { to=3 } }
  }
  3=
  {
    coordinate={ x=25 y=10 }
    hyperlane={ { to=2 } }
  }
  4=
  {
    coordinate={ x=999 y=999 }
    name={ key=HIDDEN_OBJECT }
  }
}
"""


def test_chart_follows_the_viewpoint_and_omits_the_other_view_and_unrevealed_system():
    index = WorldStateIndex(SAVE)
    liberal = charted_geometry(index, 0, [], [])
    isolationist = charted_geometry(index, 1, [], [])
    assert [point["id"] for point in liberal["systems"]] == [0, 1]
    assert [point["id"] for point in isolationist["systems"]] == [2, 3]
    assert liberal["hyperlanes"] == [[0, 1]]
    assert isolationist["hyperlanes"] == [[2, 3]]
    changed = SAVE.replace("x=999", "x=-999").replace("HIDDEN_OBJECT", "HiddenRename").replace(
        "x=25 y=10", "x=80 y=80")
    modified = WorldStateIndex(changed)
    assert charted_geometry(modified, 0, [], []) == liberal
    assert charted_geometry(modified, 1, [], []) != isolationist


def test_chart_only_system_has_geometry_and_no_hidden_political_or_military_detail():
    index = WorldStateIndex(SAVE.replace("x=5 y=10 }", "x=5 y=10 } name={ key=SECRET } starbases={ 777 } colonies={ 999 }"))
    observed = [{"id": 0, "name": "Home", "x": 0, "y": 0}]
    result = charted_geometry(index, 0, observed, [])
    assert result["systems"] == [*observed, {"id": 1, "x": 5.0, "y": 10.0, "charted_only": True}]


def test_only_a_visited_chart_system_gets_a_game_name():
    text = SAVE.replace("x=0 y=0 }", 'x=0 y=0 }\n    name={key="Observed"}').replace(
        "x=5 y=10 }", 'x=5 y=10 }\n    name={key="Not visited"}')
    geometry = charted_geometry(WorldStateIndex(text), 0, [], [], display_name=lambda tree: tree["key"])
    assert geometry["systems"][0]["name"] == "Observed"
    assert "name" not in geometry["systems"][1]
