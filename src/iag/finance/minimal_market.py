"""金融 S-2 最小市场离线内核（实验原型，非产品路径）。

范围：一个指数、三家公司（证券 ID 1..3）、按国账户（campaign+country 完整引用）。
两个相互独立、默认关闭的开关写进 ``Checkpoint``：

- ``system_enabled``：金融系统结算（机械结算与规则 AI 的世界账务）；
- ``trading_enabled``：经济部证券交易（主动下单）。

写操作门（``Context``）：精确构建、单人、非铁人、逐项授权、与 checkpoint 同
campaign/country。多人与铁人一律拒绝。规则 AI 只为 ``controller='vanilla_ai'``
的帝国产生订单；接入 LLM 的帝国由 LLM 独占控制权，``rule_order`` 对它返回
``None``，且本模块不 claim/切换任何原版控制权。

``order_call`` 只构造提案（固定效果参数九元组），不执行。``Journal`` 用标准库
JSON 加原子 replace 持久化 prepare/unknown/confirm/rewind 语义；这是离线实验
的持久化，不声称生产级 ACID。

``treasury`` 是市场的能量币现金准备金，单位与 ``amount`` 相同，不是份额库存。
本轮四种真实操作（实机 Mod 观察到的语义）：

- 11 buy：``cash-=amount``、目标持仓 ``+=quantity``、``treasury+=amount``；
- 12 sell：``cash+=amount``、目标持仓 ``-=quantity``、``treasury-=amount``；
- 13 dividend：``kind=company``（兼作股息率）、``quantity=`` 现有该股份额、
  ``amount=quantity*kind``，``cash+=amount``、``treasury-=amount``，
  持仓/价格/quote 不变；
- 14 month：``kind/amount/quantity=0``，cash/treasury/持仓不变、三个价格
  各 +1、quote+1。

每笔 ``sequence+1``，``branch`` 不变；除了 14 的 quote+1 外 ``quote_version``
不变。

披露：``public_market`` 只输出已与本国建立通信（或本国）发行人的证券，字段限定为
证券 ID/发行人/价格/量/分红；指数只按可见集合计算。基本面披露粒度默认为
"按年、按行业的区间"（``DISCLOSURE_GRANULARITY``），延迟 90 天
（``DISCLOSURE_DELAY_DAYS``），当前作为常量元数据给出，并未从产出真实计算。

拒绝原因一律用固定 ``ValueError`` 原因码字符串，便于回执映射：

- 门：``unauthorized`` ``not_exact_build`` ``multiplayer`` ``ironman``
  ``campaign_mismatch`` ``country_mismatch`` ``system_disabled`` ``trading_disabled``
- 参数：``unknown_company`` ``unknown_side`` ``bad_quantity``
  ``bad_limit_price`` ``stale_quote``
- 资金与持仓：``limit_not_met`` ``amount_limit`` ``receive_limit``
  ``insufficient_cash`` ``insufficient_position`` ``position_limit``
  ``insufficient_treasury``
- Journal：``bad_key`` ``bad_call`` ``key_conflict`` ``pending_unknown``
  ``stale_view`` ``unknown_key`` ``already_confirmed`` ``account_mismatch``
  ``seq_mismatch`` ``branch_mismatch`` ``quote_mismatch`` ``actor_mismatch``
  ``kind_mismatch`` ``op_amount_mismatch`` ``op_quantity_mismatch``
  ``bad_save_sha`` ``cash_diff_mismatch`` ``position_diff_mismatch``
  ``treasury_diff_mismatch`` ``positions_mismatch`` ``prices_mismatch``
  ``flags_mismatch`` ``no_matching_snapshot``
"""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from threading import RLock
from typing import Any

COMPANY_IDS = (1, 2, 3)
BUY = 11
SELL = 12
DIVIDEND = 13
MONTH = 14
QUANTITY_MAX = 10000
BUY_AMOUNT_MAX = 100000
RECEIVE_CASH_MAX = 10000  # S-2 保守接收现金上限；不代表引擎真实容量。
POSITION_MAX = 1000
DISCLOSURE_GRANULARITY = "annual_sector_range"
DISCLOSURE_DELAY_DAYS = 90

