"""Independent, archive-only daily range breakout experiment. No alert interface."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR

from .market import DAY, H4, M15, Bar, D, DataIssue
from .strategy import CONFIRMATIONS, HTF_COUNT, ROUND_TRIP, RR_FLOOR, orient, regime, target_price

EXPERIMENT = "previous-day-retest-v1"
RETEST_WAIT = 8


@dataclass(frozen=True)
class PaperIdea:
    direction: int
    breakout: int
    retest: int
    at: int
    entry: Decimal
    stop: Decimal
    target: Decimal
    rr: Decimal


def trace(fast: list[Bar], slow: list[Bar], i: int, tick: Decimal) -> tuple[str, PaperIdea | None]:
    """First body close beyond each prior UTC day extreme. One attempt per side per day."""
    stamp = fast[i].end
    day_pos = ((stamp - M15) % DAY) // M15
    first = i - day_pos
    if first < 96 or i < 20:
        raise DataIssue("daily_history")
    yesterday = fast[first - 96:first]
    high, low = max(b.h for b in yesterday), min(b.l for b in yesterday)
    if low <= fast[i].c <= high:
        return "inside_day", None
    side = 1 if fast[i].c > high else -1
    level = high if side == 1 else -low
    if any(side * b.c > level for b in fast[first:i]):
        return "already_broken", None
    br = fast[i] if side == 1 else fast[i].mirror()
    if not br.o <= level < br.c:
        return "gap", None
    vol = sum(b.v for b in fast[i - 20:i]) / 20
    if vol <= 0 or br.v < vol * D("1.5"):
        return "break_volume", None
    if level % tick:
        return "tick_precision", None

    def context(end):
        k = bisect_right(slow, end, key=lambda x: x.end)
        if k < HTF_COUNT or slow[k - 1].end != end // H4 * H4:
            raise DataIssue("4h_history")
        return orient(slow[k - HTF_COUNT:k], side)

    htf = context(stamp)
    veto = regime(htf)
    if veto:
        return veto, None
    target = target_price(htf, br.h)
    if target is None or target % tick:
        return "no_verified_target", None
    atr = sum(max(b.h, a.c) - min(b.l, a.c) for a, b in zip(fast[i - 15:i - 1], fast[i - 14:i])) / 14
    if atr <= 0:
        return "invalid_volatility", None
    future = orient(fast[i + 1:i + RETEST_WAIT + CONFIRMATIONS], side)
    for j, b in enumerate(future[:RETEST_WAIT]):
        if b.h >= target or b.c <= level:
            return "pre_retest_failure", None
        if b.l <= level:
            break
    else:
        return ("right_censored" if len(future) < RETEST_WAIT else "no_retest"), None
    if b.c <= b.o:
        return "weak_reclaim", None
    stop = ((b.l - atr * D(".10")) / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
    if not stop < level < target or min(side * p for p in (stop, target, level)) <= 0:
        return "invalid_geometry", None
    cost = abs(level) * ROUND_TRIP
    rr = (target - level - cost) / (level - stop + cost)
    if rr < RR_FLOOR:
        return "net_rr_below_3", None
    reaction = future[j:j + CONFIRMATIONS]
    if len(reaction) < CONFIRMATIONS:
        return "right_censored", None
    if (any(x.c <= level or x.h >= target or x.l <= stop for x in reaction)
            or reaction[-1].c <= b.c):
        return "no_acceptance", None
    at = reaction[-1].end
    if regime(context(at)):
        return "regime_changed", None
    return "paper_confirmed", PaperIdea(side, stamp, b.end, at, side * level, side * stop, side * target, rr)
