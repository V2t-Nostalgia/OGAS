"""S-3 银河市场离线输入层（实验原型，非产品路径）。

四个职责，全部只读、确定性、无外部调用：

- ``extract_inputs``：从存档读出市场估值输入。数据源为当前解析器
  ``WorldStateIndex`` + ``war_observation`` 的 fields/child/scalar（直接子字段
  解析，避免把嵌套同名键当父级字段）。产出 JSON 可序列化结构：campaign、date、
  source_save_sha256、countries 列表。每个国家包含完整数字引用、type、player、
  能量库存字符串（或 None）、殖民地列表（planet/colony 引用 + owner +
  实测 produces/upkeep/profits 资源表）、按资源聚合的生产、生产来源清单、
  缺失原因、war_ids、destroyed_ships。

  实测产出只认 colony 块的 produces/upkeep/profits 三节（上游 stellaris-mcp
  证实它们对应 CColony 原生 produced/upkeep/net 缓存表）；pop_jobs 等声明型
  岗位统计不混入。缺数据返回 None 并记录 missing_reasons，绝不把缺失当 0；
  序列化里真 0 与 null 严格区分。所有国家（含非 default 类型）都进入输出，
  player 由 ``player`` 节判定。殖民地归属以 planet 的 owner/colony 引用做显式
  身份映射，供跨档归属变化核对。估值输入的出处记录在 ``provenance``
  （存档内路径 + 每殖民地 raw SHA256）。

  战损因子只认固定 Mod 的 ``ogas_gal_losses`` 事件计数（监测初始化以来、
  on_ship_destroyed_victim 且存在 combatant From）。计数缺失则报价不可用。
  ``dead_ship`` 原始投影只作诊断，不参与估值；合并/解散的对象消失不作战损。

- ``valuation``：确定性、透明、产出挂钩的估值。三种证券 kind 1=energy、
  2=minerals、3=alloys，价格整数 1..1000，股息 0..3。公式（version=2）：

      production_k = 国家实测 colony produces 聚合（字符串 Decimal 求和）
      profits_k    = 国家实测 colony profits 聚合
      war_discount = 0.15 * len(war_ids)，截断到 0.50
      loss_penalty = 5 * battle_losses，截断到 25；计数未知则报价不可用
      price_k = clamp(floor((50 + production_k) * (1 - war_discount)) - loss_penalty, 1, 1000)
      dividend_k = clamp(floor(profits_k / 25), 0, 3)，profits 缺失时为 null

  缺少对应资源的实测产出时该证券 price=None、reason='missing_production'。
  不引入任何合成的每月 +1 漂移。

- ``rule_orders``：规则 AI 的下单提案（只提案，实盘效果归 Sol 的交易内核）。
  跳过玩家、已被 claim、非 default 国家；system_enabled=False 直接返回 []。
  每次调用至多一个小额提案并带显式 reason；能量预算用 Decimal、报价为整数
  价格，无 float 记账。claim 集合为必填参数。

  规则（确定性顺序评估，满足其一即返回单个提案；buffer=固定 100 能量）：
    1) 现金缓冲：energy < 100 时卖出最贵持仓（最多 5 股），
       reason 'rebuild_cash_buffer'。
    2) 战争减仓：本国处于战争且有持仓时卖出 1 股（最小 kind 优先），
       reason 'war_risk_reduction'。
    3) 和平买入：energy >= 200 且可负担时，先选盈利支持单位分红的证券，
       再选已知零分红、最后选利润未知；同档选价格最低者，买 1..5 股，
       reason 'accumulate_position'。
    均不满足返回 []。买入预算 min(energy - 100, 250 能量) 用 Decimal 计算；
    战争中买入预算减半。

- ``disclose``：信息披露（默认 R6）：viewer 只能看到本国或已建交国家的
  发行人。证券价格/量/分红用最近一期市场记录公开；基本面按年、按资源
  sector 归一化为区间带（high/mid/low/flat），且只披露滞后 90 天以上的
  快照；发行人某资源实测产出缺失（null）时该 sector 条目缺席，绝不补 0。
  viewer 日期的"未来"记录一律剔除（未来泄露测试覆盖）。

延迟算法：Stellaris 纪年 12*30 天 = 360 天/年，day 序号按
``year*360 + (month-1)*30 + (day-1)`` 计算；``DELAY_DAYS = 90``。
年度区间算法：冻结已结束年份最后一份观测快照，在次年 01.01 后 90 天发布，
对可见发行人集合按每个资源 sector 排序分带——全部相等或单边发行人记
'flat'，否则按排名三分位记 low/mid/high。
"""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from iag.platform.war_observation import child, fields, scalar
from iag.stellaris.state.extract_game_state import load_gamestate
from iag.stellaris.state.state_index import WorldStateIndex