_CALL_FIELDS = 9
_PREPARED = "prepared"
_UNKNOWN = "unknown"
_CONFIRMED = "confirmed_by_save"
_SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _strict_int(value: Any) -> bool:
    return type(value) is int


@dataclass(frozen=True)
class Checkpoint:
    """按国账户的世界状态摘要；``campaign+country`` 是完整账户引用。

    现金为 ``Decimal``（int 会原值转换，绝不经过 float）；价格为正整数；
    持仓为整数份额；``treasury`` 为市场能量币现金准备金（与 ``amount`` 同
    单位，非份额）。两个开关相互独立、默认关闭。
    """

    campaign: str
    country: int
    branch: int
    sequence: int
    quote_version: int
    cash: Decimal
    positions: dict[int, int]
    prices: dict[int, int]
    treasury: int = 0
    system_enabled: bool = False
    trading_enabled: bool = False

    def __post_init__(self) -> None:
        if type(self.campaign) is not str or not self.campaign:
            raise ValueError("bad_campaign")
        for name in ("country", "branch", "sequence", "quote_version"):
            if not _strict_int(getattr(self, name)):
                raise ValueError(f"bad_{name}")
        if not 0 <= self.country < 2**32-1:
            raise ValueError("bad_country")
        if not 1 <= self.branch <= 1000000 or not 0 <= self.sequence <= 1000000 or not 1 <= self.quote_version <= 1000000:
            raise ValueError("bad_checkpoint_counter")
        if not _strict_int(self.treasury) or self.treasury < 0:
            raise ValueError("bad_treasury")
        cash = self.cash
        if type(cash) is int:
            object.__setattr__(self, "cash", Decimal(cash))
        elif type(cash) is not Decimal:
            raise ValueError("bad_cash")  # bool/float/其它类型一律拒绝
        positions = dict(self.positions)
        for key, value in positions.items():
            if (
                not _strict_int(key)
                or key not in COMPANY_IDS
                or not _strict_int(value)
                or value < 0
            ):
                raise ValueError("bad_positions")
        object.__setattr__(self, "positions", {code:positions.get(code,0) for code in COMPANY_IDS})
        prices = dict(self.prices)
        if set(prices) != set(COMPANY_IDS):
            raise ValueError("bad_prices")
        if any(not _strict_int(value) or value <= 0 for value in prices.values()):
            raise ValueError("bad_prices")
        object.__setattr__(self, "prices", prices)
        for name in ("system_enabled", "trading_enabled"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"bad_{name}")


@dataclass(frozen=True)
class Context:
    """写操作门条件；账户引用为 ``campaign+country``，默认全不满足。"""

    exact_build: bool = True
    multiplayer: bool = False
    ironman: bool = False
    authorized: bool = False
    campaign: str = ""
    country: int = 0

    def __post_init__(self) -> None:
        for name in ("exact_build", "multiplayer", "ironman", "authorized"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"bad_{name}")
        if type(self.campaign) is not str:
            raise ValueError("bad_campaign")
        if not _strict_int(self.country):
            raise ValueError("bad_country")


def _gate(checkpoint: Checkpoint, context: Context) -> None:
    if not context.authorized:
        raise ValueError("unauthorized")
    if not context.exact_build:
        raise ValueError("not_exact_build")
    if context.multiplayer:
        raise ValueError("multiplayer")
    if context.ironman:
        raise ValueError("ironman")
    if context.campaign != checkpoint.campaign:
        raise ValueError("campaign_mismatch")
    if context.country != checkpoint.country:
        raise ValueError("country_mismatch")
    if not checkpoint.system_enabled:
        raise ValueError("system_disabled")
    if not checkpoint.trading_enabled:
        raise ValueError("trading_disabled")


