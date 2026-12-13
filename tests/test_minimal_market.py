"""T-179.2 金融 S-2 最小市场内核的离线测试。

覆盖：买卖/分红/月结四种操作正控、现金/持仓/treasury 现金准备金单位
（金额非份额）、上限负控、门与开关、bool 冒充 int、披露边界、Journal 的
幂等/单 pending/unknown/完整 after 差异 confirm/rewind 恢复语义。
"""

from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from iag.finance.minimal_market import (
    BUY,
    DIVIDEND,
    MONTH,
    RECEIVE_CASH_MAX,
    SELL,
    Checkpoint,
    Context,
    Journal,
    dividend_call,
    month_call,
    order_call,
    public_market,
    rule_order,
)

PRICES = {1: 10, 2: 20, 3: 40}
TMP_BASE = Path(__file__).resolve().parent / ".tmp"


def checkpoint(**overrides) -> Checkpoint:
    fields = {
        "campaign": "c1",
        "country": 1,
        "branch": 1,
        "sequence": 5,
        "quote_version": 7,
        "cash": Decimal("5000"),
        "positions": {1: 100, 2: 50},
        "prices": dict(PRICES),
        "treasury": 500,
        "system_enabled": True,
        "trading_enabled": True,
    }
    fields.update(overrides)
    return Checkpoint(**fields)


def context(**overrides) -> Context:
    fields = {"authorized": True, "campaign": "c1", "country": 1}
    fields.update(overrides)
    return Context(**fields)


def apply_call(before: Checkpoint, call: tuple) -> Checkpoint:
    """模拟执行：按九元组语义推进 checkpoint（仅供测试核对守恒）。

    treasury 为能量币现金：buy +amount / sell -amount / dividend -amount /
    month 不变；month 另有三价格各 +1、quote+1。
    """

    operation, _actor, _target, company, amount, quantity, _seq, _b, _q = call
    if operation == BUY:
        cash_delta, position_delta, treasury_delta = -amount, quantity, amount
        price_delta, quote_delta = 0, 0
    elif operation == SELL:
        cash_delta, position_delta, treasury_delta = amount, -quantity, -amount
        price_delta, quote_delta = 0, 0
    elif operation == DIVIDEND:
        cash_delta, position_delta, treasury_delta = amount, 0, -amount
        price_delta, quote_delta = 0, 0
    else:  # MONTH
        cash_delta, position_delta, treasury_delta = 0, 0, 0
        price_delta, quote_delta = 1, 1
    positions = dict(before.positions)
    if position_delta:
        positions[company] = positions.get(company, 0) + position_delta
    return Checkpoint(
        campaign=before.campaign,
        country=before.country,
        branch=before.branch,
        sequence=before.sequence + 1,
        quote_version=before.quote_version + quote_delta,
        cash=before.cash + cash_delta,
        positions=positions,
        prices={
            code: price + price_delta for code, price in before.prices.items()
        },
        treasury=before.treasury + treasury_delta,
        system_enabled=before.system_enabled,
        trading_enabled=before.trading_enabled,
    )


def reason(func, *args, **kwargs) -> str:
    try:
        func(*args, **kwargs)
    except ValueError as error:
        return str(error)
    raise AssertionError("expected ValueError")