SECURITIES = (("energy", 1), ("minerals", 2), ("alloys", 3))
VALUATION_VERSION = 2
RULE_AI_VERSION = 2
DISCLOSURE_DELAY_DAYS = 90
DISCLOSURE_GRANULARITY = "annual_sector_band"

_BASE_PRICE = Decimal(50)
_WAR_DISCOUNT_PER_WAR = Decimal("0.15")
_WAR_DISCOUNT_CAP = Decimal("0.50")
_LOSS_PENALTY_PER_SHIP = 5
_LOSS_PENALTY_CAP = 25
_DIVIDEND_SCALE = Decimal(25)
_CASH_BUFFER = Decimal(100)
_BUY_BUDGET_CAP = Decimal(250)
_RULE_TRADE_MAX_QUANTITY = 5

_RESOURCE_VALUE_RE = re.compile(r"(?m)^\s*([a-z_][a-z0-9_]*)=(-?\d+(?:\.\d+)?)\s*$")
_DATE_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _resource_map(block: str) -> dict[str, str] | None:
    """Parse a produces/upkeep/profits table; None when the section is absent."""

    if not block:
        return None
    return {m.group(1): m.group(2) for m in _RESOURCE_VALUE_RE.finditer(block)}


def _raw_sha(block: str) -> str:
    return hashlib.sha256(block.encode("utf-8")).hexdigest()


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))


def _sum_resource(colonies: list[dict], section: str, resource: str) -> Decimal | None:
    """Aggregate one resource over colonies; None when any colony lacks it."""

    total = Decimal(0)
    seen = False
    for colony in colonies:
        table = colony.get(section)
        if table is None or resource not in table:
            return None
        total += Decimal(table[resource])
        seen = True
    return total if seen else None


def _day_number(date: str) -> int:
    """Stellaris serial day (12 months * 30 days); ValueError on bad input."""

    match = _DATE_RE.match(date)
    if not match:
        raise ValueError("bad_date")
    year, month, day = (int(group) for group in match.groups())
    return year * 360 + (month - 1) * 30 + (day - 1)


def _year(date: str) -> int:
    return int(_DATE_RE.match(date).group(1))


