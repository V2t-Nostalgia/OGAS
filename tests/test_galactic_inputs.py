"""T-197.1 S-3 银河市场离线输入层测试。

覆盖：extract_inputs 的实测产出/能量/战争/击沉提取、缺失与真 0 的区分、
归属变更的显式身份映射、生产 provenance；valuation 的产出挂钩定价、战争与
击沉因子、缺失输入不可估值；rule_orders 的 claim/玩家/开关排除与小额提案；
disclose 的可见集合、年度 sector 区间带与 90 天延迟（无未来泄露）。

夹具字段名全部取自真实 4.6.0 存档（S-2 证据 dip01/dip05），无游戏语义猜测。
最后一个测试用一份真实 S-2 存档做抽取冒烟与回归核对。
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from iag.finance.galactic_inputs import (
    DISCLOSURE_DELAY_DAYS,
    disclose,
    extract_inputs,
    rule_orders,
    valuation,
)

TMP_BASE = Path(__file__).resolve().parent / ".tmp" / "galactic_inputs"

GAMESTATE = """\
date="2200.02.01"
name="test campaign"
player=
{

    {
        name="Tester"
        country=0
    }
}
galaxy=
{
    name="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    ironman=no
}
country=
{
    0=
    {
        type=default
        modules=
        {
            standard_economy_module=
            {
                resources=
                {
                    energy=286.73508
                    minerals=217.39796
                }
            }
            standard_diplomacy_module=
            {
            }
        }
    }
    7=
    {
        type=default
        modules=
        {
            standard_economy_module=
            {
                resources=
                {
                    energy=42
                }
            }
        }
    }
    9=
    {
        type=primitive
    }
}
planets=
{
    planet=
    {
        3=
        {
            colony=536870912
            owner=0
            planet_class=pc_continental
        }
        4=
        {
            colony=536870913
            owner=0
            planet_class=pc_arid
        }
        5=
        {
            colony=536870914
            owner=7
            planet_class=pc_tropical
        }
    }
}
colony=
{
    536870912=
    {
        produces=
        {
            energy=52.5
            minerals=23.4
            alloys=7.1
        }
        upkeep=
        {
            energy=26
        }
        profits=
        {
            energy=26.5
            minerals=-10
            alloys=7.1
        }
    }
    536870913=
    {
        produces=
        {
            energy=0
            minerals=10
            alloys=0
        }
        upkeep=
        {
            energy=0
        }
        profits=
        {
            energy=0
            minerals=10
            alloys=0
        }
    }
    536870914=
    {
        produces=
        {
            energy=80
            minerals=10
            alloys=3
        }
        upkeep=
        {
            energy=5
        }
        profits=
        {
            energy=75
            minerals=4
            alloys=3
        }
    }
}
war=
{
    0=
    {
        start_date="2200.01.01"
        attackers=
        {
            {
                country=0
                call_type=primary
            }
        }
        defenders=
        {
            {
                country=7
                call_type=primary
            }
        }
    }
}
dead_ship=
{
    991=
    {
        owner=7
    }
    992=
    {
        owner=7
    }
}
"""

GAMESTATE_MOVED = GAMESTATE.replace("owner=7", "owner=0")
GAMESTATE_NO_LEDGER = GAMESTATE.replace(
    """dead_ship=
{
    991=
    {
        owner=7
    }
    992=
    {
        owner=7
    }
}
""",
    "",
)
GAMESTATE_NO_PRODUCES = GAMESTATE.replace(
    """        produces=
        {
            energy=52.5
            minerals=23.4
            alloys=7.1
        }