class OrderPositive(unittest.TestCase):
    def test_buy_call_fields(self) -> None:
        cp = checkpoint()
        call = order_call(cp, context(), 1, "buy", 10, 10, 7)
        self.assertEqual(call, (BUY, 1, 1, 1, 100, 10, 6, 1, 7))

    def test_sell_call_fields(self) -> None:
        call = order_call(checkpoint(), context(), 2, "sell", 5, 20, 7)
        self.assertEqual(call, (SELL, 1, 1, 2, 100, 5, 6, 1, 7))

    def test_conservation_buy(self) -> None:
        cp = checkpoint()
        call = order_call(cp, context(), 1, "buy", 10, 10, 7)
        after = apply_call(cp, call)
        # treasury 是能量币现金：玩家 cash 与市场 treasury 合计守恒
        self.assertEqual(
            cp.cash + cp.treasury, after.cash + after.treasury
        )
        self.assertEqual(after.treasury, cp.treasury + 100)
        self.assertEqual(after.positions[1], 110)

    def test_conservation_sell(self) -> None:
        cp = checkpoint()
        call = order_call(cp, context(), 1, "sell", 10, 10, 7)
        after = apply_call(cp, call)
        self.assertEqual(after.cash, cp.cash + 100)
        self.assertEqual(after.positions[1], 90)
        self.assertEqual(after.treasury, 400)
        self.assertEqual(cp.cash + cp.treasury, after.cash + after.treasury)

    def test_rule_order_deterministic_and_buffered(self) -> None:
        cp = checkpoint(cash=Decimal("95"))
        first = rule_order(cp, controller="vanilla_ai", cash_buffer=50)
        self.assertEqual(first, rule_order(cp, controller="vanilla_ai", cash_buffer=50))
        self.assertEqual(first, (1, "buy", 4, 10, 7))  # (95-50)//10 = 4
        self.assertIsNone(rule_order(cp, controller="llm"))
        self.assertIsNone(
            rule_order(checkpoint(system_enabled=False), controller="vanilla_ai")
        )


class SettlementCalls(unittest.TestCase):
    """13 分红与 14 月结的提案构造（不走交易门，要求 system_enabled）。"""

    def test_dividend_call_fields(self) -> None:
        cp = checkpoint()
        call = dividend_call(cp, 2)
        # kind=company(兼股息率)、quantity=现有 50 股、amount=50*2
        self.assertEqual(call, (DIVIDEND, 1, 1, 2, 100, 50, 6, 1, 7))

    def test_dividend_call_validation(self) -> None:
        self.assertEqual(
            reason(dividend_call, checkpoint(), 9), "unknown_company"
        )
        self.assertEqual(
            reason(dividend_call, checkpoint(), True), "unknown_company"
        )
        self.assertEqual(
            reason(dividend_call, checkpoint(system_enabled=False), 1),
            "system_disabled",
        )
        # 持仓 0 → 没有可分红头寸
        self.assertEqual(
            reason(dividend_call, checkpoint(positions={1: 0}, treasury=0), 1),
            "no_position_for_dividend",
        )
        self.assertEqual(
            reason(
                dividend_call,
                # 300 > 200；cash 压低以免先触发余额上限
                checkpoint(positions={3: 100}, treasury=200, cash=Decimal("100")),
                3,
            ),
            "insufficient_treasury",
        )

    def test_month_call_fields(self) -> None:
        cp = checkpoint()
        call = month_call(cp)
        self.assertEqual(call, (MONTH, 1, 1, 0, 0, 0, 6, 1, 7))
        self.assertEqual(
            reason(month_call, checkpoint(system_enabled=False)),
            "system_disabled",
        )

    def test_dividend_and_month_semantics(self) -> None:
        cp = checkpoint()
        call = dividend_call(cp, 1)
        after = apply_call(cp, call)
        self.assertEqual(after.cash, cp.cash + 100)
        self.assertEqual(after.treasury, cp.treasury - 100)
        self.assertEqual(after.positions, cp.positions)
        self.assertEqual(after.prices, cp.prices)
        self.assertEqual(after.quote_version, cp.quote_version)
        call = month_call(after)
        end = apply_call(after, call)
        self.assertEqual(end.prices, {1: 11, 2: 21, 3: 41})
        self.assertEqual(end.quote_version, after.quote_version + 1)
        self.assertEqual(end.cash, after.cash)
        self.assertEqual(end.treasury, after.treasury)
        self.assertEqual(end.positions, after.positions)
        self.assertEqual(end.sequence, after.sequence + 1)