def extract_inputs(save_path: Path) -> dict:
    """Extract save-backed galactic market inputs (JSON-serializable).

    Layout keys are read from the current parsers; nothing is synthesized.
    """

    save_path = Path(save_path)
    raw = save_path.read_bytes()
    text = load_gamestate(save_path)
    index = WorldStateIndex(text)
    players = set(index.player_countries())
    countries_map = index.numeric_map("country")
    planets = index.planets()
    colonies_map = index.optional_numeric_map("colony")

    campaign = ""
    try:
        campaign = scalar(index.optional_section('galaxy')[1:-1], "name") or ""
    except ValueError:
        campaign = ""
    date_match = re.search(r'(?m)^date="([^"]+)"', text)
    date = date_match.group(1) if date_match else ""

    owners: dict[int, list[dict]] = {}
    for planet_id, planet_block in planets.items():
        if not planet_block:
            continue
        owner_raw = scalar(planet_block, "owner")
        if not owner_raw:
            continue
        owner = int(owner_raw)
        colony_ref_raw = scalar(planet_block, "colony")
        colony_ref = int(colony_ref_raw) if colony_ref_raw else None
        entry = {
            "planet": planet_id,
            "colony": colony_ref,
            "owner": owner,
            "produces": None,
            "upkeep": None,
            "profits": None,
            "_sha": None,
            "missing": [],
        }
        if colony_ref is None:
            entry["missing"].append("colony_ref_absent")
        else:
            colony_block = colonies_map.get(colony_ref)
            if colony_block is None:
                entry["missing"].append("colony_object_absent")
            else:
                entry["_sha"] = _raw_sha(colony_block)
                for section in ("produces", "upkeep", "profits"):
                    table = _resource_map(child(colony_block, section))
                    entry[section] = table
                    if table is None:
                        entry["missing"].append(f"{section}_absent")
        owners.setdefault(owner, []).append(entry)

    war_ids_by_country: dict[int, list[int]] = {}
    for war_id, war_block in index.optional_numeric_map("war").items():
        if not war_block:
            continue
        for side in ("attackers", "defenders"):
            for key, participant, block in fields(child(war_block, side)):
                if key is None and block:
                    participant_raw = scalar(participant, "country")
                    if participant_raw:
                        war_ids_by_country.setdefault(int(participant_raw), []).append(war_id)

    dead_ship_map = index.optional_numeric_map("dead_ship")
    dead_ship_section = index.optional_section("dead_ship")
    # Section present (even empty) = explicit destroyed-ship ledger; absent key = unknown.
    destroyed_known = dead_ship_section != "" or bool(dead_ship_map)
    unattributed_destroyed = 0
    destroyed_by_country: dict[int, list[int]] = {}
    for ship_id, ship_block in dead_ship_map.items():
        ship_owner = scalar(ship_block, "owner") if ship_block else ""
        if not ship_owner:
            unattributed_destroyed += 1
        else:
            destroyed_by_country.setdefault(int(ship_owner), []).append(ship_id)

    countries = []
    for country_id in sorted(countries_map):
        block = countries_map[country_id]
        if block is None:
            continue
        colonies = owners.get(country_id, [])
        missing_reasons = []
        for colony in colonies:
            missing_reasons.extend(colony["missing"])
        if not colonies:
            missing_reasons.append("no_owned_colonies")
        elif all(colony["produces"] is None for colony in colonies):
            missing_reasons.append("colony_produces_absent")

        production = {}
        profits = {}
        production_sources = []
        for resource, _kind in SECURITIES:
            produced = _sum_resource(colonies, "produces", resource)
            net = _sum_resource(colonies, "profits", resource)
            production[resource] = format(produced, "f") if produced is not None else None
            profits[resource] = format(net, "f") if net is not None else None
            if produced is not None:
                production_sources.append(resource)
            elif colonies and any(colony["produces"] for colony in colonies):
                missing_reasons.append(f"{resource}_produces_partial")

        war_ids = sorted(set(war_ids_by_country.get(country_id, []))) if index.optional_section('war') else None
        if destroyed_known:
            destroyed_ships = sorted(destroyed_by_country.get(country_id, []))
            if not destroyed_ships and unattributed_destroyed:
                missing_reasons.append("destroyed_ships_unattributed")
        else:
            destroyed_ships = None
            missing_reasons.append("dead_ship_section_absent")

        economy = child(child(block, "modules"), "standard_economy_module")
        energy = None
        if economy:
            resources = child(economy, "resources")
            if resources:
                energy = (_resource_map(resources) or {}).get("energy")
        if energy is None:
            missing_reasons.append("energy_stock_absent")
        loss_match = re.search(r'(?m)^\s*ogas_gal_losses=(\d+(?:\.0+)?)\s*$', block)
        battle_losses = int(Decimal(loss_match[1])) if loss_match else None

        countries.append(
            {
                "country": country_id,
                "type": scalar(block, "type") or "",
                "player": country_id in players,
                "energy": energy,
                "colonies": [
                    {
                        "planet": colony["planet"],
                        "colony": colony["colony"],
                        "owner": colony["owner"],
                        "produces": colony["produces"],
                        "upkeep": colony["upkeep"],
                        "profits": colony["profits"],
                    }
                    for colony in colonies
                ],
                "production": production,
                "profits": profits,
                "production_sources": production_sources,
                "missing_reasons": sorted(set(missing_reasons)),
                "war_ids": war_ids,
                "destroyed_ships": destroyed_ships,
                "battle_losses": battle_losses,
                "provenance": {
                    "source_save_sha256": hashlib.sha256(raw).hexdigest(),
                    "observation_date": date,
                    "battle_loss_path": f"country/{country_id}/variables/ogas_gal_losses",
                    "battle_loss_kind": "explicit_on_ship_destroyed_victim_with_combatant_from_since_monitor_initialization",
                    "country_path": f"country/{country_id}",
                    "economy_path": (
                        f"country/{country_id}/modules/"
                        "standard_economy_module/resources"
                    ),
                    "colony_raw_sha256": {
                        str(colony["colony"]): colony["_sha"]
                        for colony in colonies
                        if colony["_sha"]
                    },
                },
            }
        )

    return {
        "campaign": campaign,
        "date": date,
        "source_save_sha256": hashlib.sha256(raw).hexdigest(),
        "countries": countries,
    }