def order_call(
    checkpoint: Checkpoint,
    context: Context,
    company: int,
    side: str,
    quantity: int,
    limit_price: int,
    quote_version: int,
) -> tuple[int, ...]:
    """校验并构造订单提案，返回九个整数字段；只构造不执行。

    返回 ``(operation, actor, target, kind, amount, quantity, sequence,
    branch, quote)``：buy=11 / sell=12，actor=target=checkpoint.country，
    kind=company，amount=当前报价*数量，sequence=checkpoint.sequence+1，
    branch/quote 取当前值。bool 冒充 int 一律拒绝。

    treasury 是能量币准备金：买入受份额持仓上限约束（treasury 是收款方，
    不限制买）；卖出要求 ``treasury >= amount``（市场要有足够现金回购）。
    """

    _gate(checkpoint, context)
    if not _strict_int(company) or company not in COMPANY_IDS:
        raise ValueError("unknown_company")
    if not _strict_int(quantity) or not 1 <= quantity <= QUANTITY_MAX:
        raise ValueError("bad_quantity")
    if not _strict_int(limit_price) or limit_price <= 0:
        raise ValueError("bad_limit_price")
    if not _strict_int(quote_version) or quote_version != checkpoint.quote_version:
        raise ValueError("stale_quote")
    price = checkpoint.prices[company]
    amount = price * quantity
    if side == "buy":
        if price > limit_price:
            raise ValueError("limit_not_met")
        if amount > BUY_AMOUNT_MAX:
            raise ValueError("amount_limit")
        if Decimal(amount) > checkpoint.cash:
            raise ValueError("insufficient_cash")
        if checkpoint.positions.get(company, 0) + quantity > POSITION_MAX:
            raise ValueError("position_limit")
        operation = BUY
    elif side == "sell":
        if price < limit_price:
            raise ValueError("limit_not_met")
        if checkpoint.cash + amount > RECEIVE_CASH_MAX:
            raise ValueError("receive_limit")
        if quantity > checkpoint.positions.get(company, 0):
            raise ValueError("insufficient_position")
        if amount > checkpoint.treasury:
            raise ValueError("insufficient_treasury")
        operation = SELL
    else:
        raise ValueError("unknown_side")
    return (
        operation,
        checkpoint.country,
        checkpoint.country,
        company,
        amount,
        quantity,
        checkpoint.sequence + 1,
        checkpoint.branch,
        checkpoint.quote_version,
    )


def public_market(
    companies: list[dict],
    prices: dict[int, int],
    volumes: dict[int, int],
    dividends: dict[int, int],
    *,
    viewer_country: int,
    communicated_countries: set[int],
) -> dict:
    """对外披露视图。

    只出现发行人为本国或已建立通信国家的证券；每项只含证券 ID、发行人引用、
    价格、量、分红——不透传库存、私有基本面或隐藏发行人。``index`` 只按可见
    集合计算（可见价格的算术平均，``Decimal``）。``disclosure`` 给出基本面披露
    策略元数据（粒度/延迟），当前为默认常量。
    """

    visible_countries = {viewer_country, *communicated_countries}
    securities = []
    for entry in companies:
        issuer = entry.get("issuer")
        if issuer not in visible_countries:
            continue
        security = entry["security"]
        securities.append(
            {
                "security": security,
                "issuer": issuer,
                "price": prices[security],
                "volume": volumes[security],
                "dividend": dividends[security],
            }
        )
    securities.sort(key=lambda row: row["security"])
    index = (
        Decimal(sum(row["price"] for row in securities)) / len(securities)
        if securities
        else Decimal(0)
    )
    return {
        "viewer": viewer_country,
        "securities": securities,
        "index": index,
        "disclosure": {
            "granularity": DISCLOSURE_GRANULARITY,
            "delay_days": DISCLOSURE_DELAY_DAYS,
        },
    }