class OrderNegative(unittest.TestCase):
    def test_insufficient_cash(self) -> None:
        self.assertEqual(
            reason(
                order_call,
                checkpoint(cash=Decimal("50")),
                context(),
                1, "buy", 10, 10, 7,
            ),
            "insufficient_cash",
        )

    def test_insufficient_position(self) -> None:
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "sell", 101, 1, 7),
            "insufficient_position",
        )

    def test_position_limit(self) -> None:
        self.assertEqual(
            reason(
                order_call,
                checkpoint(positions={1: 1000}),
                context(),
                1, "buy", 1, 10, 7,
            ),
            "position_limit",
        )

    def test_insufficient_treasury(self) -> None:
        # treasury 是现金准备金：门在卖出方向，比较的是 amount 而非份额
        self.assertEqual(
            reason(
                order_call,
                checkpoint(treasury=99),
                context(),
                1, "sell", 10, 10, 7,  # 10*10=100 > 99
            ),
            "insufficient_treasury",
        )
        # 买入不受 treasury 份额量约束（treasury 是收款方）
        call = order_call(checkpoint(treasury=0), context(), 1, "buy", 10, 10, 7)
        self.assertEqual(call[0], BUY)

    def test_receive_limit(self) -> None:
        self.assertEqual(
            reason(
                order_call,
                checkpoint(positions={3: 1000}, treasury=20000),
                context(),
                3, "sell", 300, 1, 7,  # 40*300 = 12000 > RECEIVE_CASH_MAX
            ),
            "receive_limit",
        )
        self.assertLess(RECEIVE_CASH_MAX, 40 * 300)

    def test_amount_limit(self) -> None:
        self.assertEqual(
            reason(
                order_call,
                checkpoint(cash=Decimal("1e8")),
                context(),
                3, "buy", 3000, 40, 7,  # 40*3000 = 120000 > BUY_AMOUNT_MAX
            ),
            "amount_limit",
        )

    def test_limit_not_met(self) -> None:
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "buy", 1, 9, 7),
            "limit_not_met",
        )
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "sell", 1, 11, 7),
            "limit_not_met",
        )

    def test_stale_quote_and_bad_args(self) -> None:
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "buy", 1, 10, 6),
            "stale_quote",
        )
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 4, "buy", 1, 10, 7),
            "unknown_company",
        )
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "hold", 1, 10, 7),
            "unknown_side",
        )
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "buy", 0, 10, 7),
            "bad_quantity",
        )
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "buy", 10001, 10, 7),
            "bad_quantity",
        )
        self.assertEqual(
            reason(order_call, checkpoint(), context(), 1, "buy", 1, 0, 7),
            "bad_limit_price",
        )

    def test_bool_rejected(self) -> None:
        cp = checkpoint()
        ctx = context()
        self.assertEqual(
            reason(order_call, cp, ctx, True, "buy", 1, 10, 7), "unknown_company"
        )
        self.assertEqual(
            reason(order_call, cp, ctx, 1, "buy", True, 10, 7), "bad_quantity"
        )
        self.assertEqual(
            reason(order_call, cp, ctx, 1, "buy", 1, True, 7), "bad_limit_price"
        )
        self.assertEqual(
            reason(order_call, cp, ctx, 1, "buy", 1, 10, True), "stale_quote"
        )


