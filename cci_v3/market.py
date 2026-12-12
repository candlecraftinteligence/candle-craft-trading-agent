"""Validated, UTC-aligned, fully closed Binance USD-M observations."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Sequence

M15 = 900_000
H4 = 16 * M15
DAY = H4 * 6
FAST_COUNT = 128
SLOW_COUNT = 252
D = Decimal


class DataIssue(ValueError):
    """No strategy decision is allowed when source evidence is incomplete."""


def symbol_code(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Z0-9]{1,24}USDT", value):
        raise DataIssue("invalid_symbol")
    return value


def number(raw: object) -> Decimal:
    if type(raw) not in (str, int, Decimal):
        raise DataIssue("invalid_decimal")
    try:
        value = D(raw)
    except InvalidOperation as exc:
        raise DataIssue("invalid_decimal") from exc
    if not value.is_finite() or not -18 <= value.as_tuple().exponent <= 18 or abs(value) > D("1e24"):
        raise DataIssue("invalid_decimal")
    return value


def tick_for(contract: dict, symbol: str) -> Decimal:
    if not isinstance(contract, dict) or any(contract.get(key) != value for key, value in {
        "symbol": symbol_code(symbol), "contractType": "PERPETUAL",
        "quoteAsset": "USDT", "status": "TRADING",
    }.items()):
        raise DataIssue("unverified_contract")
    filters = contract.get("filters")
    if not isinstance(filters, list):
        raise DataIssue("missing_price_filter")
    ticks = [f.get("tickSize") for f in filters if isinstance(f, dict) and f.get("filterType") == "PRICE_FILTER"]
    if len(ticks) != 1 or (tick := number(ticks[0])) <= 0:
        raise DataIssue("invalid_tick")
    return tick


@dataclass(frozen=True, slots=True)
class Bar:
    end: int  # exclusive end in milliseconds
    o: Decimal
    h: Decimal
    l: Decimal
    c: Decimal
    v: Decimal

    def mirror(self) -> Bar:
        return Bar(self.end, -self.o, -self.l, -self.h, -self.c, self.v)


def bars(rows: Sequence, interval: int, *, end: int | None = None, count: int | None = None) -> list[Bar]:
    if not isinstance(rows, (tuple, list)) or not rows or (count is not None and len(rows) != count):
        raise DataIssue("missing_history")
    result = []
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) < 7:
            raise DataIssue("bad_kline")
        if type(row[0]) is not int or type(row[6]) is not int:
            raise DataIssue("bad_timestamp")
        start = row[0]
        if start < 0 or start % interval or row[6] + 1 != start + interval:
            raise DataIssue("bad_boundary")
        if result and result[-1].end != start:
            raise DataIssue("gap_or_duplicate")
        b = Bar(start + interval, *(number(x) for x in row[1:6]))
        if not (0 < b.l <= min(b.o, b.c) <= max(b.o, b.c) <= b.h and b.v >= 0):
            raise DataIssue("bad_ohlcv")
        result.append(b)
    if end is not None and result[-1].end != end:
        raise DataIssue("stale_or_future")
    return result


def aggregate(source: Sequence[Bar], width: int, step: int) -> list[Bar]:
    """Only complete groups. Never synthesize missing or in-progress data."""
    if width < step or width % step:
        raise DataIssue("bad_interval")
    size = width // step
    result = []
    for i, b in enumerate(source):
        if i and b.end != source[i - 1].end + step:
            raise DataIssue("gap_or_duplicate")
        if b.end % width or i + 1 < size:
            continue
        group = source[i + 1 - size:i + 1]
        result.append(Bar(b.end, group[0].o, max(k.h for k in group), min(k.l for k in group),
                          b.c, sum((k.v for k in group), D(0))))
    return result


@dataclass(frozen=True)
class Snapshot:
    symbol: str
    cutoff: int
    tick: Decimal
    fast: list[Bar]
    slow: list[Bar]

    @classmethod
    def parse(cls, raw: dict) -> Snapshot:
        symbol = symbol_code(raw["symbol"])
        end = raw["cutoff"]
        if type(end) is not int or end <= 0 or end % M15:
            raise DataIssue("invalid_cutoff")
        tick = tick_for(raw["contract"], symbol)
        fast = bars(raw["15m"], M15, end=end, count=FAST_COUNT)
        slow = bars(raw["4h"], H4, end=end // H4 * H4, count=SLOW_COUNT)
        # Native and reconstructed bars must agree over their closed overlap.
        by_end = {b.end: b for b in slow}
        for b in aggregate(fast, H4, M15):
            other = by_end.get(b.end)
            if other is None or (b.o, b.h, b.l, b.c) != (other.o, other.h, other.l, other.c):
                raise DataIssue("cross_timeframe_mismatch")
        return cls(symbol, end, tick, fast, slow)