def rule_order(
    checkpoint: Checkpoint,
    *,
    controller: str,
    cash_buffer: int = 0,
    company: int | None = None,
) -> tuple[int, ...] | None:
    """规则 AI 的确定性下单参数，供 ``order_call`` 复核；不调用 LLM。

    ``controller != 'vanilla_ai'``（含 ``'llm'``）或系统结算关闭时返回
    ``None``：接入 LLM 的帝国由 LLM 独占控制，本函数不产生规则订单，也不
    claim/切换原版控制权。买单保留 ``cash_buffer`` 现金缓冲；确定性选择
    可负担中价格最低的公司。
    """

    if controller != "vanilla_ai" or not checkpoint.system_enabled:
        return None
    affordable = [
        code
        for code in COMPANY_IDS
        if checkpoint.cash - checkpoint.prices[code] >= cash_buffer
        and checkpoint.positions.get(code, 0) < POSITION_MAX
    ]
    if not affordable:
        return None
    if company is not None:
        if company not in affordable:
            return None
        choice = company
    else:
        choice = min(affordable, key=lambda code: checkpoint.prices[code])
    price = checkpoint.prices[choice]
    quantity = min(
        int((checkpoint.cash - cash_buffer) // price),
        POSITION_MAX - checkpoint.positions.get(choice, 0),
        QUANTITY_MAX,
        BUY_AMOUNT_MAX // price,
    )
    if quantity <= 0:
        return None
    return (choice, "buy", quantity, price, checkpoint.quote_version)


def dividend_call(checkpoint: Checkpoint, company: int) -> tuple[int, ...]:
    """构造 13 号分红结算提案（九元组）；只构造不执行，不走交易门。

    ``kind=company``（公司 ID 兼作股息率）、``quantity=`` 现有该股份额、
    ``amount=quantity*kind``、seq+1、branch/quote 取当前值。要求
    ``system_enabled``（金融结算开关），不要求 trading。
    """

    if not checkpoint.system_enabled:
        raise ValueError("system_disabled")
    if not _strict_int(company) or company not in COMPANY_IDS:
        raise ValueError("unknown_company")
    quantity = checkpoint.positions.get(company, 0)
    amount = quantity * company
    if not quantity:
        raise ValueError("no_position_for_dividend")
    if checkpoint.cash + amount > RECEIVE_CASH_MAX:
        raise ValueError("receive_limit")
    if amount > checkpoint.treasury:
        raise ValueError("insufficient_treasury")
    return (
        DIVIDEND,
        checkpoint.country,
        checkpoint.country,
        company,
        amount,
        quantity,
        checkpoint.sequence + 1,
        checkpoint.branch,
        checkpoint.quote_version,
    )


def month_call(checkpoint: Checkpoint) -> tuple[int, ...]:
    """构造 14 号月结提案（九元组）；``kind/amount/quantity=0``，seq+1。

    执行语义为三个价格各 +1、quote+1、cash/treasury/持仓不变；这里同样
    只构造不执行，要求 ``system_enabled``。
    """

    if not checkpoint.system_enabled:
        raise ValueError("system_disabled")
    return (
        MONTH,
        checkpoint.country,
        checkpoint.country,
        0,
        0,
        0,
        checkpoint.sequence + 1,
        checkpoint.branch,
        checkpoint.quote_version,
    )


def _checkpoint_data(checkpoint: Checkpoint) -> dict:
    """Checkpoint 的 JSON 安全摘要；现金序列化为字符串，不丢精度。"""

    return {
        "campaign": checkpoint.campaign,
        "country": checkpoint.country,
        "branch": checkpoint.branch,
        "sequence": checkpoint.sequence,
        "quote_version": checkpoint.quote_version,
        "cash": format(checkpoint.cash.normalize(),"f"),
        "positions": {str(key): value for key, value in sorted(checkpoint.positions.items())},
        "prices": {str(key): value for key, value in sorted(checkpoint.prices.items())},
        "treasury": checkpoint.treasury,
        "system_enabled": checkpoint.system_enabled,
        "trading_enabled": checkpoint.trading_enabled,
    }


def _checkpoint_from_data(data: dict) -> Checkpoint:
    return Checkpoint(
        campaign=data["campaign"],
        country=data["country"],
        branch=data["branch"],
        sequence=data["sequence"],
        quote_version=data["quote_version"],
        cash=Decimal(data["cash"]),
        positions={int(key): value for key, value in data["positions"].items()},
        prices={int(key): value for key, value in data["prices"].items()},
        treasury=data["treasury"],
        system_enabled=data["system_enabled"],
        trading_enabled=data["trading_enabled"],
    )


class Journal:
    """标准库 JSON 日记：原子 replace 持久化（非生产级 ACID）。

    - ``prepare``：校验 before 为 Checkpoint、call 为九元组、call 的
      actor/target/sequence/branch/quote 与 before 匹配，再按操作校验
      kind/amount/quantity 与价格语义；同 key 同 payload 幂等返回，不同
      payload 报 ``key_conflict``；已有未确认记录（prepared/unknown）时
      禁止 prepare 其他 effect（单 pending 约束，不自动重发）。
    - ``mark_unknown``：prepared → unknown；已确认记录拒绝。
    - ``confirm``：用读回的存档核对账户/branch/seq/quote 与本操作四类的
      完整 after 差异（含不该变的持仓与价格、开关），``save_sha256`` 必须
      为 64 位 hex，确认后 ``status='confirmed_by_save'``。
    - ``rewind``：只接受与已存快照完整匹配的 checkpoint；切到该快照的活动
      view 并分配新 branch，旧历史保留。
    - 活动 view：第一次 prepare 的 before 为首个锚点；之后 prepare 的
      before 必须等于活动 view（``stale_view``），confirm 后推进到 after。

    返回的 record 一律为独立深拷贝，改动返回值不会污染内部不可变历史。
    同一实例的读写串行化；候选状态成功写入、同步并 replace 后才发布内存。
    多个进程/多个实例共同写同一路径不属于这个离线 JSON 日记的契约。
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = RLock()
        self._state: dict = {"version": 1, "next_branch": 1, "active": None, "records": {}}
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            branches = set()
            for record in data["records"].values():
                for snapshot in (record["payload"]["before"], record.get("after")):
                    if snapshot is not None:
                        branches.add(snapshot["branch"])
            data["next_branch"] = max(data.get("next_branch",1), max(branches,default=0)+1)
            self._state = data

    def _save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=self.path.name + ".", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _commit(self, state: dict) -> None:
        # Caller holds _lock. A storage failure leaves the committed view intact.
        self._save(state)
        self._state = state

    def get(self, key: str) -> dict | None:
        with self._lock:
            record = self._state["records"].get(key)
            return copy.deepcopy(record) if record is not None else None

    def active(self) -> Checkpoint | None:
        with self._lock:
            data = self._state["active"]
            return _checkpoint_from_data(data) if data is not None else None

    def _require(self, key: str) -> dict:
        record = self._state["records"].get(key)
        if record is None:
            raise ValueError("unknown_key")
        return record

    @staticmethod
    def _check_call_against_before(before_data: dict, call: tuple) -> None:
        """call 九元组与 before 摘要的身份/序号/报价及按操作语义匹配。"""

        operation, actor, target, kind, amount, quantity, sequence, branch, quote = call
        if operation not in (BUY, SELL, DIVIDEND, MONTH):
            raise ValueError("bad_call")
        if amount < 0 or quantity < 0:
            raise ValueError("bad_call")
        if actor != before_data["country"] or target != before_data["country"]:
            raise ValueError("actor_mismatch")
        if sequence != before_data["sequence"] + 1:
            raise ValueError("seq_mismatch")
        if branch != before_data["branch"]:
            raise ValueError("branch_mismatch")
        if quote != before_data["quote_version"]:
            raise ValueError("quote_mismatch")
        if operation in (BUY, SELL):
            if kind not in COMPANY_IDS:
                raise ValueError("kind_mismatch")
            price = before_data["prices"].get(str(kind), 0)
            if not 1 <= quantity <= QUANTITY_MAX or amount != price * quantity:
                raise ValueError("bad_call")
            if operation == BUY:
                if amount > BUY_AMOUNT_MAX:
                    raise ValueError("amount_limit")
                if Decimal(amount) > Decimal(before_data["cash"]):
                    raise ValueError("insufficient_cash")
                if before_data["positions"].get(str(kind), 0) + quantity > POSITION_MAX:
                    raise ValueError("position_limit")
            else:
                if amount > RECEIVE_CASH_MAX:
                    raise ValueError("receive_limit")
                if quantity > before_data["positions"].get(str(kind), 0):
                    raise ValueError("insufficient_position")
                if amount > before_data["treasury"]:
                    raise ValueError("insufficient_treasury")
        elif operation == DIVIDEND:
            if kind not in COMPANY_IDS:
                raise ValueError("kind_mismatch")
            held = before_data["positions"].get(str(kind), 0)
            if quantity != held:
                raise ValueError("op_quantity_mismatch")
            if amount != quantity * kind or not quantity:
                raise ValueError("op_amount_mismatch")
            if Decimal(before_data["cash"]) + amount > RECEIVE_CASH_MAX:
                raise ValueError("receive_limit")
            if amount > before_data["treasury"]:
                raise ValueError("insufficient_treasury")
        else:  # MONTH
            if kind != 0 or amount != 0 or quantity != 0:
                raise ValueError("bad_call")

    @staticmethod
    def _check_after(
        before_data: dict, after_data: dict, call: tuple
    ) -> None:
        """完整 after 差异核对：含不该改变的持仓、价格、quote 与开关。"""

        operation, _actor, _target, kind, amount, quantity, _seq, _b, _q = call
        cash_diff = Decimal(after_data["cash"]) - Decimal(before_data["cash"])
        treasury_diff = after_data["treasury"] - before_data["treasury"]
        before_positions = before_data["positions"]
        after_positions = after_data["positions"]
        position_diff = after_positions.get(str(kind), 0) - before_positions.get(
            str(kind), 0
        )
        other_positions_ok = all(
            after_positions.get(str(code), 0) == before_positions.get(str(code), 0)
            for code in COMPANY_IDS
            if code != kind
        )
        if operation == BUY:
            expected = (-amount, quantity, amount)
            price_ok = after_data["prices"] == before_data["prices"]
            positions_ok = other_positions_ok
        elif operation == SELL:
            expected = (amount, -quantity, -amount)
            price_ok = after_data["prices"] == before_data["prices"]
            positions_ok = other_positions_ok
        elif operation == DIVIDEND:
            expected = (amount, 0, -amount)
            price_ok = after_data["prices"] == before_data["prices"]
            positions_ok = other_positions_ok
        else:  # MONTH
            expected = (0, 0, 0)
            price_ok = all(
                after_data["prices"].get(str(code), 0)
                == before_data["prices"][str(code)] + 1
                for code in COMPANY_IDS
            ) and set(after_data["prices"]) == set(before_data["prices"])
            positions_ok = True
        if cash_diff != expected[0]:
            raise ValueError("cash_diff_mismatch")
        if position_diff != expected[1]:
            raise ValueError("position_diff_mismatch")
        if treasury_diff != expected[2]:
            raise ValueError("treasury_diff_mismatch")
        if not positions_ok or (
            operation in (DIVIDEND, MONTH) and after_positions != before_positions
        ):
            raise ValueError("positions_mismatch")
        if not price_ok:
            raise ValueError("prices_mismatch")
        if operation == MONTH:
            if after_data["quote_version"] != before_data["quote_version"] + 1:
                raise ValueError("quote_mismatch")
        elif after_data["quote_version"] != before_data["quote_version"]:
            raise ValueError("quote_mismatch")
        if (
            after_data["system_enabled"] != before_data["system_enabled"]
            or after_data["trading_enabled"] != before_data["trading_enabled"]
        ):
            raise ValueError("flags_mismatch")

    def prepare(self, key: str, before: Checkpoint, call: tuple[int, ...]) -> dict:
        if type(key) is not str or not key:
            raise ValueError("bad_key")
        if type(before) is not Checkpoint:
            raise ValueError("bad_call")
        if (
            type(call) is not tuple
            or len(call) != _CALL_FIELDS
            or any(not _strict_int(field) for field in call)
        ):
            raise ValueError("bad_call")
        before_data = _checkpoint_data(before)
        payload = {"before": before_data, "call": list(call)}
        with self._lock:
            existing = self._state["records"].get(key)
            if existing is not None:
                if existing["payload"] == payload:
                    return copy.deepcopy(existing)
                raise ValueError("key_conflict")
            if any(
                record["status"] != _CONFIRMED
                for record in self._state["records"].values()
            ):
                raise ValueError("pending_unknown")
            self._check_call_against_before(before_data, call)
            if self._state["active"] is not None and self._state["active"] != before_data:
                raise ValueError("stale_view")
            state = copy.deepcopy(self._state)
            state["active"] = before_data
            state["next_branch"] = max(state["next_branch"], before.branch + 1)
            record = {
                "key": key,
                "payload": payload,
                "status": _PREPARED,
                "after": None,
                "save_sha256": None,
            }
            state["records"][key] = record
            self._commit(state)
            return copy.deepcopy(record)

    def mark_unknown(self, key: str) -> dict:
        with self._lock:
            if self._require(key)["status"] == _CONFIRMED:
                raise ValueError("already_confirmed")
            state = copy.deepcopy(self._state)
            record = state["records"][key]
            record["status"] = _UNKNOWN
            self._commit(state)
            return copy.deepcopy(record)

    def confirm(self, key: str, after: Checkpoint, save_sha256: str) -> dict:
        if type(after) is not Checkpoint:
            raise ValueError("bad_call")
        if type(save_sha256) is not str or not _SHA_RE.match(save_sha256):
            raise ValueError("bad_save_sha")
        with self._lock:
            record = self._require(key)
            before_data = record["payload"]["before"]
            call = record["payload"]["call"]
            after_data = _checkpoint_data(after)
            if record["status"] == _CONFIRMED:
                if record["after"] == after_data and record["save_sha256"] == save_sha256:
                    return copy.deepcopy(record)
                raise ValueError("key_conflict")
            if (
                after_data["campaign"] != before_data["campaign"]
                or after_data["country"] != before_data["country"]
            ):
                raise ValueError("account_mismatch")
            if after_data["sequence"] != before_data["sequence"] + 1:
                raise ValueError("seq_mismatch")
            if after_data["branch"] != before_data["branch"]:
                raise ValueError("branch_mismatch")
            self._check_after(before_data, after_data, call)
            state = copy.deepcopy(self._state)
            record = state["records"][key]
            record["status"] = _CONFIRMED
            record["after"] = after_data
            record["save_sha256"] = save_sha256
            state["active"] = after_data
            self._commit(state)
            return copy.deepcopy(record)

    def rewind(self, checkpoint: Checkpoint) -> Checkpoint:
        """把活动 view 切到与 ``checkpoint`` 完整匹配的历史快照。

        返回该快照的 checkpoint（分配新的 branch）；找不到匹配快照抛
        ``no_matching_snapshot``。旧历史记录不删除。
        """

        if type(checkpoint) is not Checkpoint:
            raise ValueError("bad_call")
        target = _checkpoint_data(checkpoint)
        with self._lock:
            matched = None
            for record in self._state["records"].values():
                for snapshot in (record["payload"]["before"], record.get("after")):
                    if snapshot is not None and snapshot == target:
                        matched = snapshot
            if matched is None:
                raise ValueError("no_matching_snapshot")
            state = copy.deepcopy(self._state)
            branch = state["next_branch"]
            state["next_branch"] = branch + 1
            active = dict(matched, branch=branch)
            state["active"] = active
            self._commit(state)
            return _checkpoint_from_data(active)
