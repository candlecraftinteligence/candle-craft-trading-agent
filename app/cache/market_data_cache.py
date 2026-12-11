from __future__ import annotations

import hashlib
import asyncio
import copy
import importlib
import inspect
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from app.data.derivatives_source_evidence import (
    REASON_ADAPTER_WITHOUT_EVIDENCE,
    REASON_EVIDENCE_REPRESENTATION_FAILED,
    DerivativesEvidenceBatch,
    MetricEvidenceDelivery,
    apply_cache_delivery,
    represent_delivery,
    sample_capture_clock,
    unavailable_batch,
)
from app.data.candle_batch_evidence import (
    CACHE_KIND_EXPIRY_REFETCH,
    CACHE_KIND_HIT,
    CACHE_KIND_MISS,
    CACHE_KIND_NOT_APPLICABLE,
    LIMIT_FILE_CACHE_ACQUISITION,
    LIMIT_UNINSTRUMENTED_INSERT,
    CandleBatchDelivery,
    default_capture_clock,
    fetch_klines_with_delivery,
    new_capture_occurrence_token,
    observe_cache_delivery,
    unavailable_delivery,
)
from app.data.candle_request_timing import mark_candle_request_phase
from app.data.exchange_clients import BaseExchangeClient

T = TypeVar("T")

CACHE_FILE_VERSION = 1
CACHE_TYPE_FIELD = "__cache_type__"


@dataclass(frozen=True)
class LocalCacheFetchResult:
    value: Any
    delivery_kind: str
    bookkeeping_created_at: float | None
    expires_at: float | None
    retained_upstream: Any | None
    file_loaded_entry: bool


@dataclass
class _PendingFetch:
    task: asyncio.Task[LocalCacheFetchResult]
    waiters: int = 0

DEFAULT_TTLS_SECONDS: dict[str, int] = {
    "candles": 60,
    "ticker": 15,
    "funding": 60,
    "funding_history": 60,
    "open_interest": 30,
    "open_interest_history": 30,
    "long_short_ratio": 60,
    "instrument": 300,
}

CANDLE_PERIOD_SECONDS = {"15m": 900, "4h": 14400, "12h": 43200, "1d": 86400}


def closed_higher_timeframe_ttl_seconds(interval: str, now: float) -> float | None:
    period = CANDLE_PERIOD_SECONDS.get(interval.strip().lower())
    return period - (now % period) if period else None