def valuation(country: dict) -> dict:
    """Deterministic production-linked valuation for one extracted country.

    One entry per security kind (1 energy, 2 minerals, 3 alloys) with integer
    price 1..1000 and dividend 0..3; price=None + reason when the required
    production input is missing. Formula, version and provenance are embedded.
    """

    war_ids = country.get("war_ids")
    if war_ids is None:
        return {'country':country.get('country'),'securities':[{'kind':k,'resource':r,'price':None,'dividend':None,'reason':'war_state_unknown'} for r,k in SECURITIES], 'formula':{'version':VALUATION_VERSION},'provenance':country.get('provenance',{})}
    losses = country.get("battle_losses")
    war_discount = min(_WAR_DISCOUNT_PER_WAR * len(war_ids), _WAR_DISCOUNT_CAP)
    if losses is None:
        loss_penalty = None
        loss_reason = "battle_loss_unknown"
    else:
        loss_penalty = min(_LOSS_PENALTY_PER_SHIP * losses, _LOSS_PENALTY_CAP)
        loss_reason = None

    production = country.get("production") or {}
    profits = country.get("profits") or {}
    securities = []
    for resource, kind in SECURITIES:
        gross = _decimal(production.get(resource))
        net = _decimal(profits.get(resource))
        if gross is None:
            securities.append(
                {
                    "kind": kind,
                    "resource": resource,
                    "price": None,
                    "dividend": None,
                    "reason": "missing_production",
                }
            )
            continue
        if loss_penalty is None:
            securities.append({"kind": kind, "resource": resource, "price": None,
                               "dividend": None, "reason": "battle_loss_unknown"})
            continue
        discounted = int(
            ((_BASE_PRICE + gross) * (1 - war_discount)).to_integral_value(
                rounding="ROUND_FLOOR"
            )
        )
        price = max(1, min(1000, discounted - loss_penalty))
        dividend = None if net is None else max(0, min(3, int(net / _DIVIDEND_SCALE)))
        securities.append(
            {
                "kind": kind,
                "resource": resource,
                "price": price,
                "dividend": dividend,
                "reason": "missing_profits" if net is None else loss_reason,
                "inputs": {
                    "production": format(gross, "f"),
                    "profits": format(net, "f") if net is not None else None,
                    "war_ids": list(war_ids),
                    "battle_losses": losses,
                },
            }
        )
    return {
        "country": country.get("country"),
        "securities": securities,
        "formula": {
            "version": VALUATION_VERSION,
            "price": (
                "clamp(floor((50 + production) * (1 - war_discount)) "
                "- loss_penalty, 1, 1000)"
            ),
            "war_discount": "min(0.15 * len(war_ids), 0.50)",
            "loss_penalty": (
                "min(5 * battle_losses, 25); quote unavailable when event counter is unknown; dead_ship is diagnostic only"
            ),
            "dividend": "clamp(floor(profits / 25), 0, 3)",
        },
        "provenance": country.get("provenance", {}),
    }


