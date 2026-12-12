"""Bounded public USD-M client. A scan owns and closes exactly one connection pool."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field

import httpx

from .market import DataIssue, FAST_COUNT, H4, M15, SLOW_COUNT, Snapshot, symbol_code, tick_for

BASE = "https://fapi.binance.com"
MAX_SYMBOLS = 100
MAX_SKEW_MS = 15_000


@dataclass
class Batch:
    cutoff: int | None = None
    clock_ms: int | None = None
    metadata_ms: int | None = None
    inputs: dict[str, dict] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    timings: list[dict] = field(default_factory=list)


class Feed:
    def __init__(self, http: httpx.AsyncClient, batch: Batch, timeout: float):
        self.http = http
        self.batch = batch
        self.timeout = timeout
        self.limited = False

    async def get(self, endpoint: str, **params):
        if self.limited:
            raise DataIssue("provider_cooldown")
        started = time.monotonic()
        entry = {"path": endpoint, **params}
        try:
            async with asyncio.timeout(self.timeout):
                async with self.http.stream("GET", "/fapi/v1/" + endpoint, params=params) as response:
                    entry["status"] = response.status_code
                    if "Retry-After" in response.headers:
                        entry["retry_after"] = response.headers["Retry-After"]
                    if response.status_code in (418, 429):
                        self.limited = True
                        raise DataIssue("provider_cooldown")
                    if response.status_code != 200:
                        raise DataIssue(f"http_{response.status_code}")
                    data = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        if len(data) + len(chunk) > 8_000_000:
                            raise DataIssue("oversize")
                        data.extend(chunk)
                    return json.loads(data)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise DataIssue(f"{endpoint}:{type(exc).__name__}") from exc
        except httpx.HTTPError as exc:
            raise DataIssue(f"{endpoint}:transport") from exc
        except DataIssue:
            raise
        except ValueError as exc:
            raise DataIssue(f"{endpoint}:bad_json") from exc
        finally:
            entry["http_ms"] = round((time.monotonic() - started) * 1000, 1)
            self.batch.timings.append(entry)


def now_ms() -> int:
    return time.time_ns() // 1_000_000


async def acquire(symbols: list[str], *, transport=None, clock=now_ms, timeout: float = 12.0,
                  budget: float = 240.0) -> Batch:
    if not 1 <= len(symbols) <= MAX_SYMBOLS or len(set(symbols)) != len(symbols):
        raise DataIssue("invalid_universe")
    for s in symbols:
        symbol_code(s)
    batch = Batch()
    remaining = iter(symbols)
    queued = time.monotonic()
    async with httpx.AsyncClient(base_url=BASE, transport=transport, timeout=timeout,
                                 limits=httpx.Limits(max_connections=4)) as http:
        feed = Feed(http, batch, timeout)
        try:
            async with asyncio.timeout(budget):
                time_data = await feed.get("time")
                stamp = time_data.get("serverTime") if isinstance(time_data, dict) else None
                if type(stamp) is not int or stamp <= 0 or abs(stamp - clock()) > MAX_SKEW_MS:
                    raise DataIssue("clock_unverified")
                batch.clock_ms = stamp
                cutoff = batch.cutoff = stamp // M15 * M15
                info = await feed.get("exchangeInfo")
                batch.metadata_ms = clock()
                if not isinstance(info, dict) or not isinstance(info.get("symbols"), list):
                    raise DataIssue("bad_metadata")
                contracts = {}
                for item in info["symbols"]:
                    if not isinstance(item, dict) or not isinstance(item.get("symbol"), str):
                        raise DataIssue("bad_contract")
                    if item["symbol"] in contracts:
                        raise DataIssue("ambiguous_contract")
                    contracts[item["symbol"]] = item

                async def worker():
                    for symbol in remaining:
                        if feed.limited:
                            batch.errors[symbol] = "provider_cooldown"
                            continue
                        raw = {"symbol": symbol, "cutoff": cutoff, "contract": contracts.get(symbol),
                               "queue_ms": round((time.monotonic() - queued) * 1000, 1),
                               "market_ms": stamp, "metadata_ms": batch.metadata_ms}
                        try:
                            tick_for(raw["contract"], symbol)
                            for frame, step, count in (("15m", M15, FAST_COUNT), ("4h", H4, SLOW_COUNT)):
                                raw[frame] = await feed.get("klines", symbol=symbol, interval=frame,
                                                            limit=count, endTime=cutoff // step * step - 1)
                                raw[frame + "_received_ms"] = clock()
                            Snapshot.parse(raw)
                            batch.inputs[symbol] = raw
                        except DataIssue as exc:
                            batch.errors[symbol] = str(exc)

                async with asyncio.TaskGroup() as group:
                    for _ in range(min(4, len(symbols))):
                        group.create_task(worker())
        except (DataIssue, TimeoutError) as exc:
            reason = "batch_timeout" if isinstance(exc, TimeoutError) else str(exc)
            for s in symbols:
                if s not in batch.inputs:
                    batch.errors.setdefault(s, reason)
    if batch.cutoff and clock() >= batch.cutoff + M15:
        for s in batch.inputs:
            batch.errors[s] = "crossed_close"
        batch.inputs.clear()
    return batch
