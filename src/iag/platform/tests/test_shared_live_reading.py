"""Everyone reads one shared reading of the running game; only the tick and an explicit request take a new one."""
from types import SimpleNamespace

from iag.platform.observation import ObservationSource


def test_live_menu_and_colony_search_only_read_their_dependencies():
    from iag.platform.service import PlatformTools
    assert PlatformTools.domains("etc__inspect_diplomatic_menu", {}) == {"relations"}
    assert PlatformTools.domains("economy_governance__inspect_native_instances",
                                 {"action_type": "start_research"}) == {"research"}
    assert PlatformTools.domains("economy_governance__search_construction_candidates", {}) == {"economy"}
    assert PlatformTools.domains("observe_empire", {"domain": "military"}) == {"military"}


class Reader:
    def __init__(self):
        self.reads, self.day = [], 1

    def read_world(self, country_id=None, *, only=None):
        country = 0 if country_id is None else country_id
        self.reads.append(country if only is None else (country, *sorted(only)))
        projected = []
        return SimpleNamespace(
            country_id=country, game_date=f"2200.01.{self.day:02d}", willpower_recorded=False, projected=projected,
            fleet_profile=lambda owner: projected.append("fleets"), economy_state=lambda owner: projected.append("economy"))


def test_readers_share_one_reading_and_the_tick_or_an_explicit_request_renews_it(tmp_path):
    source, reader = ObservationSource(tmp_path), Reader()
    source.attach_live_reader(reader)

    first = source.renew_live()                       # the tick takes the player's reading, projections included
    assert reader.reads == [0] and first.projected == ["fleets", "economy"]
    assert source.live_world() is first and source.live_world(0) is first and reader.reads == [0]

    managed = source.live_world(14)                   # another empire's first reader takes its first reading
    assert reader.reads == [0, 14] and source.live_world(14) is managed
    assert source.snapshot is first and source.world(14) is managed   # the player's reading stays the player's

    reader.day = 2
    assert source.live_world(0) is first              # nobody but the tick moves the shared reading on
    renewed = source.renew_live()                     # the controller establishes the roster first
    assert reader.reads == [0, 14, 0, 14] and renewed.game_date == "2200.01.02"
    assert source.live_world(0) is renewed and source.snapshot is renewed and source.game_date == "2200.01.02"

    reader.day = 3
    fresh = source.refresh_live(0, only=frozenset({"military"}))   # a fleet query reads the fleets now
    assert reader.reads[-1] == (0, "military") and fresh.game_date == "2200.01.03"
    assert source.live_world(0) is fresh and source.world(0) is fresh

    source.detach_live_reader()
    assert source.refresh_live() is None


def test_each_empire_keeps_one_read_grant_however_often_the_readings_alternate():
    from iag.stellaris.execution.live_world_reader import LiveWorldReader
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient

    class Client(NativeRuntimeClient):
        def __init__(self):
            self.bound = []

        def session_identity(self, **_):
            return {"world_identity": 7, "world_generation": 1, "game_date": 10, "country_id": 0, "process_id": 5}

        def inspect_campaign_identity(self):
            return {"in_campaign": True, "game_started": True}

        def describe_recovered_commands(self, **_):
            return SimpleNamespace(process_id=5, instance_id=3, native_object_output_modes=("text",))

        def describe_tools(self):
            return SimpleNamespace(game_version="4.6.2")

        def bind_native_read(self, *, country_id, token, **_):
            self.bound.append((country_id, token))

    reader = LiveWorldReader(Client())
    tokens = [reader._ensure_catalog_and_grant(country)[3] for country in (0, 15, 0, 15, 0)]
    assert reader.client.bound == [(0, tokens[0]), (15, tokens[1])] and tokens[0] != tokens[1]
    assert tokens[2:] == [tokens[0], tokens[1], tokens[0]]
