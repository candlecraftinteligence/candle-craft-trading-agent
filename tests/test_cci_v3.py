"""Independent shadow tests. Deterministic generated markets, no account or external calls."""
import asyncio
import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal as D

import httpx
import pytest

from cci_v3.__main__ import main
from cci_v3.feed import Batch, acquire
from cci_v3.market import DAY, FAST_COUNT, H4, M15, SLOW_COUNT, Bar, DataIssue, Snapshot, aggregate
from cci_v3.research import archive, simulate
from cci_v3.shadow import open_store, record, replay, telegram_preview
from cci_v3.strategy import LEVELS, decisions, evaluate

pytestmark = pytest.mark.no_auto_epoch
T = 20_000 * DAY


def row(end, step, o, h, low, c, volume=10):
    return [end - step, str(o), str(h), str(low), str(c), str(volume), end - 1]


def fixture(ratio=D(".750"), short=False, extra=0):
    entry = 130 - 30 * ratio
    slow = [row(T - j * H4, H4, 110, 114, 109, 111, 160) for j in reversed(range(SLOW_COUNT))]
    slow[-45][2] = "200"
    slow[-11][2] = "115"
    fast = [row(T - j * M15, M15, 110, 114, 109, 111) for j in reversed(range(FAST_COUNT))]
    fast[-16:] = [row(T - j * M15, M15, 119, 122, 117, 120) for j in reversed(range(16))]
    fast[-9][2] = "127"
    fast[-6][3] = "104"
    slow[-1] = row(T, H4, 119, 127, 104, 120, 160)
    fast += [row(T + M15, M15, entry + D(".1"), 120, 100, entry - D(".1"), 20),
             row(T + 2 * M15, M15, 125, 130, 124, 129),
             row(T + 3 * M15, M15, entry + 1, 120, entry, entry + 2),
             row(T + 4 * M15, M15, 119, 124, 118, 122),
             row(T + 5 * M15, M15, 122, 126, 121, 125)]
    fast.extend(row(T + j * M15, M15, 122, 126, 121, 125) for j in range(6, 6 + extra))
    if short:
        for b in fast + slow:
            b[1:5] = [str(300 - D(b[i])) for i in (1, 3, 2, 4)]
    return {"symbol": "BTCUSDT", "cutoff": fast[-1][6] + 1,
            "contract": {"symbol": "BTCUSDT", "quoteAsset": "USDT", "contractType": "PERPETUAL",
                         "status": "TRADING", "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"}]},
            "15m": fast[-FAST_COUNT:], "4h": slow}


def anchor(raw):
    s = Snapshot.parse(raw)
    i = next(i for i, b in enumerate(s.fast) if b.end == T + M15)
    return evaluate(s.symbol, s.fast, s.slow, i, s.tick)


@pytest.mark.parametrize("ratio", LEVELS)
@pytest.mark.parametrize("short", [True, False])
def test_three_actual_closes_and_exact_replay(ratio, short, tmp_path):
    raw = fixture(ratio, short)
    s = Snapshot.parse(raw)
    i = len(s.fast) - 5
    path = [evaluate(s.symbol, s.fast[:i + n], s.slow, i, s.tick) for n in range(1, 6)]
    assert [d.state for d in path] == ["WATCH", "STALKING", "TRIGGERED", "TRIGGERED", "CONFIRMED"]
    assert [len(d.confirmations) for d in path] == [0, 0, 1, 2, 3]
    assert all(telegram_preview(d, d.at) is None for d in path[:-1])
    confirmed = path[-1]
    assert confirmed.plan.ratio == ratio and confirmed.plan.rr >= 3
    assert confirmed.plan.direction == (-1 if short else 1)
    assert confirmed.touched_at == T + 3 * M15
    assert confirmed == anchor(raw)
    assert confirmed in decisions(s)
    assert telegram_preview(confirmed, s.cutoff + M15) is None
    changed = replace(confirmed, confirmations=(confirmed.at,) * 3)
    assert telegram_preview(changed, s.cutoff) is None
    assert telegram_preview(replace(confirmed, plan=replace(confirmed.plan, rr=D("2.99"))), s.cutoff) is None
    with closing(open_store(tmp_path)) as db:
        batch = Batch(cutoff=s.cutoff, inputs={s.symbol: raw})
        assert record(db, batch)["preview_ids"] == [confirmed.key]
        assert record(db, batch)["status"] == "NO_NEW_CLOSE"
        after = fixture(ratio, short, extra=1)
        result = record(db, Batch(cutoff=after["cutoff"], inputs={s.symbol: after}))
        assert result["preview_ids"] == []
        assert replay(db) == {"verified": 2, "previews": 1, "status": "MATCH"}
        body, = db.execute("SELECT body FROM previews").fetchone()
        assert "Risk of loss" in body and "SHADOW ONLY" in body
        assert ("SHORT" if short else "LONG") in body
    assert main(["replay", "--store", str(tmp_path)]) == 0


