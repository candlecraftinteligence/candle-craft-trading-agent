"""Offline Binance monthly archives. Current tick proxies never enter the shadow ledger."""
from __future__ import annotations

import calendar
import csv
import hashlib
import io
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from statistics import mean

from . import VERSION
from .daily_break import EXPERIMENT, PaperIdea, trace
from .market import Bar, D, DataIssue, H4, M15, aggregate, bars, symbol_code
from .strategy import Decision, HTF_COUNT, PIVOT_HISTORY, ROUND_TRIP, evaluate

ENTRY_WINDOW = 8
HOLD_BARS = 96


def archive(root: Path, symbol: str, month: str) -> tuple[list[Bar], str]:
    dt = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    name = f"{symbol_code(symbol)}-15m-{dt:%Y-%m}.zip"
    path = root / name
    parts = (root / (name + ".CHECKSUM")).read_text(encoding="utf-8").split()
    if path.stat().st_size > 16_000_000:
        raise DataIssue("archive_size")
    blob = path.read_bytes()
    digest = hashlib.sha256(blob).hexdigest()
    if parts != [digest, name]:
        raise DataIssue("archive_checksum")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if z.namelist() != [name[:-3] + "csv"] or z.infolist()[0].file_size > 8_000_000:
            raise DataIssue("archive_members")
        reader = csv.reader(io.StringIO(z.read(z.namelist()[0]).decode()))
        if next(reader, [])[:7] != ["open_time", "open", "high", "low", "close", "volume", "close_time"]:
            raise DataIssue("archive_header")
        rows = list(reader)
    for row in rows:
        if len(row) < 7:
            raise DataIssue("archive_row")
        row[0], row[6] = int(row[0]), int(row[6])
    count = calendar.monthrange(dt.year, dt.month)[1] * 96
    end = int(dt.timestamp()) * 1000 + count * M15
    return bars(rows, M15, end=end, count=count), digest


@dataclass(frozen=True)
class Outcome:
    status: str
    entry_end: int | None = None
    exit_end: int | None = None
    r_before_funding: Decimal | None = None


def simulate(signal: Decision | PaperIdea, later: list[Bar]) -> Outcome:
    """A cautious paper limit model. A wick is never proof of a user's fill."""
    if isinstance(signal, PaperIdea):
        plan = signal
    elif signal.state == "CONFIRMED" and signal.plan is not None:
        plan = signal.plan
    else:
        raise ValueError("unconfirmed")
    if any(b.end != signal.at + (i + 1) * M15 for i, b in enumerate(later)):
        raise DataIssue("noncausal_or_missing_future")
    side = plan.direction
    limit, stop, target = (side * p for p in (plan.entry, plan.stop, plan.target))
    cost = ROUND_TRIP * plan.entry
    entry_end = None
    for i, raw in enumerate(later):
        bar = raw if side == 1 else raw.mirror()
        if entry_end is None:
            # One complete 15m interval for notice. Avoid a retrospective fill.
            if i == 0:
                if bar.l <= limit or bar.h >= target:
                    return Outcome("moved_during_latency")
                continue
            if bar.h < limit:
                return Outcome("gap_unverifiable")
            if bar.l <= limit <= bar.h:
                entry_end = bar.end
            elif bar.h >= target or i >= ENTRY_WINDOW:
                return Outcome("unfilled")
            else:
                continue
        if bar.l <= stop:
            status, exit_price = "stop", min(stop, bar.o)
        elif bar.h >= target:
            if bar.end == entry_end:
                return Outcome("entry_target_order_unknown", entry_end)
            status, exit_price = "target", target
        elif bar.end - entry_end >= HOLD_BARS * M15:
            status, exit_price = "time_exit", bar.c
        else:
            continue
        return Outcome(status, entry_end, bar.end, (exit_price - limit - cost) / (limit - stop + cost))
    return Outcome("right_censored", entry_end)


def study(root: Path, symbol: str, months: list[str], start: int, end: int, tick: Decimal,
          *, daily_break: bool = False) -> dict:
    if not (start < end and start % M15 == end % M15 == 0 and tick.is_finite() and tick > 0):
        raise DataIssue("invalid_study")
    fast = []
    hashes = {}
    for month in months:
        batch, digest = archive(root, symbol, month)
        fast.extend(batch)
        hashes[month] = digest
    if not fast or fast[-1].end < end:
        raise DataIssue("incomplete_study")
    # start inclusive, end exclusive, UTC sweep open times. Right-censor at end.
    fast = [b for b in fast if b.end <= end]
    slow = aggregate(fast, H4, M15)
    if len(slow) < HTF_COUNT or slow[HTF_COUNT - 1].end > start:
        raise DataIssue("insufficient_warmup")
    counts, outcomes = Counter(), Counter()
    signals = []
    closed = []
    for i in range(PIVOT_HISTORY, len(fast)):
        if fast[i].end <= start:
            continue
        if daily_break:
            reason, event = trace(fast, slow, i, tick)
            counts[reason] += 1
        else:
            result = evaluate(symbol, fast, slow, i, tick)
            if result.state == "DATA_GAP":
                raise DataIssue(result.reason)
            counts[result.reason] += 1
            event = result if result.state == "CONFIRMED" else None
        if event is None:
            continue
        offset = i + (event.at - fast[i].end) // M15 + 1
        later = fast[offset:offset + ENTRY_WINDOW + HOLD_BARS + 1]
        outcome = simulate(event, later)
        outcomes[outcome.status] += 1
        if outcome.r_before_funding is not None:
            closed.append(outcome.r_before_funding)
        signals.append({"decision": asdict(event), "outcome": asdict(outcome)})
    if sum(counts.values()) != (end - start) // M15:
        raise DataIssue("study_coverage")
    return {
        "version": EXPERIMENT if daily_break else VERSION, "symbol": symbol, "mode": "ARCHIVE_TICK_PROXY_ONLY",
        "start": start, "end": end, "round_trip": str(ROUND_TRIP), "tick_proxy": str(tick),
        "inputs": hashes, "anchors": sum(counts.values()), "reasons": dict(counts),
        "confirmed": len(signals), "closed": len(closed), "outcomes": dict(outcomes),
        "mean_R_before_funding": str(mean(closed)) if closed else None,
        "funding": None, "net_expectancy_R": None, "signals": signals,
    }
