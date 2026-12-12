"""Causal sweep/retest hypothesis. No database, wall clock or network."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_EVEN
from typing import Sequence

from . import VERSION
from .market import Bar, D, DAY, H4, M15, Snapshot, aggregate

LEVELS = (D(".618"), D(".750"), D(".786"))
MAX_ROUNDING = D(".0001")  # fraction of impulse, in addition to half a tick
ROUND_TRIP = D(".0012")  # explicit stress assumption for fees + slippage
RR_FLOOR = D("3")
PIVOT_HISTORY = 64
SHIFT_WAIT = 8
LIFETIME = 24  # closed execution bars from sweep, inclusive of last possible confirmation
CONFIRMATIONS = 3
HTF_COUNT = 240


@dataclass(frozen=True)
class Plan:
    direction: int
    shifted_at: int
    ratio: Decimal
    zone: str
    entry: Decimal
    stop: Decimal
    target: Decimal
    rr: Decimal


@dataclass(frozen=True)
class Decision:
    symbol: str
    sweep_end: int
    at: int
    state: str
    reason: str
    plan: Plan | None = None
    touched_at: int | None = None
    confirmations: tuple[int, ...] = ()

    @property
    def key(self) -> str:
        # One economic attempt per symbol and sweep, including revised inputs.
        return f"{VERSION}:{self.symbol}:{self.sweep_end}"


def pivots(bars: Sequence[Bar], high: bool):
    """Newest first. Both right neighbours must already be closed."""
    for i in range(len(bars) - 3, 1, -1):
        p = bars[i]
        neighbours = (bars[i - 2], bars[i - 1], bars[i + 1], bars[i + 2])
        if high and all(p.h > x.h for x in neighbours):
            yield i, p.h
        if not high and all(p.l < x.l for x in neighbours):
            yield i, p.l


def orient(bars: Sequence[Bar], side: int) -> Sequence[Bar]:
    # One ordered price axis for the two directions.
    return bars if side == 1 else [b.mirror() for b in bars]


def regime(slow: Sequence[Bar]) -> str | None:
    """4h acceptance above a broken swing, aligned with the last two 12h closes."""
    half_days = aggregate(slow, 3 * H4, H4)
    if len(half_days) < 2 or half_days[-1].c <= half_days[-2].c:
        return "12h_bias"
    pivot = next(pivots(slow[-32:], True), None)
    if not pivot or slow[-1].c <= pivot[1]:
        return "4h_structure"
    return None


def target_price(slow: Sequence[Bar], peak: Decimal) -> Decimal | None:
    """Nearest untouched higher-timeframe swing beyond displacement."""
    levels = []
    for frame in (slow, aggregate(slow, 3 * H4, H4), aggregate(slow, DAY, H4)):
        for i, price in pivots(frame, True):
            if price > peak and all(b.h < price for b in frame[i + 1:]):
                # Check recent 4h bars outside the last complete aggregate too.
                if all(b.h < price for b in reversed(slow) if b.end > frame[i].end):
                    levels.append(price)
    return min(levels, default=None)


def zones(leg: Sequence[Bar]):
    bos = leg[-1]
    for b in reversed(leg[:-1]):
        if b.c < b.o and bos.c > b.h:
            yield "OB", b.c, b.o
            break
    for i in range(len(leg) - 1, 1, -1):
        low, high = leg[i - 2].h, leg[i].l
        if high > low and all(b.l > high for b in leg[i + 1:]):
            yield "FVG", low, high
            break


def build_plan(leg: Sequence[Bar], slow: Sequence[Bar], side: int, tick: Decimal,
               atr: Decimal) -> tuple[Plan | None, str]:
    bottom, peak = leg[0].l, max(x.h for x in leg)
    width = peak - bottom
    if width <= 0 or peak != leg[-1].h:
        return None, "displacement"
    available = tuple(zones(leg))
    if not available:
        return None, "no_ob_fvg"
    # Freeze the first raw intersection. No searching for a better outcome later.
    for ratio in LEVELS:
        raw = peak - width * ratio
        zone = next((name for name, low, high in available if low <= raw <= high), None)
        if zone:
            break
    else:
        return None, "no_fib_intersection"
    entry = (raw / tick).to_integral_value(rounding=ROUND_HALF_EVEN) * tick
    if (abs(entry - raw) > min(tick / 2, width * MAX_ROUNDING)
            or not any(name == zone and lo <= entry <= hi for name, lo, hi in available)):
        return None, "tick_precision"
    veto = regime(slow)
    if veto:
        return None, veto
    target = target_price(slow, peak)
    if target is None or target % tick:
        return None, "no_verified_target"
    stop = ((bottom - atr * D(".1")) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
    if not stop < entry < target or min(side * p for p in (entry, stop, target)) <= 0:
        return None, "invalid_geometry"
    cost = abs(entry) * ROUND_TRIP
    rr = (target - entry - cost) / (entry - stop + cost)
    if rr < RR_FLOOR:
        return None, "net_rr_below_3"
    return Plan(side, leg[-1].end, ratio, zone, side * entry, side * stop, side * target, rr), "qualified"


def evaluate(symbol: str, fast: Sequence[Bar], slow: Sequence[Bar], index: int,
             tick: Decimal) -> Decision:
    """Trace one anchor up to the supplied closed prefix. No future inputs drive selection."""
    sweep = fast[index]
    now = fast[min(len(fast) - 1, index + LIFETIME)].end

    def result(state, reason, at=None, plan=None, contact=None, confirmations=()):
        return Decision(symbol, sweep.end, at or now, state, reason, plan, contact, tuple(confirmations))

    if index < PIVOT_HISTORY or not tick.is_finite() or tick <= 0:
        return result("DATA_GAP", "missing_history_or_tick", sweep.end)
    past = fast[index - PIVOT_HISTORY:index]
    low = next(pivots(past, False), None)
    high = next(pivots(past, True), None)
    long = low is not None and sweep.l < low[1] < sweep.c
    short = high is not None and sweep.h > high[1] > sweep.c
    if long == short:
        return result("REJECTED", "ambiguous_sweep" if long else "no_sweep", sweep.end)
    side = 1 if long else -1
    swept, opposite = (low, high) if long else (high, low)
    atr = sum(max(b.h, a.c) - min(b.l, a.c) for a, b in zip(past[-15:-1], past[-14:])) / 14
    wick = sweep.l if long else sweep.h
    if atr <= 0 or abs(wick - swept[1]) < atr * D(".35"):
        return result("REJECTED", "sweep_too_small", sweep.end)
    if not opposite or any(side * b.c > side * opposite[1] for b in past[opposite[0]+1:]):
        return result("REJECTED", "no_intact_opposite_swing", sweep.end)
    volume = sum(b.v for b in past[-20:]) / 20
    if volume <= 0 or sweep.v < volume * D("1.5"):
        return result("REJECTED", "sweep_volume", sweep.end)

    seq = orient(fast[index:index + LIFETIME + 1], side)
    for j, b in enumerate(seq[1:SHIFT_WAIT + 1], 1):
        if b.l <= seq[0].l:
            return result("INVALIDATED", "sweep_lost", b.end)
        if b.c > side * opposite[1] and b.c > b.o:
            break
    else:
        expired = len(seq) > SHIFT_WAIT
        return result("EXPIRED" if expired else "WATCH", "no_bos", seq[min(len(seq)-1, SHIFT_WAIT)].end)

    def context(t):
        k = bisect_right(slow, t, key=lambda x: x.end)
        if k < HTF_COUNT or slow[k - 1].end != t // H4 * H4:
            return None
        return orient(slow[k - HTF_COUNT:k], side)

    htf = context(b.end)
    if htf is None:
        return result("DATA_GAP", "4h_history", b.end)
    plan, gate = build_plan(seq[:j + 1], htf, side, tick, atr)
    if plan is None:
        return result("REJECTED", gate, b.end)

    boundary = b.h - (b.h - seq[0].l) * LEVELS[-1]
    entry = side * plan.entry
    contact = None
    confirmations = []
    for bar in seq[j + 1:]:
        if bar.l <= side * plan.stop or bar.c < boundary:
            return result("INVALIDATED", "invalidation", bar.end, plan, contact, confirmations)
        if bar.h >= side * plan.target:
            return result("INVALIDATED", "target_already_seen", bar.end, plan, contact, confirmations)
        if contact is None:
            if bar.l <= entry <= bar.h:
                contact = bar.end
            elif bar.h < entry:
                return result("INVALIDATED", "gap_through_entry", bar.end, plan)
            else:
                continue
        if bar.c > entry and bar.c > bar.o:
            confirmations.append(bar.end)
        else:
            confirmations.clear()
        if len(confirmations) == CONFIRMATIONS:
            latest = context(bar.end)
            if latest is None:
                return result("DATA_GAP", "4h_history", bar.end, plan, contact, confirmations)
            if regime(latest):
                return result("INVALIDATED", "regime_changed", bar.end, plan, contact, confirmations)
            return result("CONFIRMED", "closed_reaction", bar.end, plan, contact, confirmations)
    if len(seq) == LIFETIME + 1:
        return result("EXPIRED", "age_limit", now, plan, contact, confirmations)
    if contact is not None:
        return result("TRIGGERED", "awaiting_closes", now, plan, contact, confirmations)
    return result("STALKING", "entry_untouched", now, plan)


def decisions(snapshot: Snapshot) -> list[Decision]:
    """Every live sweep is evaluated independently. Only current transitions are emitted."""
    start = len(snapshot.fast) - LIFETIME - 1
    rows = (evaluate(snapshot.symbol, snapshot.fast, snapshot.slow, i, snapshot.tick)
            for i in range(start, len(snapshot.fast)))
    return [r for r in rows if r.at == snapshot.cutoff]