def rule_orders(
    country: dict,
    valuations: list[dict],
    positions: dict[int, int],
    claimed_countries: set[int],
    *,
    system_enabled: bool = False,
) -> list[dict]:
    """At most one small order proposal per call; proposal only, no effects.

    Skips players, claimed countries and non-default issuers; returns [] when
    the financial system is disabled. All money math uses Decimal; quote is the
    integer valuation price. ``claimed_countries`` is mandatory (no default).
    """

    if type(claimed_countries) is not set:
        raise ValueError("bad_claimed_countries")
    if not system_enabled:
        return []
    country_id = country.get("country")
    if country.get("player"):
        return []
    if country_id in claimed_countries:
        return []
    if country.get("type") != "default":
        return []

    energy = _decimal(country.get("energy"))
    if energy is None or country.get('war_ids') is None:
        return []
    buffer = _CASH_BUFFER
    at_war = bool(country.get("war_ids"))
    budget = min(energy - buffer, _BUY_BUDGET_CAP)
    if at_war:
        budget = budget / 2

    quotes = {
        entry["kind"]: entry["price"]
        for entry in valuations
        if entry.get("price") is not None
    }
    held = {
        kind: quantity
        for kind, quantity in positions.items()
        if type(quantity) is int and quantity > 0 and kind in quotes
    }

    def proposal(kind: int, side: str, quantity: int, reason: str) -> dict:
        price = quotes[kind]
        signal = next(entry.get('dividend') for entry in valuations if entry['kind']==kind)
        return {
            'rule_version':RULE_AI_VERSION,
            'selection':('positive_profit_unit_dividend' if signal is not None and signal>0 else 'known_zero_dividend_price' if signal==0 else 'price_with_profit_unavailable') if side=='buy' else 'cash_or_war_risk',
            "country": country_id,
            "kind": kind,
            "side": side,
            "quantity": quantity,
            "quote": price,
            "amount": format(Decimal(price) * quantity, "f"),
            "reason": reason,
        }

    if energy < buffer and held:
        kind = max(held, key=lambda code: (quotes[code], code))
        quantity = min(held[kind], _RULE_TRADE_MAX_QUANTITY)
        return [proposal(kind, "sell", quantity, "rebuild_cash_buffer")]

    if at_war and held:
        for kind in sorted(held):
            return [proposal(kind, "sell", 1, "war_risk_reduction")]

    def preference(kind):
        signal=next(entry.get('dividend') for entry in valuations if entry['kind']==kind)
        return (2 if signal is None else 0 if signal>0 else 1, quotes[kind],kind)
    affordable = sorted(
        (kind for kind, price in quotes.items() if Decimal(price) <= budget),
        key=preference,
    )
    if energy >= buffer * 2 and affordable:
        kind = affordable[0]
        quantity = min(_RULE_TRADE_MAX_QUANTITY, int(budget // Decimal(quotes[kind])))
        if quantity > 0:
            return [proposal(kind, "buy", quantity, "accumulate_position")]
    return []


def disclose(
    history: list[dict],
    viewer_country: int,
    contacted: set[int],
    date: str,
) -> dict:
    """R6 disclosure: own/contacted issuers only; delayed annual sector bands.

    ``history`` entries look like
    ``{"date": str, "securities": {security: {"issuer","price","volume","dividend"}},
    "fundamentals": {country: {resource: production str|None}}}``.
    Securities use the latest record at or before ``date``; fundamentals use
    records at least ``DISCLOSURE_DELAY_DAYS`` before ``date``. Records in the
    viewer's future are dropped entirely.
    """

    visible = {viewer_country, *contacted}
    view_day = _day_number(date)
    past = [record for record in history if _day_number(record["date"]) <= view_day]
    # Freeze the final observation of each completed calendar year. Release once,
    # 90 days after year close; never silently revise an ongoing year's band monthly.
    annual = {}
    for record in sorted(past, key=lambda r: _day_number(r["date"])):
        annual[_year(record["date"])] = record
    lagged = [record for year, record in annual.items()
              if view_day >= _day_number(f"{year+1}.01.01") + DISCLOSURE_DELAY_DAYS]

    securities = []
    latest_market = max(past, key=lambda record: _day_number(record["date"]), default=None)
    if latest_market is not None:
        for security,quote in sorted((latest_market.get('securities') or {}).items()):
            issuer=quote['issuer']
            if issuer in visible:
                securities.append(
                    {
                        'security':security,
                        "issuer": issuer,
                        "price": quote.get("price"),
                        "volume": quote.get("volume"),
                        "dividend": quote.get("dividend"),
                        "as_of": latest_market["date"],
                    }
                )

    listed_visible_issuers={entry['issuer'] for entry in securities}
    per_year: dict[int, dict[str, dict[int, Decimal]]] = {}
    for record in sorted(lagged, key=lambda item: _day_number(item["date"])):
        year = _year(record["date"])
        bucket = per_year.setdefault(year, {})
        for issuer, resources in (record.get("fundamentals") or {}).items():
            if issuer not in listed_visible_issuers:
                continue
            for resource, _kind in SECURITIES:
                value = resources.get(resource)
                if value is None:
                    continue
                bucket.setdefault(resource, {})[issuer] = Decimal(str(value))

    fundamentals_view = []
    for year in sorted(per_year):
        sectors = {}
        for resource, values in sorted(per_year[year].items()):
            ordered = sorted(values.items(), key=lambda item: (item[1], item[0]))
            if len(ordered) == 1 or ordered[0][1] == ordered[-1][1]:
                bands = {issuer: "flat" for issuer, _ in ordered}
            else:
                count = len(ordered)
                bands = {}
                for rank, (issuer, _value) in enumerate(ordered):
                    third = rank * 3 // count
                    bands[issuer] = ("low", "mid", "high")[min(third, 2)]
            sectors[resource] = {
                "bands": bands,
                "issuers_reported": len(ordered),
            }
        if sectors:
            fundamentals_view.append({"year": year, "sectors": sectors})

    index_prices=[Decimal(str(q['price'])) for q in securities if q['price'] is not None]
    return {
        "viewer": viewer_country,
        'index':format(sum(index_prices,Decimal(0))/len(index_prices),'f') if index_prices else None,
        'index_constituents':[q['security'] for q in securities if q['price'] is not None],
        "visible_issuers": sorted(listed_visible_issuers),
        "securities": securities,
        "fundamentals": fundamentals_view,
        "disclosure": {
            "granularity": DISCLOSURE_GRANULARITY,
            "delay_days": DISCLOSURE_DELAY_DAYS,
        },
    }