@pytest.mark.parametrize("field,value,message", [
    ("15m", "duplicate", "gap_or_duplicate"), ("15m", "short", "missing_history"),
    ("4h", "future", "stale_or_future"), ("4h", "bad", "cross_timeframe_mismatch"),
    ("15m", "nan", "invalid_decimal"), ("15m", "negative", "bad_ohlcv"),
    ("contract", "wrong", "unverified_contract"), ("contract", "missing", "invalid_tick"),
])
def test_data_failure_never_becomes_a_strategy_decision(field, value, message):
    raw = fixture()
    x = raw[field]
    if value == "duplicate":
        x[7] = x[6]
    elif value == "short":
        x.pop()
    elif value == "future":
        for v in x:
            v[0] += H4
            v[6] += H4
    elif value == "bad":
        x[-1][2] = "128"
    elif value == "nan":
        x[-1][3] = "NaN"
    elif value == "negative":
        x[-1][5] = "-1"
    elif value == "wrong":
        x["symbol"] = "ETHUSDT"
    else:
        x["filters"] = []
    with pytest.raises(DataIssue, match=message):
        Snapshot.parse(raw)


def test_no_contact_wick_or_weak_volume_cannot_confirm():
    raw = fixture()
    raw["15m"][-3][3] = "108"
    assert anchor(raw).state == "STALKING"
    raw = fixture()
    raw["15m"][-3][1] = "111"
    assert anchor(raw).state == "TRIGGERED"
    assert len(anchor(raw).confirmations) == 2
    raw = fixture()
    raw["15m"][-5][5] = "14"
    assert anchor(raw).reason == "sweep_volume"
    raw = fixture()
    raw["15m"][-3][3] = "90"
    assert anchor(raw).state == "INVALIDATED"
    raw = fixture()
    raw["4h"][-45][2] = "131"
    assert anchor(raw).reason == "net_rr_below_3"


def test_full_bars_only_and_ambiguous_paper_outcome():
    signal = anchor(fixture())
    e = signal.plan.entry
    future = [Bar(signal.at + M15, e+2, e+3, e+1, e+2, D(1)),
              Bar(signal.at + 2*M15, e+1, D(220), D(80), e, D(1))]
    assert simulate(signal, future).status == "stop"
    assert simulate(signal, future).r_before_funding == -1
    assert simulate(signal, future[:1]).status == "right_censored"
    assert simulate(signal, [replace(future[0], l=e)]).status == "moved_during_latency"
    with pytest.raises(DataIssue):
        simulate(signal, future[1:])
    with pytest.raises(ValueError):
        simulate(replace(signal, state="STALKING"), [])
    assert not aggregate(future, H4, M15)


def test_foreign_db_conflict_and_replay_tampering(tmp_path):
    foreign = tmp_path / "cci-v3-shadow-v1.sqlite3"
    with closing(sqlite3.connect(foreign)) as other:
        other.execute("CREATE TABLE unrelated(n)")
    initial = foreign.read_bytes()
    with pytest.raises(DataIssue, match="foreign_store"):
        open_store(tmp_path)
    assert foreign.read_bytes() == initial
    with closing(open_store(tmp_path / "own")) as db:
        raw = fixture()
        batch = Batch(cutoff=raw["cutoff"], inputs={"BTCUSDT": raw})
        assert record(db, Batch())["status"] == "EMPTY"
        assert record(db, Batch(errors={"BTCUSDT": "timeout"}))["status"] == "FAILED"
        assert record(db, batch)["status"] == "EVALUATED"
        raw["15m"][-1][5] = "20"
        assert record(db, batch)["issues"] == {"BTCUSDT": "conflicting_or_old_input"}
        assert replay(db)["verified"] == 1
        db.execute("UPDATE scans SET decisions='[]'")
        with pytest.raises(DataIssue, match="replay_mismatch"):
            replay(db)


def test_public_feed_timeout_isolated_and_fresh_cutoff():
    raw = fixture()
    cutoff = raw["cutoff"]

    async def handler(request):
        assert request.url.host == "fapi.binance.com" and request.method == "GET"
        if request.url.path.endswith("/time"):
            return httpx.Response(200, json={"serverTime": cutoff + 100})
        if request.url.path.endswith("/exchangeInfo"):
            return httpx.Response(200, json={"symbols": [raw["contract"], dict(raw["contract"], symbol="ETHUSDT")]})
        assert request.url.path.endswith("/klines")
        params = request.url.params
        if params["symbol"] == "ETHUSDT":
            await asyncio.Event().wait()
        series = raw[params["interval"]]
        assert int(params["endTime"]) == series[-1][6]
        return httpx.Response(200, json=series)

    result = asyncio.run(acquire(["BTCUSDT", "ETHUSDT"], transport=httpx.MockTransport(handler),
                                 clock=lambda: cutoff + 200, timeout=.2))
    assert set(result.inputs) == {"BTCUSDT"}
    assert result.errors == {"ETHUSDT": "klines:TimeoutError"}
    assert anchor(result.inputs["BTCUSDT"]).state == "CONFIRMED"