class GatesAndCheckpoint(unittest.TestCase):
    def test_context_gates(self) -> None:
        cp = checkpoint()
        cases = {
            "unauthorized": context(authorized=False),
            "not_exact_build": context(exact_build=False),
            "multiplayer": context(multiplayer=True),
            "ironman": context(ironman=True),
            "campaign_mismatch": context(campaign="other"),
            "country_mismatch": context(country=2),
        }
        for expected, ctx in cases.items():
            self.assertEqual(
                reason(order_call, cp, ctx, 1, "buy", 1, 10, 7), expected, expected
            )

    def test_switches_independent_and_default_off(self) -> None:
        self.assertEqual(
            reason(
                order_call,
                checkpoint(system_enabled=True, trading_enabled=False),
                context(),
                1, "buy", 1, 10, 7,
            ),
            "trading_disabled",
        )
        self.assertEqual(
            reason(
                order_call,
                checkpoint(system_enabled=False, trading_enabled=True),
                context(),
                1, "buy", 1, 10, 7,
            ),
            "system_disabled",
        )
        self.assertEqual(
            reason(
                order_call,
                Checkpoint(
                    campaign="c1", country=1, branch=1, sequence=0,
                    quote_version=1, cash=Decimal(10),
                    positions={}, prices=dict(PRICES),
                ),
                context(),
                1, "buy", 1, 10, 1,
            ),
            "system_disabled",
        )

    def test_checkpoint_validation(self) -> None:
        self.assertEqual(
            reason(checkpoint, cash=100.0), "bad_cash"  # float 拒绝
        )
        self.assertEqual(reason(checkpoint, cash=True), "bad_cash")
        self.assertEqual(checkpoint(cash=10).cash, Decimal(10))  # int 原值转 Decimal
        self.assertEqual(reason(checkpoint, prices={1: 10, 2: 0, 3: 40}), "bad_prices")
        self.assertEqual(reason(checkpoint, prices={1: True, 2: 20, 3: 40}), "bad_prices")
        self.assertEqual(reason(checkpoint, positions={9: 1}), "bad_positions")
        self.assertEqual(reason(checkpoint, positions={1: True}), "bad_positions")
        self.assertEqual(reason(checkpoint, treasury=-1), "bad_treasury")
        self.assertEqual(reason(checkpoint, system_enabled=1), "bad_system_enabled")
        self.assertEqual(reason(context, authorized=1), "bad_authorized")

    def test_account_is_full_country_ref(self) -> None:
        """另一个国家（不假设只有玩家国有经济部）可用同样 API。"""
        cp2 = checkpoint(country=42)
        ctx2 = context(country=42)
        call = order_call(cp2, ctx2, 2, "buy", 2, 20, 7)
        self.assertEqual(call[1:3], (42, 42))


class PublicMarket(unittest.TestCase):
    def setUp(self) -> None:
        self.companies = [
            {"security": 1, "issuer": 1, "inventory": 999, "private": "x"},
            {"security": 2, "issuer": 2, "inventory": 888},
            {"security": 3, "issuer": 99, "inventory": 777},  # 隐藏发行人
        ]

    def test_visibility_and_fields(self) -> None:
        view = public_market(
            self.companies, PRICES, {1: 5, 2: 6, 3: 7}, {1: 1, 2: 2, 3: 3},
            viewer_country=1, communicated_countries={2},
        )
        self.assertEqual([row["security"] for row in view["securities"]], [1, 2])
        for row in view["securities"]:
            self.assertEqual(set(row), {"security", "issuer", "price", "volume", "dividend"})
        self.assertEqual(view["index"], Decimal(15))  # 可见集合均价，不含隐藏 3
        self.assertEqual(
            view["disclosure"],
            {"granularity": "annual_sector_range", "delay_days": 90},
        )

    def test_hidden_issuer_does_not_leak_into_index(self) -> None:
        view = public_market(
            self.companies, PRICES, {1:0}, {1:0},
            viewer_country=1, communicated_countries=set(),
        )
        self.assertEqual([row["security"] for row in view["securities"]], [1])
        self.assertEqual(view["index"], Decimal(10))  # 只按可见集合

    def test_missing_visible_quote_is_not_zero(self):
        with self.assertRaises(KeyError):
            public_market(self.companies, {}, {1:0}, {1:0},
                          viewer_country=1, communicated_countries=set())

    def test_empty_visible(self) -> None:
        view = public_market(
            [{"security": 1, "issuer": 9}], PRICES, {}, {},
            viewer_country=1, communicated_countries=set(),
        )
        self.assertEqual(view["securities"], [])
        self.assertEqual(view["index"], Decimal(0))


