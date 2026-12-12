# CCI V3 • shadow research

This independent Python 3.11+ package uses the project's installed HTTPX dependency. Its only network client reads public Binance USD-M data. It has no V2 imports, listener, exchange credentials, order API, Telegram transport or background loop. A Telegram preview is text in a private local ledger. All experiments are unapproved for public use.

## Run once

From the repository root in an isolated development environment, with the normal manual-only settings in place, run the commands below.

~~~powershell
python -m cci_v3 scan BTCUSDT ETHUSDT --store research_runs/v3
python -m cci_v3 replay --store research_runs/v3
python -m cci_v3 previews --store research_runs/v3
python -m pytest tests/test_cci_v3.py
~~~

Supply 1–100 distinct, active, ASCII USDT perpetual symbols. The scan records one immutable evidence packet per symbol, strategy version and fully closed quarter-hour. Repeating an unchanged close yields NO_NEW_CLOSE. A different payload at the same close, an older cutoff, a conflicting pending plan or a second confirmation of a previewed sweep is flagged. Operational failures and per-symbol issues appear in the receipt. Partial or failed runs return a nonzero exit code. Counts in event_reasons include active older anchors and may exceed the number of symbols.

The fixed file cci-v3-shadow-v1.sqlite3 lives under the chosen directory. The store rejects foreign application IDs. Use a fresh directory reserved for V3. It retains compressed source rows, instrument data, cutoff, receipt times, hashes, decisions, previews and HTTP timing summaries. Replay runs offline and compares every stored decision and preview against fresh computation. Matching fingerprints check internal consistency only. The ledger grows with new closes and has no retention job. Keep the scope bounded. No backfill or public catch-up runs on restart.

## Evidence contract

- One server-time cutoff, 15 s maximum local skew, four workers, 12 s per HTTP operation and 240 s per batch. A provider 418/429 halts further requests in the batch. Respect Retry-After before a later manual retry. A crossed 15m boundary discards the batch.
- 128 consecutive 15m and 252 consecutive 4h closed bars. Check time alignment, continuity, finite prices, OHLCV invariants, the last expected close, contract identity, tick size and overlap of complete 4h OHLC with 15m aggregates. Derive only complete UTC 12h and 1d groups from 4h bars.
- A missing input produces a data issue. A successful evaluation can reject every anchor. Live emissions are limited to events at the current cutoff. The rules have a finite horizon and recompute from closed data. Decisions do not depend on poll frequency.
- No trading account parameters, derivatives context, CMC or unverified enrichment enter qualification. There is no automatic production migration. Rollback consists of ceasing use of this package, leaving V2 unchanged.

## Frozen first hypothesis

Both directions use a common oriented price axis. A sweep must reclaim a confirmed pivot, reach 0.35 times the prior 14-bar mean true range, show at least 1.5 times the previous 20-bar average volume and have an intact opposite pivot. Pivots require two closed bars on each side. The first directional close beyond the opposite pivot must occur within eight bars. The shift candle must set the impulse extreme.

Use the first intersecting 0.618, 0.750 or 0.786 level in a qualifying OB or FVG. The raw and rounded values must stay inside the zone. Rounding error is capped at half a tick and one basis point of the impulse. Require a directional 4h break and 12h alignment. Freeze the nearest untouched higher-timeframe swing beyond displacement. The protective stop extends 0.1 ATR beyond the sweep, rounded outward. Minimum RR is 3 after a modeled round trip of 12 basis points. A qualifying plan stays STALKING until an actual high/low intersection on a later bar. A lost sweep, invalidating close, breached stop or prior target hit can disqualify a setup. Three consecutive distinct supportive closes including a possible contact-bar close and a final regime check are needed for CONFIRMED. Expiry is 24 execution bars from the sweep. The later order of intrabar events is unknown.

## Reproduce archive experiments

Use verified monthly [Binance public archives](https://github.com/binance/binance-public-data) with the matching .CHECKSUM sidecars. Place the original SYMBOL-15m-YYYY-MM.zip and .zip.CHECKSUM files directly in the archive directory. Supply continuous UTC months with at least 40 days of warm-up before the start. Calendar dates specify inclusive start and exclusive end for anchor opens. The required tick proxy is a sensitivity assumption. Use a measured instrument price step and label its observation date separately.

~~~powershell
python -m cci_v3 study BTCUSDT --archives research_runs/archives --months 2026-01 2026-02 2026-03 --start 2026-03-01 --end 2026-04-01 --tick-proxy 0.10
python -m cci_v3 study BTCUSDT --archives research_runs/archives --months 2026-01 2026-02 2026-03 --start 2026-03-01 --end 2026-04-01 --tick-proxy 0.10 --daily-break
~~~

The example price step is illustrative. The default experiment uses the live sweep evaluator with 4h bars derived from the verified 15m series. The separate daily-break experiment evaluates the first body break of each previous UTC day extreme with volume, the 4h and 12h regime, a fresh retest within eight bars, directional reclaim, three closes on the accepted side, follow-through and the same cost and RR floor. It produces research observations only and has no path to a preview.

Wait a complete bar after confirmation. A price move through the limit or target during latency invalidates the simulated opportunity. Require a new intersection within eight bars. Give a same-bar stop priority, treat ambiguous same-bar entry and target as unknown and close open positions after 96 further bars if sufficient history exists. Distinguish censored observations from closed results. R divides modeled P&L after the round-trip cost by the stop distance plus this cost. Funding, exchange fills and post-funding expectancy remain unknown in the archive CLI. This is a feasibility study. Independent validation, cost and funding evidence and a separate release decision would be needed for any public use.