""",
    "",
    1,
)


def write_save(tmp: Path, text: str, name: str = "fixture.sav") -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    path = tmp / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("gamestate", text)
    return path


def country_of(inputs: dict, country_id: int) -> dict:
    for country in inputs["countries"]:
        if country["country"] == country_id:
            return country
    raise AssertionError(f"country {country_id} missing")


class ExtractInputsTests(unittest.TestCase):
    def setUp(self) -> None:
        TMP_BASE.mkdir(parents=True, exist_ok=True)
        self.tmp = TMP_BASE / self._testMethodName
        self.tmp.mkdir(parents=True, exist_ok=True)

    def test_extracts_countries_energy_colonies_and_wars(self) -> None:
        path = write_save(self.tmp, GAMESTATE)
        inputs = extract_inputs(path)
        json.dumps(inputs)  # must be JSON-serializable

        self.assertEqual(inputs["campaign"], "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        self.assertEqual(inputs["date"], "2200.02.01")
        self.assertEqual(
            inputs["source_save_sha256"], hashlib.sha256(path.read_bytes()).hexdigest()
        )
        self.assertEqual(
            [entry["country"] for entry in inputs["countries"]], [0, 7, 9]
        )

        c0 = country_of(inputs, 0)
        self.assertEqual(c0["type"], "default")
        self.assertTrue(c0["player"])
        self.assertEqual(c0["energy"], "286.73508")
        self.assertEqual(
            [colony["colony"] for colony in c0["colonies"]],
            [536870912, 536870913],
        )
        self.assertEqual(c0["production"]["energy"], "52.5")  # 52.5 + 0
        self.assertEqual(c0["production"]["minerals"], "33.4")
        self.assertEqual(c0["production"]["alloys"], "7.1")
        self.assertEqual(c0["war_ids"], [0])
        self.assertEqual(c0["destroyed_ships"], [])  # ledger present, no own losses
        self.assertEqual(c0["missing_reasons"], [])
        self.assertEqual(
            sorted(c0["production_sources"]), ["alloys", "energy", "minerals"]
        )
        sha_entry = c0["provenance"]["colony_raw_sha256"]["536870912"]
        self.assertEqual(len(sha_entry), 64)

        c7 = country_of(inputs, 7)
        self.assertFalse(c7["player"])
        self.assertEqual(c7["energy"], "42")
        self.assertEqual(c7["war_ids"], [0])
        self.assertEqual(c7["destroyed_ships"], [991, 992])
        self.assertEqual(c7["production"]["energy"], "80")

        c9 = country_of(inputs, 9)
        self.assertEqual(c9["type"], "primitive")
        self.assertIsNone(c9["energy"])
        self.assertIn("energy_stock_absent", c9["missing_reasons"])
        self.assertIn("no_owned_colonies", c9["missing_reasons"])
        self.assertIsNone(c9["production"]["energy"])
        self.assertEqual(c9["war_ids"], [])

    def test_missing_vs_zero_and_unknown_ledger(self) -> None:
        path = write_save(self.tmp, GAMESTATE_NO_PRODUCES)
        inputs = extract_inputs(path)
        c0 = country_of(inputs, 0)
        # Colony 536870913 still reports produces: minerals stays real "10",
        # while energy=0 there is a real zero -- but colony 536870912 no longer
        # reports produces at all, so the aggregates become missing (None).
        self.assertEqual(c0["colonies"][1]["produces"]["energy"], "0")
        self.assertIsNone(c0["production"]["energy"])
        self.assertIsNone(c0["production"]["minerals"])
        self.assertIsNone(c0["production"]["alloys"])
        self.assertIn("produces_absent", c0["missing_reasons"])
        self.assertIsNone(c0["colonies"][0]["produces"])

        no_ledger = extract_inputs(
            write_save(self.tmp, GAMESTATE_NO_LEDGER, "noledger.sav")
        )
        self.assertIsNone(country_of(no_ledger, 7)["destroyed_ships"])
        self.assertIn(
            "dead_ship_section_absent",
            country_of(no_ledger, 7)["missing_reasons"],
        )

    def test_ownership_change_maps_to_new_owner(self) -> None:
        before = extract_inputs(write_save(self.tmp, GAMESTATE, "before.sav"))
        after = extract_inputs(write_save(self.tmp, GAMESTATE_MOVED, "after.sav"))
        self.assertEqual(
            [colony["planet"] for colony in country_of(before, 7)["colonies"]], [5]
        )
        moved = country_of(after, 7)
        self.assertEqual(moved["colonies"], [])
        gained = country_of(after, 0)
        self.assertEqual(
            sorted(colony["planet"] for colony in gained["colonies"]), [3, 4, 5]
        )
        # Identity mapping: planet 5 -> colony 536870914 survives the move.
        moved_entry = [
            colony for colony in gained["colonies"] if colony["planet"] == 5
        ][0]
        self.assertEqual(moved_entry["colony"], 536870914)
        self.assertEqual(moved_entry["owner"], 0)
        self.assertEqual(gained["production"]["energy"], "132.5")


class ValuationTests(unittest.TestCase):
    def _country(self, **overrides) -> dict:
        base = {
            "country": 0,
            "production": {"energy": "52.5", "minerals": "33.4", "alloys": "7.1"},
            "profits": {"energy": "26.5", "minerals": "0", "alloys": "7.1"},
            "war_ids": [],
            "destroyed_ships": [],
            "battle_losses": 0,
            "provenance": {"country_path": "country/0"},
        }
        base.update(overrides)
        return base

    def test_deterministic_production_linked_prices(self) -> None:
        result = valuation(self._country())
        self.assertEqual(result["formula"]["version"], 2)
        prices = {entry["kind"]: entry["price"] for entry in result["securities"]}
        self.assertEqual(prices, {1: 102, 2: 83, 3: 57})
        for entry in result["securities"]:
            self.assertIsNone(entry["reason"])
        dividends = {entry["kind"]: entry["dividend"] for entry in result["securities"]}
        self.assertEqual(dividends, {1: 1, 2: 0, 3: 0})
        # Deterministic: same input, same output.
        self.assertEqual(result, valuation(self._country()))

    def test_war_discount_and_destroyed_ship_penalty(self) -> None:
        peaceful = valuation(self._country())
        at_war = valuation(self._country(war_ids=[0, 4]))
        price_peace = {
            entry["kind"]: entry["price"] for entry in peaceful["securities"]
        }[1]
        price_war = {
            entry["kind"]: entry["price"] for entry in at_war["securities"]
        }[1]
        # floor(102.5 * (1 - 0.30)) = 71
        self.assertEqual(price_war, 71)
        self.assertLess(price_war, price_peace)

        wrecked = valuation(self._country(battle_losses=2))
        price_wrecked = {
            entry["kind"]: entry["price"] for entry in wrecked["securities"]
        }[1]
        self.assertEqual(price_wrecked, price_peace - 10)

    def test_unknown_battle_loss_does_not_fabricate_penalty(self) -> None:
        unknown = valuation(self._country(battle_losses=None))
        entry = unknown["securities"][0]
        self.assertEqual(entry["reason"], "battle_loss_unknown")
        self.assertIsNone(entry["price"])

    def test_dead_ship_and_fleet_disappearance_are_not_battle_losses(self):
        baseline=valuation(self._country())
        changed=valuation(self._country(destroyed_ships=[991,992], fleets=[]))
        self.assertEqual(baseline,changed)

    def test_missing_profit_does_not_become_zero_dividend(self):
        result=valuation(self._country(profits={'energy':None,'minerals':'0','alloys':'7.1'}))
        self.assertIsNone(result['securities'][0]['dividend'])
        self.assertEqual(result['securities'][0]['reason'],'missing_profits')
        self.assertEqual(result['securities'][1]['dividend'],0)

    def test_missing_production_marks_security_unavailable(self) -> None:
        result = valuation(
            self._country(
                production={"energy": None, "minerals": "33.4", "alloys": "7.1"}
            )
        )
        energy = result["securities"][0]
        self.assertIsNone(energy["price"])
        self.assertIsNone(energy["dividend"])
        self.assertEqual(energy["reason"], "missing_production")
        self.assertEqual(result["securities"][1]["price"], 83)


class RuleOrdersTests(unittest.TestCase):
    VALUATIONS = [
        {"kind": 1, "price": 102},
        {"kind": 2, "price": 83},
        {"kind": 3, "price": 57},
    ]

    def test_prefers_known_positive_fixed_unit_dividend_to_cheapest_zero_yield(self):
        offers=[{'kind':1,'price':190,'dividend':2},{'kind':2,'price':50,'dividend':0}]
        order=rule_orders(self._country(),offers,{},set(),system_enabled=True)[0]
        self.assertEqual(order['kind'],1)
        self.assertEqual(order['quantity'],1)
        self.assertEqual(order['selection'],'positive_profit_unit_dividend')

    def test_missing_profit_signal_is_distinct_from_known_zero(self):
        offers=[{'kind':1,'price':10,'dividend':None},{'kind':2,'price':50,'dividend':0}]
        order=rule_orders(self._country(),offers,{},set(),system_enabled=True)[0]
        self.assertEqual(order['kind'],2)
        self.assertIsNone(offers[0]['dividend'])

    def _country(self, **overrides) -> dict:
        base = {
            "country": 7,
            "type": "default",
            "player": False,
            "energy": "500",
            "war_ids": [],
        }
        base.update(overrides)
        return base

    def test_exclusions(self) -> None:
        cases = [
            (self._country(), set(), False),
            (self._country(player=True), set(), True),
            (self._country(), {7}, True),
            (self._country(type="primitive"), set(), True),
        ]
        for country, claimed, enabled in cases:
            self.assertEqual(
                rule_orders(
                    country,
                    self.VALUATIONS,
                    {},
                    claimed,
                    system_enabled=enabled,
                ),
                [],
            )

    def test_peaceful_accumulate_buy(self) -> None:
        orders = rule_orders(
            self._country(), self.VALUATIONS, {}, set(), system_enabled=True
        )
        self.assertEqual(len(orders), 1)
        order = orders[0]
        self.assertEqual(order["side"], "buy")
        self.assertEqual(order["kind"], 3)  # cheapest quote
        self.assertEqual(order["quote"], 57)
        self.assertEqual(order["reason"], "accumulate_position")
        # budget = min(500-100, 250) = 250 -> floor(250/57) = 4
        self.assertEqual(order["quantity"], 4)
        self.assertEqual(order["amount"], "228")

    def test_war_risk_reduction_sell(self) -> None:
        orders = rule_orders(
            self._country(war_ids=[0]),
            self.VALUATIONS,
            {1: 10, 2: 3},
            set(),
            system_enabled=True,
        )
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")
        self.assertEqual(orders[0]["kind"], 1)
        self.assertEqual(orders[0]["quantity"], 1)
        self.assertEqual(orders[0]["reason"], "war_risk_reduction")

    def test_war_halves_buy_budget_without_positions(self) -> None:
        peace = rule_orders(
            self._country(), self.VALUATIONS, {}, set(), system_enabled=True
        )[0]
        war = rule_orders(
            self._country(war_ids=[0]),
            self.VALUATIONS,
            {},
            set(),
            system_enabled=True,
        )[0]
        self.assertEqual(peace["quantity"], 4)
        # war budget = min(500-100, 250)/2 = 125 -> floor(125/57) = 2
        self.assertEqual(war["reason"], "accumulate_position")
        self.assertEqual(war["quantity"], 2)

    def test_low_cash_rebuilds_buffer_by_selling(self) -> None:
        orders = rule_orders(
            self._country(energy="50"),
            self.VALUATIONS,
            {1: 10, 3: 9},
            set(),
            system_enabled=True,
        )
        self.assertEqual(len(orders), 1)
        order = orders[0]
        self.assertEqual(order["side"], "sell")
        self.assertEqual(order["kind"], 1)  # most valuable held
        self.assertEqual(order["quantity"], 5)  # capped small trade
        self.assertEqual(order["reason"], "rebuild_cash_buffer")

    def test_missing_energy_or_prices_produce_no_orders(self) -> None:
        self.assertEqual(
            rule_orders(
                self._country(energy=None),
                self.VALUATIONS,
                {1: 5},
                set(),
                system_enabled=True,
            ),
            [],
        )
        no_quotes = [{"kind": 1, "price": None}]
        self.assertEqual(
            rule_orders(
                self._country(), no_quotes, {}, set(), system_enabled=True
            ),
            [],
        )


class DiscloseTests(unittest.TestCase):
    def _history(self) -> list[dict]:
        return [
            {
                "date": "2199.12.01",
                "securities": {
                    0: {"issuer":0,"price": 90, "volume": 3, "dividend": 1},
                    7: {"issuer":7,"price": 40, "volume": 8, "dividend": 0},
                    9: {"issuer":9,"price": 5, "volume": 1, "dividend": 0},
                },
                "fundamentals": {
                    0: {"energy": "10", "minerals": "20"},
                    7: {"energy": "20", "minerals": "30"},
                    8: {"energy": "30", "minerals": "10"},
                    9: {"energy": "99", "minerals": "99"},
                },
            },
            {
                "date": "2200.04.01",
                "securities": {
                    0: {"issuer":0,"price": 100, "volume": 5, "dividend": 1},
                    7: {"issuer":7,"price": 50, "volume": 9, "dividend": 0},
                    9: {"issuer":9,"price": 6, "volume": 2, "dividend": 0},
                },
                "fundamentals": {
                    0: {"energy": "77", "minerals": "20"},
                    7: {"energy": "88", "minerals": "30"},
                    8: {"energy": "66", "minerals": "10"},
                },
            },
        ]

    def test_visibility_and_delayed_fundamentals(self) -> None:
        view = disclose(
            self._history(), viewer_country=0, contacted={7, 8}, date="2200.05.01"
        )
        issuers = {entry["issuer"] for entry in view["securities"]}
        # 8 has no quote at all -> absent; 9 is not contacted -> hidden.
        self.assertEqual(issuers, {0, 7})
        self.assertEqual(
            {entry["issuer"]: entry["price"] for entry in view["securities"]},
            {0: 100, 7: 50},
        )

        bands = view["fundamentals"]
        self.assertEqual(len(bands), 1)
        self.assertEqual(bands[0]["year"], 2199)
        energy = bands[0]["sectors"]["energy"]["bands"]
        self.assertEqual(energy, {0: "low", 7: "mid"})
        # 2200 fundamentals (April 1 -> May 1 is only 30 days) stay hidden.
        self.assertNotIn(2200, [entry["year"] for entry in bands])

    def test_no_future_leakage(self) -> None:
        view = disclose(
            self._history(), viewer_country=0, contacted={7}, date="2199.11.01"
        )
        # Every record sits in the viewer's future: nothing may leak through.
        self.assertEqual(view["securities"], [])
        self.assertEqual(view["fundamentals"], [])

        # At 2200.01.01 the December record is public for prices but its
        # fundamentals are still inside the 90-day delay (30 < 90).
        recent = disclose(
            self._history(), viewer_country=0, contacted={7}, date="2200.01.01"
        )
        self.assertEqual(len(recent["securities"]), 2)
        self.assertEqual(recent["fundamentals"], [])

    def test_visible_index_preserves_distinct_securities_of_same_issuer(self):
        h=[{'date':'2200.01.01','securities':{1:{'issuer':7,'price':100},2:{'issuer':7,'price':200},3:{'issuer':9,'price':999}}}]
        view=disclose(h,0,{7},'2200.01.01')
        self.assertEqual(view['index'],'150')
        self.assertEqual(view['index_constituents'],[1,2])
        h[0]['securities'][2]['price']=None
        self.assertEqual(disclose(h,0,{7},'2200.01.01')['index'],'100')

    def test_delay_boundary(self) -> None:
        history = [
            {
                "date": "2200.01.01",
                "securities": {7:{"issuer":7,"price":None}},
                "fundamentals": {7: {"energy": "20"}},
            }
        ]
        just_short = disclose(history, 0, {7}, "2201.03.30")
        self.assertEqual(just_short["fundamentals"], [])
        reached = disclose(history, 0, {7}, "2201.04.01")  # 90 days after year close
        self.assertEqual(reached["fundamentals"][0]["year"], 2200)
        self.assertEqual(
            reached["fundamentals"][0]["sectors"]["energy"]["bands"], {7: "flat"}
        )
        self.assertEqual(DISCLOSURE_DELAY_DAYS, 90)

    def test_annual_snapshot_does_not_update_monthly(self):
        history=self._history()
        early=disclose(history,0,{7},"2200.10.01")
        late=disclose(history,0,{7},"2200.12.01")
        self.assertEqual(early['fundamentals'],late['fundamentals'])
        self.assertNotIn(2200,[r['year'] for r in late['fundamentals']])

    def test_unknown_issuer_value_absent_not_zero(self) -> None:
        history = [
            {
                "date": "2199.12.01",
                "securities": {7:{"issuer":7,"price":None},8:{"issuer":8,"price":None}},
                "fundamentals": {
                    7: {"energy": "20", "minerals": None},
                    8: {"energy": "30", "minerals": "10"},
                },
            }
        ]
        view = disclose(history, 0, {7, 8}, "2200.05.01")
        sectors = view["fundamentals"][0]["sectors"]
        self.assertEqual(sectors["minerals"]["bands"], {8: "flat"})
        self.assertEqual(sectors["minerals"]["issuers_reported"], 1)

    def test_contacted_nonissuer_has_no_financial_disclosure(self):
        view=disclose(self._history(),0,{7,8},'2200.05.01')
        self.assertEqual(view['visible_issuers'],[0,7])
        self.assertTrue(all(8 not in sector['bands'] for year in view['fundamentals'] for sector in year['sectors'].values()))


REAL_SAVE = (
    Path(__file__).resolve().parents[3]
    / "theaters"
    / "finance"
    / "S-2"
    / "evidence"
    / "desktop2"
    / "dip01"
    / "out"
    / "dip_before.sav"
)


class RealSaveSmokeTests(unittest.TestCase):
    """Inspection evidence on one real S-2 save (4.6.0 Corona Borealis)."""

    @unittest.skipUnless(REAL_SAVE.exists(), "S-2 evidence save not present")
    def test_real_save_extraction(self) -> None:
        inputs = extract_inputs(REAL_SAVE)
        json.dumps(inputs)
        self.assertEqual(inputs["campaign"], "559168ca-0d68-4abd-beda-4948a49ae4a6")
        self.assertEqual(inputs["date"], "2200.02.01")

        countries = {entry["country"]: entry for entry in inputs["countries"]}
        self.assertEqual(len(countries), 67)
        players = [cid for cid, entry in countries.items() if entry["player"]]
        self.assertEqual(players, [0])

        player = countries[0]
        self.assertEqual(player["type"], "default")
        self.assertEqual(player["energy"], "286.73508")
        self.assertEqual(len(player["colonies"]), 1)
        colony = player["colonies"][0]
        self.assertEqual(colony["planet"], 3)
        self.assertEqual(colony["colony"], 536870912)
        self.assertEqual(colony["produces"]["energy"], "52.64542")
        self.assertEqual(colony["profits"]["minerals"], "-12.60204")
        self.assertEqual(player["production"]["energy"], "52.64542")
        self.assertEqual(player["war_ids"], [])
        self.assertEqual(player["destroyed_ships"], [])

        # Non-default issuer present too (primitive country 31 with a colony).
        self.assertEqual(countries[31]["type"], "primitive")
        self.assertEqual(len(countries[31]["colonies"]), 1)

        # Valuation runs on the real extracted player country.
        result = valuation(player)
        energy = result["securities"][0]
        self.assertIsNone(energy["price"]) # Historical S-2 save has no combat monitor counter.
        self.assertEqual(energy["reason"], "battle_loss_unknown")


if __name__ == "__main__":
    unittest.main()