@pytest.mark.parametrize("code", [418, 429, 503])
def test_rate_limit_and_http_errors_stop_at_metadata(code):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(code, headers={"Retry-After": "60"})

    result = asyncio.run(acquire(["BTCUSDT", "ETHUSDT"], transport=httpx.MockTransport(handler)))
    assert not result.inputs and len(result.errors) == 2 and len(calls) == 1
    assert result.timings[0]["retry_after"] == "60"


def test_checksum_required(tmp_path):
    name = "BTCUSDT-15m-2026-01.zip"
    (tmp_path / name).write_bytes(b"corrupted")
    (tmp_path / (name + ".CHECKSUM")).write_text("0" * 64 + "  " + name)
    with pytest.raises(DataIssue, match="archive_checksum"):
        archive(tmp_path, "BTCUSDT", "2026-01")


def test_future_candle_cannot_change_a_closed_decision():
    s = Snapshot.parse(fixture())
    confirmed = anchor(fixture())
    future = [Bar(s.cutoff + M15, D(110), D(130), D(1), D(90), D(30))]
    future_slow = [replace(s.slow[-1], end=T + H4, h=D(900), c=D(800))]
    extended = evaluate(s.symbol, s.fast + future, s.slow + future_slow, len(s.fast) - 5, s.tick)
    assert confirmed == extended


def test_freeze_plan_across_polls(tmp_path):
    with closing(open_store(tmp_path)) as db:
        raw = fixture()
        raw["15m"].pop()
        raw["15m"].insert(0, row(raw["15m"][0][0], M15, 110, 114, 109, 111))
        raw["cutoff"] -= M15
        prior = record(db, Batch(cutoff=raw["cutoff"], inputs={"BTCUSDT": raw}))
        assert prior["preview_ids"] == []
        changed = fixture(D(".618"))
        summary = record(db, Batch(cutoff=changed["cutoff"], inputs={"BTCUSDT": changed}))
        assert summary["issues"]["BTCUSDT"] == "plan_revision"
        assert replay(db)["previews"] == 0


def test_archive_challenger_is_independent_and_has_no_public_output():
    from cci_v3.daily_break import trace

    s = Snapshot.parse(fixture())
    past = s.fast[:-5]
    recent = [
        Bar(T + i*M15, D(o), D(h), D(low), D(c), D(20))
        for i, (o, h, low, c) in enumerate([
            (126, 131, 125, 130), (128, 130, 126, 129),
            (129, 131, 128, 130), (130, 132, 129, 131),
        ], 1)
    ]
    reason, paper = trace(past + recent, s.slow, len(past), s.tick)
    assert reason == "paper_confirmed"
    assert paper.rr >= 3 and paper.entry == 127
    assert telegram_preview(paper, paper.at) is None
    assert trace(past + recent[:2], s.slow, len(past), s.tick)[0] == "right_censored"
    assert trace(past + recent, s.slow, len(past) + 1, s.tick)[0] == "already_broken"
    assert simulate(paper, []).status == "right_censored"


def test_research_handles_missing_coverage_and_no_trades(monkeypatch, tmp_path):
    from cci_v3 import research
    series = [Bar(T + i * M15, D(1), D(1), D(1), D(1), D(2)) for i in range(1, 42 * 96 + 1)]
    monkeypatch.setattr(research, "archive", lambda *args: (series, "fixture"))
    with pytest.raises(DataIssue, match="insufficient_warmup"):
        research.study(tmp_path, "BTCUSDT", ["fixture"], T, T + DAY, D(".1"))
    for other in (False, True):
        data = research.study(tmp_path, "BTCUSDT", ["fixture"], T + 40 * DAY, T + 41 * DAY,
                              D(".1"), daily_break=other)
        assert data["anchors"] == 96
        assert data["confirmed"] == data["closed"] == 0
        assert data["net_expectancy_R"] is data["mean_R_before_funding"] is None


def test_unknown_clock_and_empty_universe_are_not_success():
    handler = httpx.MockTransport(lambda req: httpx.Response(200, json={"serverTime": T}))
    batch = asyncio.run(acquire(["BTCUSDT"], transport=handler, clock=lambda: T + M15))
    assert batch.errors == {"BTCUSDT": "clock_unverified"}
    with pytest.raises(DataIssue):
        asyncio.run(acquire([], transport=handler))


def test_wins_require_a_later_candle_after_the_entry():
    signal = anchor(fixture())
    e = signal.plan.entry
    first = Bar(signal.at + M15, e+2, e+3, e+1, e+2, D(1))
    touch = replace(first, end=signal.at + 2*M15, l=e)
    target = replace(first, end=signal.at + 3*M15, h=signal.plan.target)
    assert simulate(signal, [first, replace(touch, h=target.h)]).status == "entry_target_order_unknown"
    assert simulate(signal, [first, touch, target]).r_before_funding == signal.plan.rr