class MarketDataCache:
    """Cache successful public market-data responses for one scanner run.

    The cache intentionally stores only data returned through public market-data
    methods. It never stores exceptions, private/account data, orders, transfers,
    or any credential-bearing payloads.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        ttl_seconds: int | None = None,
        file_path: Path | str | None = None,
        now: Callable[[], float] | None = None,
        max_entries: int = 2048,
        max_file_bytes: int = 64*1024*1024,
    ) -> None:
        self.enabled = enabled
        self.ttl_seconds = ttl_seconds
        self.file_path = Path(file_path) if file_path is not None else None
        self._now = now or time.time
        if max_entries < 1 or max_file_bytes < 1024:
            raise ValueError("invalid market-cache budget")
        self.max_entries, self.max_file_bytes = max_entries, max_file_bytes
        self._inflight: dict[str, _PendingFetch] = {}
        self._entries: dict[str, dict[str, Any]] = {}
        self._capture_by_entry_id: dict[int, Any] = {}
        self._file_loaded_entry_ids: set[int] = set()
        self.hits = 0
        self.misses = 0
        self.expired = 0
        self.writes = 0
        self.errors = 0
        if self.enabled and self.file_path is not None:
            self._load_file()

    @property
    def file_cache_enabled(self) -> bool:
        return self.file_path is not None and self.enabled

    def stats(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "file_cache_enabled": self.file_cache_enabled,
            "file_path": str(self.file_path) if self.file_path is not None else None,
            "hits": self.hits,
            "misses": self.misses,
            "expired": self.expired,
            "writes": self.writes,
            "errors": self.errors,
            "entries": len(self._entries),
        }

    async def get_or_fetch(
        self,
        *,
        data_type: str,
        key_parts: Mapping[str, Any],
        fetch: Callable[[], Awaitable[T]],
        ttl_seconds: float | Callable[[Any, float], float] | None = None,
    ) -> T:
        recorded = await self.get_or_fetch_with_local_delivery(
            data_type=data_type,
            key_parts=key_parts,
            fetch=fetch,
            ttl_seconds=ttl_seconds,
        )
        return recorded.value

    async def get_or_fetch_with_local_delivery(
        self,
        *,
        data_type: str,
        key_parts: Mapping[str, Any],
        fetch: Callable[[], Awaitable[T]],
        bind_upstream: Callable[[], Any] | None = None,
        ttl_seconds: float | Callable[[Any, float], float] | None = None,
    ) -> LocalCacheFetchResult:
        kwargs = dict(data_type=data_type, key_parts=key_parts, fetch=fetch,
                      bind_upstream=bind_upstream, ttl_seconds=ttl_seconds)
        if not self.enabled:
            return await self._fetch_with_local_delivery(**kwargs)
        key = self.cache_key(data_type=data_type, key_parts=key_parts)
        existing = self._entries.get(key)
        if existing is not None and float(existing.get("expires_at", 0)) > self._now():
            return await self._fetch_with_local_delivery(**kwargs)
        pending = self._inflight.get(key)
        # A retry may arrive while the abandoned transport releases its slot.
        # Keep it within the inflight budget until cleanup finishes.
        while pending is not None and pending.waiters == 0 and pending.task.cancelling():
            mark_candle_request_phase("shared_cache_wait")
            await asyncio.shield(asyncio.gather(pending.task, return_exceptions=True))
            pending = self._inflight.get(key)

        joined = pending is not None
        if pending is None:
            if len(self._inflight) >= 128:
                raise RuntimeError("market-data inflight budget exhausted")
            task = asyncio.create_task(self._fetch_with_local_delivery(**kwargs))
            self._inflight[key] = pending = _PendingFetch(task)

            def done(completed):
                if self._inflight.get(key) is pending:
                    self._inflight.pop(key)
                if not completed.cancelled():
                    completed.exception()

            task.add_done_callback(done)
        else:
            mark_candle_request_phase("shared_cache_wait")

        pending.waiters += 1
        try:
            result = await asyncio.shield(pending.task)
        finally:
            pending.waiters -= 1
            if pending.waiters == 0 and not pending.task.done() and not pending.task.cancelling():
                pending.task.cancel()
        if joined:
            self.hits += 1
            return replace(result, value=copy.deepcopy(result.value), delivery_kind=CACHE_KIND_HIT)
        return result

    async def aclose(self) -> None:
        tasks = tuple(pending.task for pending in self._inflight.values())
        for task in tasks:
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _fetch_with_local_delivery(self, *, data_type, key_parts, fetch,
                                         bind_upstream=None, ttl_seconds=None) -> LocalCacheFetchResult:
        if not self.enabled:
            value = await fetch()
            upstream = bind_upstream() if bind_upstream is not None else None
            return LocalCacheFetchResult(
                value=value,
                delivery_kind=CACHE_KIND_NOT_APPLICABLE,
                bookkeeping_created_at=None,
                expires_at=None,
                retained_upstream=upstream,
                file_loaded_entry=False,
            )

        cache_key = self.cache_key(data_type=data_type, key_parts=key_parts)
        now = self._now()
        entry = self._entries.get(cache_key)
        if entry is not None:
            expires_at = float(entry.get("expires_at", 0))
            if expires_at > now:
                self.hits += 1
                value = _deserialize_value(entry.get("value"))
                created_at = entry.get("created_at")
                return LocalCacheFetchResult(
                    value=value,
                    delivery_kind=CACHE_KIND_HIT,
                    bookkeeping_created_at=float(created_at) if created_at is not None else None,
                    expires_at=expires_at,
                    retained_upstream=self._capture_by_entry_id.get(id(entry)),
                    file_loaded_entry=id(entry) in self._file_loaded_entry_ids,
                )

            self.expired += 1
            self._forget_entry_capture(entry)
            self._entries.pop(cache_key, None)
            delivery_kind = CACHE_KIND_EXPIRY_REFETCH
        else:
            delivery_kind = CACHE_KIND_MISS

        self.misses += 1
        value = await fetch()
        previous = self._entries.get(cache_key)
        self._forget_entry_capture(previous)
        fetched_at = self._now()
        new_entry = {
            "version": CACHE_FILE_VERSION,
            "data_type": data_type,
            "key": _json_safe_key(dict(key_parts)),
            "created_at": now,
            "expires_at": fetched_at + (ttl_seconds(value, fetched_at) if callable(ttl_seconds)
                                          else ttl_seconds if ttl_seconds is not None else self._ttl_for(data_type)),
            "value": _serialize_value(value),
        }
        self._entries[cache_key] = new_entry
        while len(self._entries) > self.max_entries:
            oldest_key = next(iter(self._entries))
            self._forget_entry_capture(self._entries.pop(oldest_key))
        upstream = bind_upstream() if bind_upstream is not None else None
        if upstream is not None:
            self._capture_by_entry_id[id(new_entry)] = upstream
        self.writes += 1
        if self.file_path is not None:
            self._write_file()
        return LocalCacheFetchResult(
            value=value,
            delivery_kind=delivery_kind,
            bookkeeping_created_at=now,
            expires_at=float(new_entry["expires_at"]),
            retained_upstream=upstream,
            file_loaded_entry=False,
        )

    def _forget_entry_capture(self, entry: Mapping[str, Any] | None) -> None:
        if entry is None:
            return
        entry_id = id(entry)
        self._capture_by_entry_id.pop(entry_id, None)
        self._file_loaded_entry_ids.discard(entry_id)

    def capture_association_size(self) -> int:
        return len(self._capture_by_entry_id)

    def cache_key(self, *, data_type: str, key_parts: Mapping[str, Any]) -> str:
        payload = {
            "data_type": data_type,
            "key": _json_safe_key(dict(key_parts)),
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _ttl_for(self, data_type: str) -> int:
        if self.ttl_seconds is not None:
            return max(int(self.ttl_seconds), 0)
        return DEFAULT_TTLS_SECONDS.get(data_type, 60)

    def _load_file(self) -> None:
        if self.file_path is None or not self.file_path.exists():
            return
        try:
            if self.file_path.stat().st_size > self.max_file_bytes:
                self.errors += 1
                return
            payload = json.loads(self.file_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.errors += 1
            return
        if not isinstance(payload, Mapping) or payload.get("version") != CACHE_FILE_VERSION:
            self.errors += 1
            return
        entries = payload.get("entries")
        if not isinstance(entries, Mapping):
            self.errors += 1
            return
        loaded_entries: dict[str, dict[str, Any]] = {}
        for key, value in entries.items():
            if not _is_valid_cache_entry_envelope(value):
                self.errors += 1
                continue
            loaded_entries[str(key)] = dict(value)
        self._entries = dict(list(loaded_entries.items())[-self.max_entries:])
        self._capture_by_entry_id = {}
        self._file_loaded_entry_ids = {id(entry) for entry in self._entries.values()}

    def _write_file(self) -> None:
        if self.file_path is None:
            return
        try:
            body = json.dumps({"version": CACHE_FILE_VERSION, "entries": self._entries},
                              indent=2, ensure_ascii=False)
            if len(body.encode("utf-8")) > self.max_file_bytes:
                self.errors += 1
                return
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = self.file_path.with_suffix(f"{self.file_path.suffix}.tmp")
            temp_path.write_text(body, encoding="utf-8")
            temp_path.replace(self.file_path)
        except OSError:
            self.errors += 1


class CachedMarketDataClient(BaseExchangeClient):
    """Read-only public market-data cache wrapper."""

    _cci_klines_delivery_capture = True

    def __init__(self, client: BaseExchangeClient, cache: MarketDataCache) -> None:
        self.client = client
        self.cache = cache
        self.exchange_name = _exchange_name(client)

    def _closed_candle_ttl(self, interval: str):
        def ttl(value, now):
            from app.data.candle_integrity import normalize_utc_timestamp
            remaining = closed_higher_timeframe_ttl_seconds(interval, now)
            if remaining is None:
                return self.cache._ttl_for("candles")
            period = CANDLE_PERIOD_SECONDS[interval.lower()]
            expected_open = (now // period)*period-period
            try:
                present = any(normalize_utc_timestamp(
                    candle.get("timestamp") if isinstance(candle, Mapping) else candle.timestamp
                ).timestamp() == expected_open for candle in value)
            except (TypeError, ValueError, AttributeError):
                present = False
            # Never pin a delayed/missing latest close until tomorrow's boundary.
            cap = self.cache.ttl_seconds if self.cache.ttl_seconds is not None else remaining
            return max(0, min(remaining, cap)) if present else min(1, self.cache._ttl_for("candles"))
        return ttl

    async def get_klines(self, symbol: str, interval: str, limit: int) -> Any:
        normalized_symbol = symbol.upper()
        normalized_interval = interval.strip()
        return await self.cache.get_or_fetch(
            data_type="candles",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_klines",
                "interval": normalized_interval,
                "limit": limit,
                "params": {},
            },
            fetch=lambda: self.client.get_klines(normalized_symbol, interval, limit),
            ttl_seconds=self._closed_candle_ttl(normalized_interval),
        )

    async def get_klines_with_delivery(
        self,
        symbol: str,
        interval: str,
        limit: int,
        *,
        capture_clock: Callable[[], datetime] | None = None,
        occurrence_factory: Callable[[], str] | None = None,
    ) -> CandleBatchDelivery:
        clock = capture_clock or default_capture_clock
        tokens = occurrence_factory or new_capture_occurrence_token
        normalized_symbol = symbol.upper()
        normalized_interval = interval.strip()
        upstream_box: list[CandleBatchDelivery] = []

        async def fetch() -> Any:
            delivery = await fetch_klines_with_delivery(
                self.client,
                normalized_symbol,
                interval,
                limit,
                capture_clock=clock,
                occurrence_factory=tokens,
            )
            upstream_box.append(delivery)
            return list(delivery.returned_sequence)

        recorded = await self.cache.get_or_fetch_with_local_delivery(
            data_type="candles",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_klines",
                "interval": normalized_interval,
                "limit": limit,
                "params": {},
            },
            fetch=fetch,
            bind_upstream=lambda: upstream_box[-1] if upstream_box else None,
            ttl_seconds=self._closed_candle_ttl(normalized_interval),
        )
        candles = recorded.value
        if not isinstance(candles, Sequence) or isinstance(candles, (str, bytes)):
            sequence: list[Any] = []
        else:
            sequence = list(candles)
        upstream = recorded.retained_upstream if isinstance(recorded.retained_upstream, CandleBatchDelivery) else None
        upstream_reason = None
        if recorded.delivery_kind == CACHE_KIND_HIT and upstream is None:
            upstream_reason = (
                LIMIT_FILE_CACHE_ACQUISITION if recorded.file_loaded_entry else LIMIT_UNINSTRUMENTED_INSERT
            )
        try:
            return observe_cache_delivery(
                sequence,
                delivery_kind=recorded.delivery_kind,
                capture_clock=clock,
                occurrence_factory=tokens,
                cache_bookkeeping_created_at=recorded.bookkeeping_created_at,
                cache_expires_at=recorded.expires_at,
                cache_enabled=self.cache.enabled,
                upstream=upstream,
                upstream_unavailable_reason=upstream_reason,
                symbol=normalized_symbol,
                interval=normalized_interval,
                limit=limit,
            )
        except Exception:
            return unavailable_delivery(
                sequence,
                reason="capture_representation_failed",
                capture_clock=clock,
                occurrence_factory=tokens,
            )

    async def get_ticker(self, symbol: str) -> Any:
        normalized_symbol = symbol.upper()
        return await self.cache.get_or_fetch(
            data_type="ticker",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_ticker",
                "interval": None,
                "limit": None,
                "params": {},
            },
            fetch=lambda: self.client.get_ticker(normalized_symbol),
        )

    async def get_funding_rate(self, symbol: str) -> Any:
        normalized_symbol = symbol.upper()
        return await self.cache.get_or_fetch(
            data_type="funding",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_funding_rate",
                "interval": None,
                "limit": 1,
                "params": {},
            },
            fetch=lambda: self.client.get_funding_rate(normalized_symbol),
        )

    async def get_funding_rate_history(self, symbol: str, limit: int = 100) -> Any:
        normalized_symbol = symbol.upper()
        return await self.cache.get_or_fetch(
            data_type="funding_history",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_funding_rate_history",
                "interval": None,
                "limit": limit,
                "params": {},
            },
            fetch=lambda: _call_public_method(
                self.client,
                "get_funding_rate_history",
                normalized_symbol,
                {"limit": limit},
            ),
        )

    async def get_open_interest(self, symbol: str) -> Any:
        normalized_symbol = symbol.upper()
        return await self.cache.get_or_fetch(
            data_type="open_interest",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_open_interest",
                "interval": None,
                "limit": None,
                "params": {},
            },
            fetch=lambda: self.client.get_open_interest(normalized_symbol),
        )

    async def get_open_interest_history(self, symbol: str, limit: int = 30, period: str | None = None) -> Any:
        normalized_symbol = symbol.upper()
        default_period = _default_parameter(self.client, "get_open_interest_history", "period")
        effective_period = period if period is not None else default_period
        if effective_period is None:
            effective_period = getattr(self.client, "open_interest_interval", None)

        async def fetch() -> Any:
            params: dict[str, Any] = {"limit": limit}
            if period is not None:
                params["period"] = period
            return await _call_public_method(
                self.client,
                "get_open_interest_history",
                normalized_symbol,
                params,
            )

        return await self.cache.get_or_fetch(
            data_type="open_interest_history",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_open_interest_history",
                "interval": effective_period,
                "limit": limit,
                "params": {"period": effective_period},
            },
            fetch=fetch,
        )

    async def get_long_short_ratio(self, symbol: str, limit: int = 1, period: str | None = None) -> Any:
        normalized_symbol = symbol.upper()
        default_period = _default_parameter(self.client, "get_long_short_ratio", "period")
        effective_period = period if period is not None else default_period

        async def fetch() -> Any:
            params: dict[str, Any] = {"limit": limit}
            if period is not None:
                params["period"] = period
            return await _call_public_method(
                self.client,
                "get_long_short_ratio",
                normalized_symbol,
                params,
            )

        return await self.cache.get_or_fetch(
            data_type="long_short_ratio",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_long_short_ratio",
                "interval": effective_period,
                "limit": limit,
                "params": {"period": effective_period},
            },
            fetch=fetch,
        )

    async def get_funding_rate_with_evidence(self, symbol: str, *, capture_clock: Callable[[], datetime] | None = None) -> MetricEvidenceDelivery:
        normalized_symbol = symbol.upper()
        return await self._cached_metric_evidence(
            data_type="funding",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_funding_rate",
                "interval": None,
                "limit": 1,
                "params": {},
            },
            metric="funding",
            endpoint="get_funding_rate",
            capture_clock=capture_clock,
            fetch=lambda: _call_evidence_or_legacy(
                self.client,
                "get_funding_rate_with_evidence",
                "get_funding_rate",
                normalized_symbol,
                {},
                capture_clock=capture_clock,
                metric="funding",
                endpoint="get_funding_rate",
            ),
        )

    async def get_funding_rate_history_with_evidence(
        self,
        symbol: str,
        limit: int = 100,
        *,
        capture_clock: Callable[[], datetime] | None = None,
    ) -> MetricEvidenceDelivery:
        normalized_symbol = symbol.upper()
        return await self._cached_metric_evidence(
            data_type="funding_history",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_funding_rate_history",
                "interval": None,
                "limit": limit,
                "params": {},
            },
            metric="funding",
            endpoint="get_funding_rate_history",
            capture_clock=capture_clock,
            fetch=lambda: _call_evidence_or_legacy(
                self.client,
                "get_funding_rate_history_with_evidence",
                "get_funding_rate_history",
                normalized_symbol,
                {"limit": limit},
                capture_clock=capture_clock,
                metric="funding",
                endpoint="get_funding_rate_history",
            ),
        )

    async def get_open_interest_with_evidence(self, symbol: str, *, capture_clock: Callable[[], datetime] | None = None) -> MetricEvidenceDelivery:
        normalized_symbol = symbol.upper()
        return await self._cached_metric_evidence(
            data_type="open_interest",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_open_interest",
                "interval": None,
                "limit": None,
                "params": {},
            },
            metric="open_interest",
            endpoint="get_open_interest",
            capture_clock=capture_clock,
            fetch=lambda: _call_evidence_or_legacy(
                self.client,
                "get_open_interest_with_evidence",
                "get_open_interest",
                normalized_symbol,
                {},
                capture_clock=capture_clock,
                metric="open_interest",
                endpoint="get_open_interest",
            ),
        )

    async def get_open_interest_history_with_evidence(
        self,
        symbol: str,
        limit: int = 30,
        period: str | None = None,
        *,
        capture_clock: Callable[[], datetime] | None = None,
    ) -> MetricEvidenceDelivery:
        normalized_symbol = symbol.upper()
        default_period = _default_parameter(self.client, "get_open_interest_history", "period")
        effective_period = period if period is not None else default_period
        if effective_period is None:
            effective_period = getattr(self.client, "open_interest_interval", None)
        params: dict[str, Any] = {"limit": limit}
        if period is not None:
            params["period"] = period
        return await self._cached_metric_evidence(
            data_type="open_interest_history",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_open_interest_history",
                "interval": effective_period,
                "limit": limit,
                "params": {"period": effective_period},
            },
            metric="open_interest",
            endpoint="get_open_interest_history",
            capture_clock=capture_clock,
            fetch=lambda: _call_evidence_or_legacy(
                self.client,
                "get_open_interest_history_with_evidence",
                "get_open_interest_history",
                normalized_symbol,
                params,
                capture_clock=capture_clock,
                metric="open_interest",
                endpoint="get_open_interest_history",
            ),
        )

    async def get_long_short_ratio_with_evidence(
        self,
        symbol: str,
        limit: int = 1,
        period: str | None = None,
        *,
        capture_clock: Callable[[], datetime] | None = None,
    ) -> MetricEvidenceDelivery:
        normalized_symbol = symbol.upper()
        default_period = _default_parameter(self.client, "get_long_short_ratio", "period")
        effective_period = period if period is not None else default_period
        params: dict[str, Any] = {"limit": limit}
        if period is not None:
            params["period"] = period
        return await self._cached_metric_evidence(
            data_type="long_short_ratio",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_long_short_ratio",
                "interval": effective_period,
                "limit": limit,
                "params": {"period": effective_period},
            },
            metric="account_ratio",
            endpoint="get_long_short_ratio",
            capture_clock=capture_clock,
            fetch=lambda: _call_evidence_or_legacy(
                self.client,
                "get_long_short_ratio_with_evidence",
                "get_long_short_ratio",
                normalized_symbol,
                params,
                capture_clock=capture_clock,
                metric="account_ratio",
                endpoint="get_long_short_ratio",
            ),
        )

    async def get_price_precision(self, symbol: str) -> Any:
        # Keep the acquisition timestamp on the immutable object. Do not turn
        # a disk cache record without provenance into verified precision.
        from app.data.instrument_precision import InstrumentPrecision
        method = getattr(self.client, "get_price_precision", None)
        if not callable(method):
            return None
        cache = getattr(self, "_price_precision_cache", {})
        value = cache.get(symbol)
        if isinstance(value, InstrumentPrecision) and value.verified_for(self.exchange_name, symbol, datetime.now(UTC)):
            return value
        value = await method(symbol)
        if isinstance(value, InstrumentPrecision):
            cache[symbol] = value
            self._price_precision_cache = cache
        return value

    async def get_instrument_metadata(self, symbol: str, *, capture_clock: Callable[[], datetime] | None = None) -> Any:
        from app.data.derivatives_instrument import InstrumentMetadata, unverified_instrument

        normalized_symbol = symbol.upper()
        method = getattr(self.client, "get_instrument_metadata", None)
        if not callable(method):
            return unverified_instrument(
                exchange=self.exchange_name,
                requested_symbol=normalized_symbol,
                source_endpoint="get_instrument_metadata",
                reason=REASON_ADAPTER_WITHOUT_EVIDENCE,
            )
        box: list[InstrumentMetadata] = []

        async def fetch() -> dict[str, str]:
            metadata = await method(normalized_symbol, capture_clock=capture_clock)
            if isinstance(metadata, InstrumentMetadata):
                box.append(metadata)
            return {"source": "instrument_metadata", "symbol": normalized_symbol}

        recorded = await self.cache.get_or_fetch_with_local_delivery(
            data_type="instrument",
            key_parts={
                "exchange": self.exchange_name,
                "symbol": normalized_symbol,
                "endpoint": "get_instrument_metadata",
                "interval": None,
                "limit": None,
                "params": {},
            },
            fetch=fetch,
            bind_upstream=lambda: box[-1] if box else None,
        )
        if isinstance(recorded.retained_upstream, InstrumentMetadata):
            return recorded.retained_upstream
        reason = (
            "legacy_cache_entry_lacks_acquisition_observation"
            if recorded.file_loaded_entry
            else "uninstrumented_cache_entry_lacks_acquisition_observation"
        )
        return unverified_instrument(
            exchange=self.exchange_name,
            requested_symbol=normalized_symbol,
            source_endpoint="get_instrument_metadata",
            reason=reason,
        )

    async def _cached_metric_evidence(
        self,
        *,
        data_type: str,
        key_parts: Mapping[str, Any],
        metric: str,
        endpoint: str,
        capture_clock: Callable[[], datetime] | None,
        fetch: Callable[[], Awaitable[MetricEvidenceDelivery]],
    ) -> MetricEvidenceDelivery:
        box: list[DerivativesEvidenceBatch] = []

        async def fetch_value() -> Any:
            delivery = await fetch()
            box.append(delivery.evidence)
            return delivery.value

        recorded = await self.cache.get_or_fetch_with_local_delivery(
            data_type=data_type,
            key_parts=key_parts,
            fetch=fetch_value,
            bind_upstream=lambda: box[-1] if box else None,
        )
        try:
            try:
                delivered_at = sample_capture_clock(capture_clock)
            except Exception:
                delivered_at = None
            upstream = recorded.retained_upstream if isinstance(recorded.retained_upstream, DerivativesEvidenceBatch) else None
            evidence = apply_cache_delivery(
                upstream,
                delivery_kind=recorded.delivery_kind,
                delivered_at=delivered_at,
                file_rehydrated=recorded.file_loaded_entry,
                legacy_value=recorded.value,
                metric=metric,
                endpoint=endpoint,
            )
        except Exception:
            evidence = unavailable_batch(
                metric=metric,
                endpoint=endpoint,
                reason=REASON_EVIDENCE_REPRESENTATION_FAILED,
            )
        return represent_delivery(recorded.value, evidence)

    async def aclose(self) -> None:
        await self.cache.aclose()
        close = getattr(self.client, "aclose", None)
        if callable(close):
            await close()

    def cache_stats(self) -> dict[str, Any]:
        return self.cache.stats()

    def retry_events(self) -> tuple[dict[str, Any], ...]:
        events = getattr(self.client, "retry_events", None)
        if callable(events):
            return tuple(events())
        return ()


def _exchange_name(client: BaseExchangeClient) -> str:
    value = getattr(client, "exchange_name", None)
    if value:
        return str(value)
    return client.__class__.__name__.lower()


def _default_parameter(client: BaseExchangeClient, method_name: str, parameter_name: str) -> Any | None:
    method = getattr(client, method_name, None)
    if not callable(method):
        return None
    try:
        parameter = inspect.signature(method).parameters.get(parameter_name)
    except (TypeError, ValueError):
        return None
    if parameter is None or parameter.default is inspect.Parameter.empty:
        return None
    return parameter.default


async def _call_evidence_or_legacy(
    client: BaseExchangeClient,
    evidence_method_name: str,
    legacy_method_name: str,
    symbol: str,
    params: Mapping[str, Any],
    *,
    capture_clock: Callable[[], datetime] | None,
    metric: str,
    endpoint: str,
) -> MetricEvidenceDelivery:
    evidence_method = getattr(client, evidence_method_name, None)
    if callable(evidence_method):
        accepted = _accepted_kwargs(evidence_method, params)
        return await evidence_method(symbol, capture_clock=capture_clock, **accepted)
    value = await _call_public_method(client, legacy_method_name, symbol, params)
    return represent_delivery(
        value,
        unavailable_batch(
            metric=metric,
            endpoint=endpoint,
            exchange=str(getattr(client, "exchange_name", "N/A")),
            requested_symbol=symbol,
            reason=REASON_ADAPTER_WITHOUT_EVIDENCE,
        ),
    )


async def _call_public_method(
    client: BaseExchangeClient,
    method_name: str,
    symbol: str,
    params: Mapping[str, Any],
) -> Any:
    method = getattr(client, method_name)
    accepted = _accepted_kwargs(method, params)
    return await method(symbol, **accepted)


def _accepted_kwargs(method: Callable[..., Any], params: Mapping[str, Any]) -> dict[str, Any]:
    try:
        signature = inspect.signature(method)
    except (TypeError, ValueError):
        return dict(params)
    if any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in signature.parameters.values()):
        return dict(params)
    return {
        name: value
        for name, value in params.items()
        if name in signature.parameters
    }


def _json_safe_key(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe_key(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_safe_key(item) for item in value]
    return value


def _serialize_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return {
            CACHE_TYPE_FIELD: "pydantic",
            "class": f"{value.__class__.__module__}:{value.__class__.__qualname__}",
            "data": value.model_dump(mode="json"),
        }
    if isinstance(value, Decimal):
        return {CACHE_TYPE_FIELD: "decimal", "value": str(value)}
    if isinstance(value, tuple):
        return {CACHE_TYPE_FIELD: "tuple", "items": [_serialize_value(item) for item in value]}
    if isinstance(value, list):
        return {CACHE_TYPE_FIELD: "list", "items": [_serialize_value(item) for item in value]}
    if isinstance(value, Mapping):
        return {
            CACHE_TYPE_FIELD: "dict",
            "items": [[_serialize_value(key), _serialize_value(item)] for key, item in value.items()],
        }
    return value


def _deserialize_value(value: Any, *, preserve_non_finite_decimals: bool = False) -> Any:
    if isinstance(value, Mapping):
        cache_type = value.get(CACHE_TYPE_FIELD)
        if cache_type == "pydantic":
            class_path = value.get("class")
            data = value.get("data")
            model = _load_model_class(str(class_path)) if class_path else None
            if model is not None:
                return model.model_validate(data)
            raise ValueError(f"Unsupported or unknown cached model class: {class_path!r}")
        if cache_type == "decimal":
            raw_decimal = value.get("value")
            if isinstance(raw_decimal, bool) or raw_decimal is None:
                raise ValueError(f"Invalid cached decimal: {raw_decimal!r}")
            parsed = Decimal(str(raw_decimal))
            if not parsed.is_finite() and not preserve_non_finite_decimals:
                raise ValueError(f"Non-finite cached decimal: {raw_decimal!r}")
            return parsed
        if cache_type == "tuple":
            return tuple(
                _deserialize_value(item, preserve_non_finite_decimals=preserve_non_finite_decimals)
                for item in value.get("items", ())
            )
        if cache_type == "list":
            return [
                _deserialize_value(item, preserve_non_finite_decimals=preserve_non_finite_decimals)
                for item in value.get("items", ())
            ]
        if cache_type == "dict":
            decoded_items = [(_deserialize_value(key), item) for key, item in value.get("items", ())]
            # Candle payloads keep non-finite decimals intact so closed-window
            # eligibility, not cache transport, decides whether they are usable.
            candle_payload = {"open", "high", "low", "close"}.issubset(key for key, _item in decoded_items)
            allow_non_finite = preserve_non_finite_decimals or candle_payload
            return {
                key: _deserialize_value(item, preserve_non_finite_decimals=allow_non_finite)
                for key, item in decoded_items
            }
    return value


def _is_valid_cache_entry_envelope(entry: Any) -> bool:
    if not isinstance(entry, Mapping) or entry.get("version") != CACHE_FILE_VERSION:
        return False
    expires_at = entry.get("expires_at")
    if isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
        return False
    if expires_at != expires_at or expires_at in (float("inf"), float("-inf")):
        return False
    created_at = entry.get("created_at")
    if created_at is not None:
        if isinstance(created_at, bool) or not isinstance(created_at, (int, float)):
            return False
        if created_at != created_at or created_at in (float("inf"), float("-inf")):
            return False
    return "value" in entry


def _load_model_class(class_path: str) -> type[BaseModel] | None:
    module_name, _, qualname = class_path.partition(":")
    if not module_name or not qualname:
        return None
    try:
        current: Any = importlib.import_module(module_name)
        for part in qualname.split("."):
            current = getattr(current, part)
    except (ImportError, AttributeError):
        return None
    if isinstance(current, type) and issubclass(current, BaseModel):
        return current
    return None