class JournalTests(unittest.TestCase):
    def setUp(self) -> None:
        TMP_BASE.mkdir(exist_ok=True)
        self.path = TMP_BASE / f"journal_{id(self)}.json"
        self.addCleanup(lambda: self.path.unlink(missing_ok=True))

    def buy_call(self, cp: Checkpoint) -> tuple:
        return order_call(cp, context(campaign=cp.campaign, country=cp.country),
                          1, "buy", 10, 10, cp.quote_version)

    def test_first_buy_confirms_with_amount_treasury(self) -> None:
        """阻断项回归：买 2 份 20 币，treasury += amount（非 -=quantity）。"""
        journal = Journal(self.path)
        cp = checkpoint()
        call = order_call(cp, context(), 1, "buy", 2, 10, 7)
        journal.prepare("k1", cp, call)
        after = apply_call(cp, call)
        self.assertEqual(after.cash, Decimal("4980"))
        self.assertEqual(after.treasury, 520)
        self.assertEqual(after.positions[1], 102)
        record = journal.confirm("k1", after, "a" * 64)
        self.assertEqual(record["status"], "confirmed_by_save")

    def test_prepare_persist_and_reload(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        record = journal.prepare("k1", cp, call)
        self.assertEqual(record["status"], "prepared")
        reloaded = Journal(self.path)
        self.assertEqual(reloaded.get("k1"), record)
        self.assertEqual(reloaded.active(), cp)  # 首次 prepare 的 before 是锚点

    def test_prepare_idempotent_and_conflict(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        first = journal.prepare("k1", cp, call)
        self.assertEqual(journal.prepare("k1", cp, call), first)  # 同 key+payload 幂等
        other = order_call(cp, context(), 1, "buy", 1, 10, 7)
        self.assertEqual(reason(journal.prepare, "k1", cp, other), "key_conflict")

    def test_prepare_rejects_bad_args(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        self.assertEqual(reason(journal.prepare, "", cp, call), "bad_key")
        self.assertEqual(reason(journal.prepare, "k", cp, call[:8]), "bad_call")
        bad = list(call)
        bad[5] = True
        self.assertEqual(reason(journal.prepare, "k", cp, tuple(bad)), "bad_call")

    def test_prepare_validates_call_against_before(self) -> None:
        """before/call 的身份、序号、报价、kind/amount/quantity 必须匹配。"""
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)  # (11,1,1,1,100,10,6,0,7)

        def forged(*pairs) -> tuple:
            parts = list(call)
            for index, value in pairs:
                parts[index] = value
            return tuple(parts)

        cases = {
            "actor_mismatch": forged((1, 2)),
            "seq_mismatch": forged((6, 7)),
            "branch_mismatch": forged((7, 9)),
            "quote_mismatch": forged((8, 6)),
            "kind_mismatch": forged((3, 4)),
            "bad_call": forged((0, 99)),
        }
        for expected, bad_call in cases.items():
            self.assertEqual(
                reason(journal.prepare, "k1", cp, bad_call), expected, expected
            )
        # 负的 amount/quantity 与 amount != price*quantity 同样拒绝
        self.assertEqual(
            reason(journal.prepare, "k1", cp, forged((4, -1))), "bad_call"
        )
        self.assertEqual(
            reason(journal.prepare, "k1", cp, forged((5, -1))), "bad_call"
        )
        self.assertEqual(
            reason(journal.prepare, "k1", cp, forged((4, 99))), "bad_call"
        )
        # month 的 kind/amount/quantity 必须全 0
        month = month_call(cp)
        parts = list(month)
        parts[4] = 1
        self.assertEqual(
            reason(journal.prepare, "k1", cp, tuple(parts)), "bad_call"
        )
        journal.prepare("k1", cp, call)  # 正确数据仍可通过

    def test_single_pending_per_journal(self) -> None:
        """单 pending 约束：未确认记录（含 prepared）阻止新 effect。"""
        journal = Journal(self.path)
        cp = checkpoint()
        journal.prepare("k1", cp, self.buy_call(cp))
        # 同 key 同 payload 幂等仍允许
        journal.prepare("k1", cp, self.buy_call(cp))
        self.assertEqual(
            reason(journal.prepare, "k2", cp, self.buy_call(cp)),
            "pending_unknown",
        )

    def test_unknown_blocks_other_prepares(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        journal.prepare("k1", cp, self.buy_call(cp))
        journal.mark_unknown("k1")
        # 同 key 幂等 prepare 允许，新 effect 拒绝（不自动重发）
        journal.prepare("k1", cp, self.buy_call(cp))
        self.assertEqual(
            reason(journal.prepare, "k2", cp, self.buy_call(cp)), "pending_unknown"
        )
        self.assertEqual(reason(journal.mark_unknown, "missing"), "unknown_key")

    def test_confirm_and_conservation(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        journal.prepare("k1", cp, call)
        after = apply_call(cp, call)
        record = journal.confirm("k1", after, "a" * 64)
        self.assertEqual(record["status"], "confirmed_by_save")
        self.assertEqual(record["save_sha256"], "a" * 64)
        self.assertEqual(journal.active(), after)
        self.assertEqual(reason(journal.mark_unknown, "k1"), "already_confirmed")
        reloaded = Journal(self.path)
        self.assertEqual(reloaded.get("k1")["status"], "confirmed_by_save")
        self.assertEqual(reloaded.active(), after)

    def test_confirm_mismatches(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        journal.prepare("k1", cp, call)
        after = apply_call(cp, call)
        sha = "b" * 64
        cases = {
            "account_mismatch": Checkpoint(**{**after.__dict__, "country": 2}),
            "seq_mismatch": Checkpoint(**{**after.__dict__, "sequence": 7}),
            "branch_mismatch": Checkpoint(**{**after.__dict__, "branch": 9}),
            "cash_diff_mismatch": Checkpoint(**{**after.__dict__, "cash": after.cash + 1}),
            "position_diff_mismatch": Checkpoint(
                **{**after.__dict__, "positions": {**after.positions, 1: 111}}
            ),
            "treasury_diff_mismatch": Checkpoint(**{**after.__dict__, "treasury": 489}),
        }
        for expected, wrong in cases.items():
            self.assertEqual(reason(journal.confirm, "k1", wrong, sha), expected, expected)
        # 正确数据仍可通过：前面的失败没有污染记录
        journal.confirm("k1", after, sha)

    def test_confirm_dividend_and_month(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = dividend_call(cp, 1)
        journal.prepare("k1", cp, call)
        after = apply_call(cp, call)
        record = journal.confirm("k1", after, "d" * 64)
        self.assertEqual(record["status"], "confirmed_by_save")
        self.assertEqual(record["save_sha256"], "d" * 64)
        # 月结：三价格各 +1、quote+1，cash/treasury/持仓不变
        call = month_call(after)
        journal.prepare("k2", after, call)
        end = apply_call(after, call)
        record = journal.confirm("k2", end, "e" * 64)
        self.assertEqual(record["status"], "confirmed_by_save")
        self.assertEqual(journal.active(), end)

    def test_confirm_full_after_diff(self) -> None:
        """confirm 核对完整 after：不该变的持仓/价格/quote/开关也算。"""
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        journal.prepare("k1", cp, call)
        after = apply_call(cp, call)
        cases = {
            "positions_mismatch": Checkpoint(
                **{**after.__dict__, "positions": {**after.positions, 2: 51}}
            ),
            "prices_mismatch": Checkpoint(
                **{**after.__dict__, "prices": {**after.prices, 3: 41}}
            ),
            "quote_mismatch": Checkpoint(
                **{**after.__dict__, "quote_version": 8}
            ),
            "flags_mismatch": Checkpoint(
                **{**after.__dict__, "system_enabled": False}
            ),
            "cash_diff_mismatch": Checkpoint(
                **{**after.__dict__, "cash": after.cash + 1}
            ),
            "treasury_diff_mismatch": Checkpoint(
                **{**after.__dict__, "treasury": after.treasury - 1}
            ),
        }
        for expected, wrong in cases.items():
            self.assertEqual(
                reason(journal.confirm, "k1", wrong, "f" * 64), expected, expected
            )
        self.assertEqual(
            reason(journal.confirm, "k1", after, "not-hex"), "bad_save_sha"
        )
        journal.confirm("k1", after, "f" * 64)

    def test_records_are_deep_copies(self) -> None:
        """返回的 record 是独立副本，改不到内部不可变历史。"""
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        record = journal.prepare("k1", cp, call)
        record["payload"]["before"]["cash"] = "1"
        record["payload"]["call"][0] = 99
        record["status"] = "confirmed_by_save"
        inside = journal.get("k1")
        self.assertEqual(inside["payload"]["before"]["cash"], "5000")
        self.assertEqual(inside["payload"]["call"][0], BUY)
        self.assertEqual(inside["status"], "prepared")
        inside["payload"]["before"]["treasury"] = 0
        self.assertEqual(
            journal.get("k1")["payload"]["before"]["treasury"], 500
        )

    def test_rewind_to_stored_snapshot_new_branch(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        journal.prepare("k1", cp, call)
        after = apply_call(cp, call)
        journal.confirm("k1", after, "c" * 64)
        # 读回旧 checkpoint → 新 branch 提案
        rewound = journal.rewind(cp)
        self.assertEqual(rewound.sequence, cp.sequence)
        self.assertEqual(rewound.cash, cp.cash)
        self.assertNotEqual(rewound.branch, cp.branch)
        call2 = order_call(rewound, context(), 2, "buy", 2, 20, 7)
        record = journal.prepare("k2", rewound, call2)
        self.assertEqual(record["status"], "prepared")
        self.assertNotEqual(record["payload"]["before"]["branch"], cp.branch)
        # 旧历史保留
        self.assertEqual(journal.get("k1")["status"], "confirmed_by_save")
        self.assertIsNotNone(journal.get("k1")["after"])

    def test_rewind_requires_exact_snapshot(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        journal.prepare("k1", cp, self.buy_call(cp))
        # 同 seq 不同状态 → 没有匹配快照
        forged = checkpoint(cash=Decimal("9999"))
        self.assertEqual(reason(journal.rewind, forged), "no_matching_snapshot")

    def test_stale_view_rejected(self) -> None:
        journal = Journal(self.path)
        cp = checkpoint()
        call = self.buy_call(cp)
        journal.prepare("k1", cp, call)
        journal.confirm("k1", apply_call(cp, call), "0" * 64)
        # 同 seq 不同摘要的 before 不能当活动 view
        forged = checkpoint(cash=Decimal("9999"), sequence=6)
        self.assertEqual(
            reason(journal.prepare, "k2", forged, self.buy_call(forged)),
            "stale_view",
        )

    def test_reopening_does_not_allocate_branches(self):
        cp=checkpoint()
        j=Journal(self.path);j.prepare("initial",cp,self.buy_call(cp))
        for _ in range(3):j=Journal(self.path)
        self.assertEqual(j.rewind(cp).branch,cp.branch+1)

    def test_decimal_text_is_not_a_checkpoint_change(self):
        cp=checkpoint(cash=Decimal("5000.000"))
        j=Journal(self.path);j.prepare("initial",cp,self.buy_call(cp))
        same=Checkpoint(**{**cp.__dict__,"cash":Decimal("5000")})
        self.assertEqual(j.rewind(same).cash,cp.cash)

    def test_total_receiving_cash_ceiling(self):
        cp=checkpoint(cash=Decimal("9999"))
        self.assertEqual(reason(order_call,cp,context(),1,"sell",1,1,7),"receive_limit")
        self.assertEqual(reason(dividend_call,cp,1),"receive_limit")

    def test_journal_per_account(self) -> None:
        """两国账户各自独立的 journal；不按"只有玩家国"假设。"""
        journal_a = Journal(TMP_BASE / f"a_{id(self)}.json")
        journal_b = Journal(TMP_BASE / f"b_{id(self)}.json")
        cp_a = checkpoint()
        cp_b = checkpoint(country=42, campaign="c1")
        journal_a.prepare("k1", cp_a, self.buy_call(cp_a))
        call_b = order_call(cp_b, context(country=42), 2, "sell", 5, 20, 7)
        journal_b.prepare("k1", cp_b, call_b)
        self.assertEqual(journal_a.get("k1")["payload"]["before"]["country"], 1)
        self.assertEqual(journal_b.get("k1")["payload"]["before"]["country"], 42)


if __name__ == "__main__":
    unittest.main()
