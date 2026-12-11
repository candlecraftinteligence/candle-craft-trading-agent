from __future__ import annotations

import asyncio
import json
import sqlite3
from decimal import Decimal

import pytest

from app.analytics.edge_analytics import EdgeAnalyticsRecord, condition_key_from_diagnostics, build_edge_analytics_report
from app.backtesting import ReplayStats, ReplaySummary, ReplaySymbolResult
from app.analytics.derivatives_enrichment import DerivativesEnrichmentResult
from app.analytics.setup_quality import SetupQualityState, validate_setup_quality
from app.analytics.target_intelligence import TargetFailureType, TargetIntelligenceResult, TargetQualityGrade
from app.analytics.volume_profile import VOLUME_PROFILE_SOURCE, VolumeProfileResult
from app.data.dtos import NA
from app.formatters.scanner_display import build_symbol_display, display_fields, filter_ranked_results, rank_scan_results
from app.lifecycle.models import SetupLifecycleRecord, SetupLifecycleState
from app.pipeline.scanner_runner import (
    ScannerPipelineStatus,
    ScannerProcessMemoryStats,
    ScannerRunConfig,
    ScannerRunResult,
    ScannerRuntimeStats,
    ScannerSymbolResult,
)
from app.storage.models import ScanHistorySummary
from scripts import audit_scan_row_visibility
from scripts import run_scan


class FakeScannerRunner:
    async def run(self, config):
        confirmation_timeframe = config.confirmation_timeframe
        volume_profile = VolumeProfileResult(
            symbol="BTCUSDT",
            timeframe="15m",
            poc=Decimal("80750"),
            value_area_high=Decimal("81200"),
            value_area_low=Decimal("80100"),
            nearest_high_volume_node=Decimal("80750"),
            nearest_low_volume_node=Decimal("80400"),
            price_range_high=Decimal("82000"),
            price_range_low=Decimal("79000"),
            total_volume=Decimal("100000"),
            candles_used=250,
        )
        symbol_result = ScannerSymbolResult(
            symbol="BTCUSDT",
            status=ScannerPipelineStatus.SCANNED_NO_SETUP,
            status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
            rejection_reason="No sweep, BOS, or CHoCH context was detected.",
            candles_fetched=250,
            latest_close=Decimal("104250.5"),
            funding_rate=Decimal("-0.0001"),
            open_interest=Decimal("105"),
            technical_score=62,
            derivatives_score=90,
            trend_context="bullish",
            recent_range_high=Decimal("105000"),
            recent_range_low=Decimal("103200"),
            latest_swing_high=Decimal("104900"),
            latest_swing_low=Decimal("103700"),
            rejection_stage="technical",
            rejection_reasons=("No sweep, BOS, or CHoCH context was detected.",),
            funding_status="normal",
            funding_extreme=False,
            open_interest_change_pct=Decimal("5"),
            oi_direction="rising",
            price_direction="up",
            price_oi_relationship="long_building_or_breakout_participation",
            long_short_ratio=Decimal("1.10"),
            crowding_risk="low",
            squeeze_risk="balanced",
            derivatives_enrichment=DerivativesEnrichmentResult(
                symbol="BTCUSDT",
                exchange="binance",
                funding_rate=Decimal("-0.0001"),
                funding_status="normal",
                funding_extreme=False,
                open_interest=Decimal("105"),
                open_interest_change_pct=Decimal("5"),
                oi_direction="rising",
                price_direction="up",
                price_oi_relationship="long_building_or_breakout_participation",
                long_short_ratio=Decimal("1.10"),
                crowding_risk="low",
                squeeze_risk="balanced",
                derivatives_score=90,
                supports_long=True,
                supports_short=True,
            ),
            strategy_name="liquidity_grab_pullback",
            volume_profile=volume_profile,
            volume_profile_source=VOLUME_PROFILE_SOURCE,
            poc=Decimal("80750"),
            value_area_high=Decimal("81200"),
            value_area_low=Decimal("80100"),
            nearest_high_volume_node=Decimal("80750"),
            nearest_low_volume_node=Decimal("80400"),
            formatted_strategy_output="Challenge Setup\nNo valid challenge setup.\n\nSwing Setup\nNo valid swing setup.\n\nScalp Setup\nNo valid scalp setup.",
            strategy_diagnostics={
                "challenge": {
                    "is_valid": False,
                    "htf_timeframe": "2d",
                    "bias_timeframe": "12h",
                    "execution_timeframe": "15m",
                    "confirmation_timeframe": confirmation_timeframe,
                    "htf_2d_context_source": "synthetic_from_1d",
                    "candles_2d_count": 125,
                    "candles_12h_count": 250,
                    "candles_15m_count": 250,
                    "candles_5m_count": 0,
                    "htf_2d_trend": "bearish",
                    "mtf_12h_trend": "neutral",
                    "ltf_confirmation_timeframe": confirmation_timeframe,
                    "ltf_confirmation_status": "missing",
                    "execution_sweep_status": "passed",
                    "confirmation_structure_shift_status": "failed",
                    "pullback_zone_status": "N/A",
                    "selected_zone_type": "N/A",
                    "ob_zone": {"is_present": False, "zone_type": "OB"},
                    "fvg_zone": {"is_present": False, "zone_type": "FVG"},
                    "fib_alignment_status": "N/A",
                    "fib_382": "N/A",
                    "fib_618": "N/A",
                    "fib_65": "N/A",
                    "fib_786": "N/A",
                    "entry_low": "N/A",
                    "entry_high": "N/A",
                    "stop": "N/A",
                    "tp1": "N/A",
                    "tp2": "N/A",
                    "tp3": "N/A",
                    "rr_to_tp2": "N/A",
                    "pullback_failure_reason": "N/A",
                    "confirmation_bos_choch_reason": f"No {confirmation_timeframe} BOS/CHoCH close beyond the required LTF swing.",
                    "first_failed_gate": "missing_confirmation_structure_shift",
                    "volume_profile_source": VOLUME_PROFILE_SOURCE,
                    "poc": Decimal("80750"),
                    "poc_diagnostics": "POC available from estimated candle volume profile.",
                    "gates_failed": ("missing_confirmation_structure_shift",),
                    "hard_rejection_reasons": (f"No {confirmation_timeframe} BOS/CHoCH close beyond the required LTF swing.",),
                    "sweep_diagnostics": "passed: bullish sweep at candle 30; magnitude 5 (0.5 ATR).",
                    "bos_choch_diagnostics": f"failed: No {confirmation_timeframe} BOS/CHoCH close beyond the required LTF swing.",
                    "derivatives_supports_trade": True,
                    "derivatives_conflict_reason": "N/A",
                    "funding_context": {"funding_status": "normal"},
                    "oi_context": {"oi_direction": "rising"},
                    "crowding_risk": "low",
                    "squeeze_risk": "balanced",
                }
            },
            rejected_strategy_modes=("challenge", "swing", "scalp"),
            strategy_missing_data=("candles_2d: N/A", "cvd: N/A", "liquidation_data: N/A"),
            setup_quality=validate_setup_quality(
                {
                    "symbol": "BTCUSDT",
                    "setup_valid": False,
                    "mode": "challenge",
                    "bias": "long",
                    "sweep_passed": True,
                    "confirmation_passed": False,
                    "confirmation_timeframe": confirmation_timeframe,
                    "pullback_valid": False,
                    "rr_to_tp2": NA,
                    "best_rr": NA,
                    "htf_2d_trend": "bearish",
                    "mtf_12h_trend": "neutral",
                    "derivatives_supports_trade": True,
                    "derivatives_score": 90,
                    "funding_status": "normal",
                    "crowding_risk": "low",
                    "first_failed_gate": "missing_confirmation_structure_shift",
                    "gates_passed": ("sweep",),
                    "gates_failed": ("missing_confirmation_structure_shift",),
                    "rejection_reason": f"No {confirmation_timeframe} BOS/CHoCH close beyond the required LTF swing.",
                }
            ),
        )
        return ScannerRunResult(
            config=config,
            results=(symbol_result,),
            scanned_symbols=1,
            failed_symbols=0,
            trade_ideas_created=0,
            dry_run_alerts_created=0,
            journal_entries_created=0,
        )


class RuntimeStatsScannerRunner(FakeScannerRunner):
    async def run(self, config):
        result = await super().run(config)
        return result.model_copy(
            update={
                "runtime_stats": ScannerRuntimeStats(
                    total_runtime_seconds=1.25,
                    average_seconds_per_symbol=1.25,
                    completed_symbols=1,
                    process_memory=ScannerProcessMemoryStats(
                        measurement_status="Verified",
                        source="test:rss",
                        rss_start_bytes=100_000_000,
                        rss_end_bytes=105_000_000,
                        rss_observed_peak_bytes=110_000_000,
                        rss_delta_bytes=5_000_000,
                        samples_attempted=3,
                        samples_succeeded=3,
                        samples_failed=0,
                    ),
                )
            }
        )


class CapturingScannerRunner:
    configs = []

    async def run(self, config):
        self.__class__.configs.append(config)
        return ScannerRunResult(
            config=config,
            results=(),
            scanned_symbols=0,
            failed_symbols=0,
            trade_ideas_created=0,
            dry_run_alerts_created=0,
            journal_entries_created=0,
        )


def _valid_rank_result(symbol: str = "VALIDUSDT") -> ScannerSymbolResult:
    return ScannerSymbolResult(
        symbol=symbol,
        status=ScannerPipelineStatus.IDEA_CREATED,
        status_history=(ScannerPipelineStatus.IDEA_CREATED,),
        technical_score=85,
        derivatives_score=88,
        strategy_diagnostics={
            "swing": {
                "is_valid": True,
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "passed",
                "pullback_zone_status": "valid",
                "gates_passed": ("sweep", "bos_choch", "pullback_zone", "rr", "trust_meter"),
                "trust_percentage": 88,
                "rr_to_tp2": Decimal("3.2"),
                "derivatives_supports_trade": True,
            }
        },
        valid_strategy_modes=("swing",),
    )


def _near_miss_rank_result(symbol: str = "NEARUSDT", failed_gate: str = "trust_meter_below_minimum") -> ScannerSymbolResult:
    rr_value = Decimal("1.8") if failed_gate in {"rr_below_minimum", "rr_too_low"} else Decimal("2.6")
    return ScannerSymbolResult(
        symbol=symbol,
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        technical_score=70,
        derivatives_score=75,
        strategy_diagnostics={
            "swing": {
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "passed",
                "pullback_zone_status": "valid",
                "rr_to_tp2": rr_value,
                "first_failed_gate": failed_gate,
                "gates_failed": (failed_gate,),
                "gates_passed": ("sweep", "bos_choch", "pullback_zone"),
                "trust_percentage": 62,
                "pullback_failure_reason": "Later setup gate failed after sweep and confirmation.",
                "derivatives_supports_trade": True,
            }
        },
        rejected_strategy_modes=("swing",),
    )


def _no_setup_rank_result(symbol: str = "NOSETUPUSDT") -> ScannerSymbolResult:
    return ScannerSymbolResult(
        symbol=symbol,
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        technical_score=50,
        derivatives_score=60,
        strategy_diagnostics={
            "challenge": {
                "execution_sweep_status": "failed",
                "confirmation_structure_shift_status": "not_evaluated",
                "first_failed_gate": "missing_confirmed_sweep",
                "gates_failed": ("missing_confirmed_sweep",),
            }
        },
        rejected_strategy_modes=("challenge",),
    )


def _target_integrity_rank_result(symbol: str = "TARGETUSDT") -> ScannerSymbolResult:
    target_intelligence = TargetIntelligenceResult(
        target_quality_grade=TargetQualityGrade.REJECT,
        target_failure_type=TargetFailureType.RR_BELOW_MINIMUM,
        rr_compression_reason="Clean target path is too compressed.",
        next_target_condition="Wait for target expansion above opposing structure.",
    )
    return ScannerSymbolResult(
        symbol=symbol,
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        rejection_reason="Clean target path is too compressed.",
        rejection_stage="target_integrity",
        technical_score=78,
        derivatives_score=82,
        strategy_diagnostics={
            "swing": {
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "passed",
                "pullback_zone_status": "valid",
                "rr_to_tp2": Decimal("3.1"),
                "first_failed_gate": "target_integrity",
                "gates_passed": ("sweep", "bos_choch", "pullback_zone", "rr"),
                "gates_failed": ("target_integrity",),
                "target_integrity_status": "blocked",
                "target_integrity_reason": "Clean target path is too compressed.",
                "target_intelligence": target_intelligence.model_dump(mode="json"),
            }
        },
        rejected_strategy_modes=("swing",),
        target_intelligence=target_intelligence,
    )


def _lifecycle_record(
    symbol: str,
    state: SetupLifecycleState = SetupLifecycleState.CONFIRMED,
) -> SetupLifecycleRecord:
    return SetupLifecycleRecord(
        lifecycle_id=f"{symbol.lower()}-swing",
        symbol=symbol,
        mode="swing",
        direction="long",
        current_state=state,
        previous_state=SetupLifecycleState.TRIGGERED,
        first_seen_at="2026-06-01T00:00:00+00:00",
        last_seen_at="2026-06-01T00:05:00+00:00",
        last_transition_at="2026-06-01T00:05:00+00:00",
        failed_gate=NA,
        readiness_score=90,
        quality_score=88,
        action_label="Trade candidate",
    )


def _run_result_for(
    results: tuple[ScannerSymbolResult, ...],
    *,
    run_id: str = "run-test",
) -> ScannerRunResult:
    return ScannerRunResult(
        config=ScannerRunConfig.model_validate(
            {
                "symbols": [result.symbol for result in results],
                "exchange": "binance",
                "account_equity": Decimal("10000"),
                "risk_per_trade_pct": Decimal("1"),
            }
        ),
        results=results,
        scanned_symbols=len(results),
        failed_symbols=0,
        trade_ideas_created=sum(1 for result in results if result.trade_idea is not None),
        dry_run_alerts_created=sum(
            1 for result in results if ScannerPipelineStatus.ALERT_DRY_RUN_CREATED in result.status_history
        ),
        journal_entries_created=sum(1 for result in results if result.journal_entry is not None),
        resume_metadata={"run_id": run_id, "scan_run_id": run_id},
    )


class Phase20ScannerRunner:
    configs = []
    save_path = None

    async def run(self, config, after_symbol=None, resume_metadata=None):
        self.__class__.configs.append(config)
        results = tuple(_no_setup_rank_result(symbol.symbol) for symbol in config.symbols)
        if after_symbol is not None:
            total = len(results)
            for index, symbol_result in enumerate(results, start=1):
                await after_symbol(symbol_result, index, total)
                if self.__class__.save_path is not None:
                    payload = json.loads(self.__class__.save_path.read_text(encoding="utf-8"))
                    assert len(payload["results"]) == index
        return ScannerRunResult(
            config=config,
            results=results,
            scanned_symbols=len(results),
            failed_symbols=0,
            trade_ideas_created=0,
            dry_run_alerts_created=0,
            journal_entries_created=0,
            cache_stats={
                "enabled": True,
                "file_cache_enabled": False,
                "file_path": None,
                "hits": 2,
                "misses": 4,
                "expired": 0,
                "writes": 4,
                "errors": 0,
                "entries": 4,
            },
            retry_diagnostics=(),
            resume_metadata=dict(resume_metadata or {}),
        )


class RetryDiagnosticsScannerRunner:
    async def run(self, config, after_symbol=None, resume_metadata=None):
        symbol_result = ScannerSymbolResult(
            symbol="WARNUSDT",
            status=ScannerPipelineStatus.SCANNED_NO_SETUP,
            status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
            rejection_reason="No valid setup.",
            rejection_stage="strategy",
            rejection_reasons=("No valid setup.",),
            derivatives_warnings=("funding_rate unavailable from public endpoint: mocked retry failure",),
            strategy_diagnostics={
                "swing": {
                    "execution_sweep_status": "failed",
                    "confirmation_structure_shift_status": "not_evaluated",
                    "first_failed_gate": "missing_confirmed_sweep",
                    "gates_failed": ("missing_confirmed_sweep",),
                }
            },
            rejected_strategy_modes=("swing",),
        )
        return ScannerRunResult(
            config=config,
            results=(symbol_result,),
            scanned_symbols=1,
            failed_symbols=0,
            trade_ideas_created=0,
            dry_run_alerts_created=0,
            journal_entries_created=0,
            retry_diagnostics=(
                {
                    "operation": "binance_futures GET /fapi/v1/fundingRate",
                    "attempt": 1,
                    "attempts": 3,
                    "will_retry": True,
                    "delay_seconds": 0,
                    "error": "mocked retry",
                    "error_type": "ExchangeRateLimitError",
                },
            ),
            resume_metadata=dict(resume_metadata or {}),
        )


def _fake_replay_summary() -> ReplaySummary:
    stats = ReplayStats(
        total_setups=1,
        filled_trades=1,
        win_rate=Decimal("100.00"),
        tp1_rate=Decimal("100.00"),
        tp2_rate=Decimal("0.00"),
        average_r=Decimal("1.25"),
        median_r=Decimal("1.25"),
        expectancy_r=Decimal("1.25"),
        max_win_streak=1,
    )
    return ReplaySummary(
        symbols_tested=1,
        historical_candles=1000,
        stats=stats,
        replay_edge="mixed",
        sample_size="low_sample_size",
        sample_size_warning="low_sample_size",
        symbols=(
            ReplaySymbolResult(
                symbol="BTCUSDT",
                historical_candles=1000,
                stats=stats,
                replay_edge="mixed",
                sample_size="low_sample_size",
                sample_size_warning="low_sample_size",
                main_failure_reason="N/A",
                quality_note="Replay sample is too small for confidence.",
            ),
        ),
    )


def test_verbose_cli_flag_accepted() -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--verbose"])

    assert args.verbose is True
    assert args.diagnostics_level == "normal"
    assert args.diagnostics_level_explicit is False


def test_diagnostics_level_cli_flag_accepted() -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--diagnostics-level", "summary"])

    assert args.diagnostics_level == "summary"
    assert args.diagnostics_level_explicit is True


def test_display_cli_flag_defaults_to_normal_and_accepts_modes() -> None:
    default_args = run_scan.parse_args(["--symbols", "BTCUSDT"])
    compact_args = run_scan.parse_args(["--symbols", "BTCUSDT", "--display", "compact"])

    assert default_args.display == "normal"
    assert default_args.display_explicit is False
    assert compact_args.display == "compact"
    assert compact_args.display_explicit is True


def test_phase_18_cli_flags_default_to_ranked_hidden_no_setups() -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT"])

    assert args.rank_results is True
    assert args.show_no_setups is False
    assert args.max_display_results == 10
    assert args.bucket_filter is None


def test_phase_20_cli_flags_accepted() -> None:
    args = run_scan.parse_args(
        [
            "--symbols",
            "BTCUSDT",
            "--cache",
            "--cache-ttl-seconds",
            "5",
            "--cache-file",
            "scan_runs/cache.json",
            "--resume-from",
            "scan_runs/latest_scan.json",
            "--save-run",
            "scan_runs/latest_scan.json",
            "--progress",
        ]
    )

    assert args.cache_enabled is True
    assert args.cache_ttl_seconds == 5
    assert args.cache_file.parts[-2:] == ("scan_runs", "cache.json")
    assert args.resume_from.parts[-2:] == ("scan_runs", "latest_scan.json")
    assert args.save_run.parts[-2:] == ("scan_runs", "latest_scan.json")
    assert args.progress is True


def test_phase_33_storage_cli_flags_accepted(tmp_path) -> None:
    db_path = tmp_path / "history.db"
    export_path = tmp_path / "history.json"

    args = run_scan.parse_args(
        [
            "--symbols",
            "BTCUSDT",
            "--store-scan",
            "--database-path",
            str(db_path),
            "--show-history",
            "--history-limit",
            "7",
            "--export-history-json",
            str(export_path),
        ]
    )

    assert args.store_scan is True
    assert args.database_path == db_path
    assert args.show_history is True
    assert args.history_limit == 7
    assert args.export_history_json == export_path


def test_phase_34_research_cli_flags_accepted(tmp_path) -> None:
    db_path = tmp_path / "history.db"
    output_path = tmp_path / "research.json"

    args = run_scan.parse_args(
        [
            "--research",
            "--research-query",
            "symbol_detail",
            "--research-limit",
            "5",
            "--research-symbol",
            "BTCUSDT",
            "--research-mode",
            "swing",
            "--research-regime",
            "trend_expansion",
            "--research-output-json",
            str(output_path),
            "--lifecycle-stale-hours",
            "12",
            "--database-path",
            str(db_path),
        ]
    )

    assert args.research is True
    assert args.research_query == "symbol_detail"
    assert args.research_limit == 5
    assert args.research_symbol == "BTCUSDT"
    assert args.research_mode == "swing"
    assert args.research_regime == "trend_expansion"
    assert args.research_output_json == output_path
    assert args.lifecycle_stale_hours == 12
    assert args.database_path == db_path


def test_no_storage_when_store_scan_flag_absent(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    def fail_store_scan(*args, **kwargs):
        raise AssertionError("scan storage should be opt-in")

    monkeypatch.setattr(run_scan, "store_scan_result", fail_store_scan)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--database-path", str(tmp_path / "history.db")]))

    captured = capsys.readouterr()
    assert "Stored scan run:" not in captured.out


def test_scan_run_manifest_appends_one_compact_row_per_scan_loop(tmp_path, monkeypatch, capsys) -> None:
    manifest_path = tmp_path / "scan_runs" / "scan_run_manifest.jsonl"
    history_path = tmp_path / "scan_runs" / "nightly_scan_history.json"
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)
    monkeypatch.setattr(run_scan, "SCAN_RUN_MANIFEST_PATH", manifest_path)
    monkeypatch.setattr(run_scan, "NIGHTLY_SCAN_HISTORY_PATH", history_path)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--database-path", str(tmp_path / "history.db")]))

    _ = capsys.readouterr()
    lines = [line for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["run_id"]
    assert row["universe_mode"] == "manual"
    assert row["universe_label"] == "Manual symbols"
    assert row["symbols_scanned"] == 1
    assert row["valid_setup_count"] == 0
    assert row["actionable_setup_count"] == 0
    assert row["actionable_a_grade_count"] == 0
    assert row["confirmed_setup_count"] == 0
    assert row["near_miss_count"] == 0
    assert row["rejected_count"] == 1
    assert row["failed_symbol_count"] == 0
    assert row["timeout_count"] == 0
    assert row["failed_stage_counts"] == {"structure": 1}
    assert row["lifecycle_state_counts"] == {}
    assert row["alerts_created"] == 0
    assert row["alerts_blocked_by_target_integrity"] == 0
    assert row["journal_entries_created"] == 0
    assert row["trade_ideas_created"] == 0
    assert isinstance(row["runtime_seconds"], float)
    assert isinstance(row["average_seconds_per_symbol"], float)
    assert row["process_memory"]["measurement_status"] == "N/A"
    assert row["process_memory"]["rss_observed_peak_bytes"] == "N/A"

    history = json.loads(history_path.read_text(encoding="utf-8"))
    assert history["schema_version"] == "nightly_scan_history_v1"
    assert history["runs"] == [row]


@pytest.mark.parametrize(("timeout", "stage", "gate"), [
    (True, "data", NA),
    (False, "structure", "missing_confirmation_structure_shift"),
])
def test_manifest_and_stored_gate_distinguish_timeout_from_strategy(tmp_path, timeout, stage, gate):
    from app.pipeline.scanner_runner import _scan_error_result

    symbols = ("BTCUSDT",)
    config = ScannerRunConfig(symbols=symbols, exchange="binance", account_equity=10000, risk_per_trade_pct=1)
    result = asyncio.run(FakeScannerRunner().run(config))
    if timeout:
        failure = _scan_error_result("BTCUSDT", "BTCUSDT 15m candles request timed out after 12 seconds",
                                     timeout_status="request_timeout", category="PROVIDER_FAILURE")
        result = _run_result_for((failure,))
    ranked = rank_scan_results(result.results)
    watchlist = run_scan.WatchlistResolution(symbols=symbols, source_label="manual",
        universe=run_scan.manual_symbol_universe(symbols, requested_size=1))
    manifest = run_scan._scan_run_manifest_row(result, watchlist=watchlist, ranked_results=ranked)
    assert result.results[0].iteration_outcome == ("timed_out" if timeout else "rejected")
    assert manifest["failed_stage_counts"] == {stage: 1}
    db = tmp_path / "reporting.db"
    run_scan.store_scan_result(db, result, ranked_results=ranked, run_id="reporting")
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT failed_gate FROM symbol_results").fetchall() == [(gate,)]


def test_scan_run_manifest_counts_actionable_a_grade_separately_from_confirmed() -> None:
    actionable_lifecycle = _lifecycle_record("ACTIONUSDT", SetupLifecycleState.ACTIONABLE_A_GRADE).model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "A",
            "actionability_state": "A_GRADE_ACTIONABLE",
        }
    )
    blocked_lifecycle = _lifecycle_record("BLOCKUSDT", SetupLifecycleState.ACTIONABLE_A_GRADE).model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "Blocked",
            "final_failed_gate": "scoring",
            "final_block_reason": "A-grade candidate, but blocked by final scoring.",
            "actionability_state": "A_GRADE_BLOCKED_BY_SCORING",
        }
    )
    actionable = _near_miss_rank_result("ACTIONUSDT").model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "A",
            "actionability_state": "A_GRADE_ACTIONABLE",
            "lifecycle_state": actionable_lifecycle,
        }
    )
    blocked = _near_miss_rank_result("BLOCKUSDT").model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "Blocked",
            "final_failed_gate": "scoring",
            "final_block_reason": "A-grade candidate, but blocked by final scoring.",
            "actionability_state": "A_GRADE_BLOCKED_BY_SCORING",
            "lifecycle_state": blocked_lifecycle,
        }
    )
    confirmed = _valid_rank_result("CONFIRMUSDT").model_copy(
        update={"lifecycle_state": _lifecycle_record("CONFIRMUSDT", SetupLifecycleState.CONFIRMED)}
    )
    result = _run_result_for((actionable, blocked, confirmed), run_id="run-actionable")
    watchlist = run_scan.WatchlistResolution(
        symbols=("ACTIONUSDT", "CONFIRMUSDT"),
        source_label="manual",
        universe=run_scan.manual_symbol_universe(("ACTIONUSDT", "CONFIRMUSDT"), requested_size=2),
    )

    row = run_scan._scan_run_manifest_row(
        result,
        watchlist=watchlist,
        ranked_results=rank_scan_results(result.results),
        run_id="run-actionable",
    )

    assert row["valid_setup_count"] == 1
    assert row["actionable_setup_count"] == 1
    assert row["candidate_a_grade_setups"] == 2
    assert row["actionable_a_grade_setups"] == 1
    assert row["actionable_a_grade_count"] == 1
    assert row["blocked_a_grade_by_scoring"] == 1
    assert row["blocked_a_grade_by_target"] == 0
    assert row["blocked_a_grade_by_entry_window"] == 0
    assert row["blocked_a_grade_by_trust"] == 0
    assert row["confirmed_setups"] == 1
    assert row["confirmed_setup_count"] == 1
    assert row["lifecycle_state_counts"] == {"ACTIONABLE_A_GRADE": 2, "CONFIRMED": 1}


def test_scan_run_manifest_counts_target_integrity_blocks() -> None:
    result = _run_result_for((_target_integrity_rank_result(),), run_id="run-target")
    watchlist = run_scan.WatchlistResolution(
        symbols=("TARGETUSDT",),
        source_label="manual",
        universe=run_scan.manual_symbol_universe(("TARGETUSDT",), requested_size=1),
    )

    row = run_scan._scan_run_manifest_row(
        result,
        watchlist=watchlist,
        ranked_results=rank_scan_results(result.results),
        run_id="run-target",
    )

    assert row["run_id"] == "run-target"
    assert row["near_miss_count"] == 1
    assert row["failed_stage_counts"] == {"target_integrity": 1}
    assert row["alerts_blocked_by_target_integrity"] == 1
    assert row["trade_ideas_created"] == 0
    assert row["alerts_created"] == 0
    assert row["journal_entries_created"] == 0


def test_manifest_target_integrity_count_matches_saved_output_evidence(tmp_path) -> None:
    output_path = tmp_path / "latest_scan.json"
    manifest_path = tmp_path / "scan_run_manifest.jsonl"
    history_path = tmp_path / "nightly_scan_history.json"
    result = _run_result_for((_target_integrity_rank_result(),), run_id="run-target")
    ranked = rank_scan_results(result.results)
    watchlist = run_scan.WatchlistResolution(
        symbols=("TARGETUSDT",),
        source_label="manual",
        universe=run_scan.manual_symbol_universe(("TARGETUSDT",), requested_size=1),
    )

    run_scan._write_run_json(output_path, result, ranked_results=ranked)
    manifest_row = run_scan._append_scan_run_manifest(
        result,
        watchlist=watchlist,
        ranked_results=ranked,
        manifest_path=manifest_path,
        nightly_history_path=history_path,
        run_id="run-target",
        latest_scan_path=output_path,
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    row = payload["results"][0]
    assert payload["run_id"] == manifest_row["run_id"] == "run-target"
    assert manifest_row["latest_scan_path"] == str(output_path)
    assert manifest_row["alerts_blocked_by_target_integrity"] == 1
    assert row["failed_stage"] == "target_integrity"
    assert row["display_bucket"] == "near_miss"
    assert row["action_label"] == "Wait for target expansion"
    assert "Clean target path is too compressed" in row["short_reason"]
    assert row["target_intelligence"]["target_quality_grade"] == "Reject"
    assert row["next_trigger_needed"] == "Wait for target expansion above opposing structure."


def test_scan_row_visibility_audit_reports_requested_counts() -> None:
    stale_result = _near_miss_rank_result("STALEUSDT", failed_gate="rr_below_minimum").model_copy(
        update={"lifecycle_state": _lifecycle_record("STALEUSDT", SetupLifecycleState.TRIGGERED)}
    )
    target_result = _target_integrity_rank_result()
    result = _run_result_for((stale_result, target_result), run_id="run-audit")
    payload = run_scan._json_payload(result, ranked_results=rank_scan_results(result.results))

    audit = audit_scan_row_visibility.audit_scan_row_visibility(payload)

    assert audit["total_rows"] == 2
    assert audit["run_id"] == "run-audit"
    assert audit["top_level_failed_stage_target_integrity"] == 1
    assert audit["active_failed_with_lifecycle_integrity"] == 1
    assert audit["active_failed_missing_lifecycle_integrity"] == 0
    assert audit["failed_stage_counts"]["target_integrity"] == 1
    assert audit["failed_stage_counts"]["rr"] == 1
    assert audit["display_status_counts"]["near_miss"] == 2
    assert audit["lifecycle_state_counts"]["TRIGGERED"] == 1


def test_store_scan_prints_run_id_and_database(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "history.db"
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)
    monkeypatch.setattr(run_scan, "store_scan_result", lambda *args, **kwargs: "run_123")

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--store-scan", "--database-path", str(db_path)]))

    captured = capsys.readouterr()
    assert "Stored scan run: run_123" in captured.out
    assert f"Database: {db_path}" in captured.out


def test_store_scan_persists_actionable_a_grade_counts_separately(tmp_path) -> None:
    db_path = tmp_path / "history.db"
    actionable_lifecycle = _lifecycle_record("ACTIONUSDT", SetupLifecycleState.ACTIONABLE_A_GRADE).model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "A",
            "actionability_state": "A_GRADE_ACTIONABLE",
        }
    )
    caution_lifecycle = _lifecycle_record("CAUTIONUSDT", SetupLifecycleState.ACTIONABLE_A_GRADE).model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "A",
            "actionability_state": "A_GRADE_ACTIONABLE_TARGET_CAUTION",
            "target_integrity_status": "warning",
            "target_failure": "TARGET_INSIDE_CHOP",
            "target_failure_severity": "target_caution_actionable",
            "target_warning_reason": "TP2 remains inside recent chop/range.",
        }
    )
    blocked_lifecycle = _lifecycle_record("BLOCKUSDT", SetupLifecycleState.ACTIONABLE_A_GRADE).model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "Blocked",
            "final_failed_gate": "scoring",
            "final_block_reason": "A-grade candidate, but blocked by final scoring.",
            "actionability_state": "A_GRADE_BLOCKED_BY_SCORING",
        }
    )
    actionable = _near_miss_rank_result("ACTIONUSDT").model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "A",
            "actionability_state": "A_GRADE_ACTIONABLE",
            "lifecycle_state": actionable_lifecycle,
        }
    )
    caution = _near_miss_rank_result("CAUTIONUSDT").model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "A",
            "actionability_state": "A_GRADE_ACTIONABLE_TARGET_CAUTION",
            "target_integrity_status": "warning",
            "target_failure": "TARGET_INSIDE_CHOP",
            "target_failure_severity": "target_caution_actionable",
            "target_warning_reason": "TP2 remains inside recent chop/range.",
            "lifecycle_state": caution_lifecycle,
        }
    )
    blocked = _near_miss_rank_result("BLOCKUSDT").model_copy(
        update={
            "candidate_quality_grade": "A",
            "final_quality_grade": "Blocked",
            "final_failed_gate": "scoring",
            "final_block_reason": "A-grade candidate, but blocked by final scoring.",
            "actionability_state": "A_GRADE_BLOCKED_BY_SCORING",
            "lifecycle_state": blocked_lifecycle,
        }
    )
    confirmed = _valid_rank_result("CONFIRMUSDT").model_copy(
        update={"lifecycle_state": _lifecycle_record("CONFIRMUSDT", SetupLifecycleState.CONFIRMED)}
    )
    result = _run_result_for((actionable, caution, blocked, confirmed), run_id="run-actionable")

    run_scan.store_scan_result(
        db_path,
        result,
        ranked_results=rank_scan_results(result.results),
        run_id="run-actionable",
    )

    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT total_valid_setups, actionable_setups, actionable_a_grade_setups,
                   actionable_a_grade_target_caution, confirmed_setups, candidate_a_grade_setups,
                   blocked_a_grade_by_scoring, blocked_a_grade_by_target,
                   blocked_a_grade_by_entry_window, blocked_a_grade_by_trust,
                   fatal_target_blocks, soft_target_warnings
            FROM scan_runs
            WHERE run_id = 'run-actionable'
            """
        ).fetchone()

    assert row["total_valid_setups"] == 1
    assert row["actionable_setups"] == 2
    assert row["actionable_a_grade_setups"] == 2
    assert row["actionable_a_grade_target_caution"] == 1
    assert row["confirmed_setups"] == 1
    assert row["candidate_a_grade_setups"] == 3
    assert row["blocked_a_grade_by_scoring"] == 1
    assert row["blocked_a_grade_by_target"] == 0
    assert row["blocked_a_grade_by_entry_window"] == 0
    assert row["blocked_a_grade_by_trust"] == 0
    assert row["fatal_target_blocks"] == 0
    assert row["soft_target_warnings"] == 1

def test_store_scan_persists_normal_scan_summary_metadata(tmp_path, monkeypatch, capsys) -> None:
    db_path = tmp_path / "history.db"
    monkeypatch.setattr(run_scan, "ScannerRunner", RuntimeStatsScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--store-scan", "--database-path", str(db_path)]))

    _ = capsys.readouterr()
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT runtime_stats_json, symbols_requested, symbols_queued,
                   symbols_completed, runtime_sec
            FROM scan_runs
            """
        ).fetchone()

    runtime_stats = json.loads(row["runtime_stats_json"])
    assert runtime_stats["completed_symbols"] == 1
    assert runtime_stats["total_runtime_seconds"] == 1.25
    assert runtime_stats["process_memory"]["measurement_status"] == "Verified"
    assert runtime_stats["process_memory"]["rss_observed_peak_bytes"] == 110_000_000
    assert row["symbols_requested"] > 0
    assert row["symbols_queued"] > 0
    assert row["symbols_completed"] > 0
    assert row["runtime_sec"] is not None
    assert row["symbols_completed"] == runtime_stats["completed_symbols"]
    assert row["runtime_sec"] == runtime_stats["total_runtime_seconds"]


def test_show_history_displays_recent_runs_without_scanning(tmp_path, monkeypatch, capsys) -> None:
    def fail_scanner(*args, **kwargs):
        raise AssertionError("history command should not run scanner")

    monkeypatch.setattr(run_scan, "ScannerRunner", fail_scanner)
    monkeypatch.setattr(
        run_scan,
        "list_scan_history",
        lambda *args, **kwargs: (
            ScanHistorySummary(
                run_id="run_123",
                timestamp="2026-05-18T09:00:00+00:00",
                universe="manual",
                symbols_scanned=3,
                total_valid_setups=1,
                near_misses=1,
                rejected=1,
                data_issues=0,
                market_regime="normal",
                runtime_seconds="1.2s",
            ),
        ),
    )

    asyncio.run(run_scan.main(["--show-history", "--database-path", str(tmp_path / "history.db")]))

    captured = capsys.readouterr()
    assert "timestamp" in captured.out
    assert "2026-05-18T09:00:00+00:00" in captured.out
    assert "manual" in captured.out


def test_phase_23_timeout_and_fast_cli_flags_accepted() -> None:
    args = run_scan.parse_args(
        [
            "--symbols",
            "BTCUSDT",
            "--request-timeout-sec",
            "3.5",
            "--symbol-timeout-sec",
            "12",
            "--scan-timeout-sec",
            "30",
            "--fast",
        ]
    )

    assert args.request_timeout_sec == 3.5
    assert args.symbol_timeout_sec == 12
    assert args.scan_timeout_sec == 30
    assert args.fast is True


def test_max_scan_seconds_alias_sets_scan_timeout() -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--max-scan-seconds", "15"])

    assert args.scan_timeout_sec == 15


def test_replay_candles_default_is_300() -> None:
    args = run_scan.parse_args(["--replay"])

    assert args.replay_candles == 300


def test_backtest_cli_flags_are_accepted(tmp_path) -> None:
    output_path = tmp_path / "backtest.json"

    args = run_scan.parse_args(
        [
            "--backtest",
            "--backtest-candles",
            "120",
            "--backtest-max-setups",
            "5",
            "--backtest-output-json",
            str(output_path),
            "--backtest-summary-only",
        ]
    )

    assert args.replay is True
    assert args.replay_candles == 120
    assert args.backtest_max_setups == 5
    assert args.backtest_output_json == output_path
    assert args.backtest_summary_only is True


def test_edge_analytics_cli_flags_are_accepted(tmp_path) -> None:
    output_path = tmp_path / "edge.json"

    args = run_scan.parse_args(
        [
            "--symbols",
            "BTCUSDT",
            "--edge-analytics",
            "--edge-min-sample",
            "3",
            "--edge-export-json",
            str(output_path),
        ]
    )

    assert args.edge_analytics is True
    assert args.replay is True
    assert args.edge_min_sample == 3
    assert args.edge_export_json == output_path


def test_save_run_without_path_defaults_to_latest_scan() -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--save-run"])

    assert args.save_run.parts[-2:] == ("scan_runs", "latest_scan.json")


def test_no_cache_flag_is_passed_to_scanner_config(monkeypatch, capsys) -> None:
    CapturingScannerRunner.configs = []
    monkeypatch.setattr(run_scan, "ScannerRunner", CapturingScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--no-cache"]))

    config = CapturingScannerRunner.configs[0]
    assert config.cache_enabled is False


def test_market_regime_cli_flags_are_passed_to_scanner_config(monkeypatch, capsys) -> None:
    CapturingScannerRunner.configs = []
    monkeypatch.setattr(run_scan, "ScannerRunner", CapturingScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--regime-risk-mode", "conservative"]))
    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--disable-regime-filter"]))

    enabled_config = CapturingScannerRunner.configs[0]
    disabled_config = CapturingScannerRunner.configs[1]
    assert enabled_config.market_regime_enabled is True
    assert enabled_config.regime_risk_mode == "conservative"
    assert disabled_config.market_regime_enabled is False


def test_list_presets_prints_available_presets(capsys) -> None:
    asyncio.run(run_scan.main(["--list-presets"]))

    captured = capsys.readouterr()
    assert "Available watchlist presets:" in captured.out
    assert "- majors (5 symbols)" in captured.out
    assert "- large_caps (13 symbols)" in captured.out
    assert "- meme_high_liquidity (6 symbols)" in captured.out


def test_manual_symbols_behavior_is_preserved() -> None:
    args = run_scan.parse_args(["--symbols", "btcusdt", "ETHUSDT"])
    resolution = run_scan._resolve_watchlist(args)

    assert resolution.source_label == "symbols"
    assert resolution.symbols == ("BTCUSDT", "ETHUSDT")


def test_preset_resolution_uses_static_symbols() -> None:
    args = run_scan.parse_args(["--preset", "majors"])
    resolution = run_scan._resolve_watchlist(args)

    assert resolution.source_label == "preset majors"
    assert resolution.symbols == ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT")


def test_include_exclude_behavior_runs_after_preset_resolution() -> None:
    args = run_scan.parse_args(
        [
            "--preset",
            "majors",
            "--include-symbols",
            "ethusdt",
            "jupusdt",
            "--exclude-symbols",
            "btcusdt",
        ]
    )

    resolution = run_scan._resolve_watchlist(args)

    assert resolution.symbols == ("ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "JUPUSDT")


def test_max_symbols_trims_after_include_exclude_processing() -> None:
    args = run_scan.parse_args(
        [
            "--preset",
            "large_caps",
            "--include-symbols",
            "JUPUSDT",
            "--exclude-symbols",
            "BTCUSDT",
            "--max-symbols",
            "3",
        ]
    )

    resolution = run_scan._resolve_watchlist(args)

    assert resolution.symbols == ("ETHUSDT", "SOLUSDT", "BNBUSDT")


def test_duplicate_removal_preserves_first_occurrence() -> None:
    args = run_scan.parse_args(
        [
            "--symbols",
            "btcusdt",
            "ETHUSDT",
            "BTCUSDT",
            "--include-symbols",
            "ethusdt",
            "solusdt",
        ]
    )

    resolution = run_scan._resolve_watchlist(args)

    assert resolution.symbols == ("BTCUSDT", "ETHUSDT", "SOLUSDT")


def test_custom_preset_file_source(tmp_path) -> None:
    preset_path = tmp_path / "watchlist.json"
    preset_path.write_text(json.dumps({"name": "custom_name", "symbols": ["btcusdt", "ethusdt"]}), encoding="utf-8")
    args = run_scan.parse_args(["--preset-file", str(preset_path)])

    resolution = run_scan._resolve_watchlist(args)

    assert resolution.source_label == "custom file custom_name"
    assert resolution.symbols == ("BTCUSDT", "ETHUSDT")


def test_unknown_preset_raises_clear_error() -> None:
    args = run_scan.parse_args(["--preset", "unknown"])

    with pytest.raises(SystemExit, match="Unknown watchlist preset 'unknown'"):
        run_scan._resolve_watchlist(args)


def test_empty_final_symbol_list_raises_clear_error() -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--exclude-symbols", "BTCUSDT"])

    with pytest.raises(SystemExit, match="Resolved watchlist is empty"):
        run_scan._resolve_watchlist(args)


def test_cli_integration_passes_resolved_watchlist_to_scanner(monkeypatch, capsys) -> None:
    CapturingScannerRunner.configs = []
    monkeypatch.setattr(run_scan, "ScannerRunner", CapturingScannerRunner)

    asyncio.run(run_scan.main(["--preset", "large_caps", "--max-symbols", "2", "--display", "compact"]))

    captured = capsys.readouterr()
    config = CapturingScannerRunner.configs[0]
    assert [symbol.symbol for symbol in config.symbols] == ["BTCUSDT", "ETHUSDT"]
    assert "Watchlist: preset large_caps" in captured.out
    assert "Symbols queued: 2" in captured.out


def test_resume_from_skips_completed_symbols(tmp_path, monkeypatch, capsys) -> None:
    resume_path = tmp_path / "resume.json"
    resume_path.write_text(
        json.dumps({"results": [_no_setup_rank_result("BTCUSDT").model_dump(mode="json")]}),
        encoding="utf-8",
    )
    CapturingScannerRunner.configs = []
    monkeypatch.setattr(run_scan, "ScannerRunner", CapturingScannerRunner)

    asyncio.run(
        run_scan.main(
            [
                "--symbols",
                "BTCUSDT",
                "ETHUSDT",
                "--resume-from",
                str(resume_path),
            ]
        )
    )

    config = CapturingScannerRunner.configs[0]
    assert [symbol.symbol for symbol in config.symbols] == ["ETHUSDT"]


def test_no_resume_skip_scans_loaded_completed_symbols(tmp_path, monkeypatch, capsys) -> None:
    resume_path = tmp_path / "resume.json"
    resume_path.write_text(
        json.dumps({"results": [_no_setup_rank_result("BTCUSDT").model_dump(mode="json")]}),
        encoding="utf-8",
    )
    CapturingScannerRunner.configs = []
    monkeypatch.setattr(run_scan, "ScannerRunner", CapturingScannerRunner)

    asyncio.run(
        run_scan.main(
            [
                "--symbols",
                "BTCUSDT",
                "ETHUSDT",
                "--resume-from",
                str(resume_path),
                "--no-resume-skip",
            ]
        )
    )

    config = CapturingScannerRunner.configs[0]
    assert [symbol.symbol for symbol in config.symbols] == ["BTCUSDT", "ETHUSDT"]


def test_save_run_writes_after_each_symbol(tmp_path, monkeypatch, capsys) -> None:
    save_path = tmp_path / "scan_runs" / "latest_scan.json"
    Phase20ScannerRunner.configs = []
    Phase20ScannerRunner.save_path = save_path
    monkeypatch.setattr(run_scan, "ScannerRunner", Phase20ScannerRunner)

    asyncio.run(
        run_scan.main(
            [
                "--symbols",
                "BTCUSDT",
                "ETHUSDT",
                "--save-run",
                str(save_path),
                "--progress",
                "--show-no-setups",
            ]
        )
    )

    payload = json.loads(save_path.read_text(encoding="utf-8"))
    assert [result["symbol"] for result in payload["results"]] == ["BTCUSDT", "ETHUSDT"]
    assert "cache_stats" in payload
    assert payload["resume_metadata"]["save_run"] == str(save_path)
    captured = capsys.readouterr()
    assert "[1/2] BTCUSDT:" in captured.out
    assert "[2/2] ETHUSDT:" in captured.out


def test_valid_setup_ranks_above_near_miss() -> None:
    ranked = rank_scan_results((_near_miss_rank_result(), _valid_rank_result()))

    assert [item.symbol_result.symbol for item in ranked] == ["VALIDUSDT", "NEARUSDT"]
    assert ranked[0].display.display_bucket == "valid"
    assert ranked[1].display.display_bucket == "near_miss"


def test_near_miss_ranks_above_no_setup() -> None:
    ranked = rank_scan_results((_no_setup_rank_result(), _near_miss_rank_result()))

    assert [item.symbol_result.symbol for item in ranked] == ["NEARUSDT", "NOSETUPUSDT"]
    assert ranked[0].display.display_bucket == "near_miss"
    assert ranked[1].display.display_bucket == "no_setup"


def test_active_lifecycle_no_setup_cannot_outrank_watch_candidate() -> None:
    active_no_setup = _no_setup_rank_result("ACTIVEUSDT").model_copy(
        update={"lifecycle_state": _lifecycle_record("ACTIVEUSDT")}
    )

    ranked = rank_scan_results((active_no_setup, _near_miss_rank_result("NEARUSDT"), _valid_rank_result("VALIDUSDT")))

    assert [item.display.display_bucket for item in ranked] == ["valid", "near_miss", "no_setup"]
    assert [item.symbol_result.symbol for item in ranked] == ["VALIDUSDT", "NEARUSDT", "ACTIVEUSDT"]


def test_lifecycle_integrity_marks_active_state_stale_when_current_scan_degrades() -> None:
    stale_result = _near_miss_rank_result("STALEUSDT", failed_gate="rr_below_minimum").model_copy(
        update={"lifecycle_state": _lifecycle_record("STALEUSDT", SetupLifecycleState.TRIGGERED)}
    )

    fields = display_fields(stale_result)

    assert fields["lifecycle_current_state"] == "TRIGGERED"
    assert fields["failed_stage"] == "rr"
    assert fields["lifecycle_integrity_status"] == "STALE_OR_DEGRADED"
    assert fields["current_scan_gate_valid"] is False
    assert "current gates are not valid" in fields["lifecycle_integrity_warning"]


def test_json_payload_persists_lifecycle_integrity_on_top_level_row() -> None:
    stale_result = _near_miss_rank_result("STALEUSDT", failed_gate="no_ob_or_fvg_zone").model_copy(
        update={"lifecycle_state": _lifecycle_record("STALEUSDT", SetupLifecycleState.EXECUTING)}
    )
    result = _run_result_for((stale_result,))

    payload = run_scan._json_payload(result, ranked_results=rank_scan_results(result.results))
    row = payload["results"][0]

    assert payload["run_id"] == "run-test"
    assert row["display_status"] == "near_miss"
    assert row["failed_stage"] == "ob_fvg"
    assert row["lifecycle_current_state"] == "EXECUTING"
    assert row["lifecycle_integrity_status"] == "STALE_OR_DEGRADED"
    assert row["current_scan_gate_valid"] is False
    assert "current gates are not valid" in row["lifecycle_integrity_warning"]


def test_active_clean_valid_setup_is_not_marked_stale_or_degraded() -> None:
    valid_result = _valid_rank_result("VALIDUSDT").model_copy(
        update={"lifecycle_state": _lifecycle_record("VALIDUSDT", SetupLifecycleState.CONFIRMED)}
    )
    result = _run_result_for((valid_result,))

    payload = run_scan._json_payload(result, ranked_results=rank_scan_results(result.results))
    row = payload["results"][0]

    assert row["display_status"] == "valid_setup"
    assert row["lifecycle_current_state"] == "CONFIRMED"
    assert row["lifecycle_integrity_status"] == "OK"
    assert row["current_scan_gate_valid"] is True


def test_nested_diagnostic_target_reject_does_not_make_row_target_blocked() -> None:
    diagnostic_reject = _no_setup_rank_result("DIAGUSDT")
    diagnostics = dict(diagnostic_reject.strategy_diagnostics)
    diagnostics["challenge"] = {
        **diagnostics["challenge"],
        "target_intelligence": {
            "target_quality_grade": "Reject",
            "target_failure_type": "DATA_INCOMPLETE",
            "rr_compression_reason": "Entry, stop, or direction is N/A; target RR cannot be evaluated.",
        },
    }
    diagnostic_reject = diagnostic_reject.model_copy(update={"strategy_diagnostics": diagnostics})

    display = build_symbol_display(diagnostic_reject)
    fields = display_fields(diagnostic_reject)

    assert display.failed_stage != "target_integrity"
    assert fields["failed_stage"] != "target_integrity"
    assert fields["display_bucket"] == "no_setup"
    assert fields["action_label"] != "Wait for target expansion"


def test_ranking_uses_setup_quality_priority_and_score() -> None:
    def quality_symbol(symbol: str, setup_quality) -> ScannerSymbolResult:
        return ScannerSymbolResult(
            symbol=symbol,
            status=ScannerPipelineStatus.SCANNED_NO_SETUP,
            status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
            setup_quality=setup_quality,
        )

    high = validate_setup_quality(
        {
            "setup_valid": True,
            "bias": "long",
            "rr_to_tp2": Decimal("3.5"),
            "sweep_passed": True,
            "confirmation_passed": True,
            "pullback_valid": True,
            "ob_or_fvg_valid": True,
            "fib_valid": True,
            "htf_2d_trend": "bullish",
            "mtf_12h_trend": "bullish",
            "trust_percentage": 90,
            "poc_available": True,
            "value_area_available": True,
            "derivatives_supports_trade": True,
            "derivatives_score": 90,
            "funding_status": "normal",
            "crowding_risk": "low",
            "risk_approved": True,
            "data_quality_score": Decimal("90"),
        }
    )
    lower = validate_setup_quality(
        {
            "setup_valid": True,
            "bias": "long",
            "rr_to_tp2": Decimal("2.1"),
            "sweep_passed": True,
            "confirmation_passed": True,
            "pullback_valid": True,
            "ob_or_fvg_valid": True,
            "fib_valid": True,
            "htf_2d_trend": "bullish",
            "mtf_12h_trend": "neutral",
            "trust_percentage": 76,
            "derivatives_supports_trade": "N/A",
            "risk_approved": True,
        }
    )
    watch = validate_setup_quality(
        {
            "setup_valid": False,
            "sweep_passed": True,
            "confirmation_passed": True,
            "pullback_valid": False,
            "rr_to_tp2": Decimal("3.0"),
            "first_failed_gate": "no_ob_or_fvg_zone",
            "gates_failed": ("no_ob_or_fvg_zone",),
        }
    )
    rejected = validate_setup_quality({"setup_valid": False, "first_failed_gate": "missing_confirmed_sweep"})
    data_issue = validate_setup_quality({"setup_valid": False, "first_failed_gate": "no_execution_candles"})

    ranked = rank_scan_results(
        (
            quality_symbol("DATAUSDT", data_issue),
            quality_symbol("WATCHUSDT", watch),
            quality_symbol("LOWERUSDT", lower),
            quality_symbol("REJECTUSDT", rejected),
            quality_symbol("HIGHUSDT", high),
        )
    )

    assert [item.symbol_result.symbol for item in ranked] == [
        "HIGHUSDT",
        "LOWERUSDT",
        "WATCHUSDT",
        "REJECTUSDT",
        "DATAUSDT",
    ]
    assert ranked[0].symbol_result.setup_quality.quality_state == SetupQualityState.HIGH_QUALITY_TRADE


def test_default_max_display_results_limits_to_ten() -> None:
    ranked = rank_scan_results(tuple(_valid_rank_result(f"VALID{index}USDT") for index in range(12)))
    visible = filter_ranked_results(ranked)

    assert len(visible) == 10


def test_valid_setup_display_label() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.IDEA_CREATED,
        status_history=(ScannerPipelineStatus.IDEA_CREATED,),
        strategy_diagnostics={
            "challenge": {
                "is_valid": True,
                "gates_passed": ("sweep", "bos_choch", "pullback_zone", "rr"),
                "rr_to_tp2": Decimal("3.1"),
            }
        },
        valid_strategy_modes=("challenge",),
    )

    display = build_symbol_display(symbol_result)

    assert display.display_status == "valid_setup"
    assert display.display_status_label == "🟢 VALID SETUP"
    assert display.setup_progress_passed == 4


def test_no_ob_or_fvg_after_sweep_and_confirmation_is_near_miss() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        strategy_diagnostics={
            "swing": {
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "passed",
                "pullback_zone_status": "failed",
                "rr_to_tp2": NA,
                "first_failed_gate": "no_ob_or_fvg_zone",
                "pullback_failure_reason": "No valid OB or FVG was found inside the 15m displacement impulse.",
            }
        },
        rejected_strategy_modes=("swing",),
    )

    display = build_symbol_display(symbol_result)

    assert display.display_status == "near_miss"
    assert display.display_status_label == "🟡 NEAR MISS"
    assert display.setup_progress_passed == 2
    assert display.failed_checks == ("Pullback zone", "RR")


def test_final_gate_failure_after_valid_pullback_is_near_miss() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        strategy_diagnostics={
            "swing": {
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "passed",
                "pullback_zone_status": "valid",
                "rr_to_tp2": Decimal("2.8"),
                "first_failed_gate": "trust_meter_below_minimum",
                "gates_passed": ("sweep", "bos_choch", "pullback_zone", "rr"),
                "gates_failed": ("trust_meter_below_minimum",),
            }
        },
        rejected_strategy_modes=("swing",),
    )

    display = build_symbol_display(symbol_result)

    assert display.display_status == "near_miss"
    assert display.display_status_label == "🟡 NEAR MISS"


def test_rr_failure_after_sweep_and_confirmation_is_near_miss() -> None:
    display = build_symbol_display(_near_miss_rank_result(failed_gate="rr_below_minimum"))

    assert display.display_status == "near_miss"
    assert display.display_bucket == "near_miss"
    assert display.failed_stage == "rr"


def test_no_setup_classification_for_early_core_gate_failure() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        strategy_diagnostics={
            "challenge": {
                "execution_sweep_status": "failed",
                "confirmation_structure_shift_status": "not_evaluated",
                "first_failed_gate": "missing_confirmed_sweep",
            }
        },
        rejected_strategy_modes=("challenge",),
    )

    display = build_symbol_display(symbol_result)

    assert display.display_status == "no_setup"
    assert display.display_status_label == "\u26aa REJECTED"
    assert display.display_bucket == "no_setup"
    assert display.failed_checks == ("15m sweep",)


def test_failed_m15_confirmation_is_not_near_miss() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        strategy_diagnostics={
            "challenge": {
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "failed",
                "first_failed_gate": "missing_confirmation_structure_shift",
                "gates_failed": ("missing_confirmation_structure_shift",),
                "confirmation_bos_choch_reason": "No 15m BOS/CHoCH close beyond the required LTF swing.",
            }
        },
        rejected_strategy_modes=("challenge",),
    )

    display = build_symbol_display(symbol_result)

    assert display.display_status == "no_setup"
    assert display.display_bucket == "no_setup"


def test_data_incomplete_classification_for_missing_required_market_data() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        strategy_diagnostics={
            "challenge": {
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": NA,
                "first_failed_gate": "missing_confirmation_candles",
                "confirmation_bos_choch_reason": "15m confirmation candles missing.",
            }
        },
        rejected_strategy_modes=("challenge",),
    )

    display = build_symbol_display(symbol_result)

    assert display.display_status == "data_issue"
    assert display.display_status_label == "\U0001f534 DATA ISSUE"
    assert display.display_bucket == "data_issue"
    assert display.short_reason == "15m confirmation candles missing."


def test_strategy_cli_flags_accepted() -> None:
    args = run_scan.parse_args(
        [
            "--strategy",
            "liquidity_grab_pullback",
            "--modes",
            "challenge",
            "swing",
            "scalp",
            "--aggressive-toggle",
            "--show-strategy-output",
            "--htf-timeframe",
            "2d",
            "--bias-timeframe",
            "12h",
            "--execution-timeframe",
            "15m",
            "--confirmation-timeframe",
            "5m",
            "--replay",
            "--replay-candles",
            "1000",
            "--same-candle-policy",
            "conservative",
            "--replay-max-hold-candles",
            "48",
            "--replay-max-fill-candles",
            "12",
            "--telegram-format",
        ]
    )

    assert args.strategy == "liquidity_grab_pullback"
    assert args.modes == ["challenge", "swing", "scalp"]
    assert args.aggressive_toggle is True
    assert args.show_strategy_output is True
    assert args.htf_timeframe == "2d"
    assert args.bias_timeframe == "12h"
    assert args.execution_timeframe == "15m"
    assert args.confirmation_timeframe == "5m"
    assert args.replay is True
    assert args.replay_candles == 1000
    assert args.same_candle_policy == "conservative"
    assert args.replay_max_hold_candles == 48
    assert args.replay_max_fill_candles == 12
    assert args.telegram_format is True


def test_replay_candles_above_binance_limit_clamps_with_diagnostic_warning() -> None:
    args = run_scan.parse_args(["--replay", "--replay-candles", "2000"])
    warnings: list[str] = []

    limit = run_scan._replay_primary_fetch_limit(args, warnings)

    assert limit == 500
    assert warnings == ["replay_candles limit clamped from 2000 to 500 for safe replay maximum 500."]


def test_output_json_writes_mocked_scanner_result(tmp_path, monkeypatch) -> None:
    output_path = tmp_path / "scan_output.json"
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(
        run_scan.main(
            [
                "--symbols",
                "BTCUSDT",
                "--output-json",
                str(output_path),
            ]
        )
    )

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    serialized = output_path.read_text(encoding="utf-8")
    assert payload["cache_stats"]["enabled"] is True
    assert payload["runtime_stats"]["total_runtime_seconds"] == 0.0
    assert payload["runtime_stats"]["completed_symbols"] == 1
    assert payload["resume_metadata"]["resume_from"] is None
    assert payload["results"][0]["symbol"] == "BTCUSDT"
    assert payload["results"][0]["runtime_seconds"] is None
    assert payload["results"][0]["timeout_status"] == "none"
    assert payload["results"][0]["candles_fetched"] == 250
    assert payload["results"][0]["rejection_reasons"] == ["No sweep, BOS, or CHoCH context was detected."]
    assert payload["results"][0]["strategy_name"] == "liquidity_grab_pullback"
    assert payload["results"][0]["volume_profile"]["source"] == VOLUME_PROFILE_SOURCE
    assert payload["results"][0]["volume_profile"]["poc"] == "80750"
    assert payload["results"][0]["volume_profile_source"] == VOLUME_PROFILE_SOURCE
    assert payload["results"][0]["derivatives_enrichment"]["funding_status"] == "normal"
    assert payload["results"][0]["derivatives_enrichment"]["price_oi_relationship"] == "long_building_or_breakout_participation"
    assert payload["results"][0]["derivatives_enrichment"]["derivatives_score"] == 90
    assert "derivatives_context_score" not in payload["results"][0]
    assert "derivatives_context_score" not in payload["results"][0]["derivatives_enrichment"]
    assert "api_key" not in serialized.lower()
    assert payload["results"][0]["formatted_strategy_output"].startswith("Challenge Setup")
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["gates_failed"] == [
        "missing_confirmation_structure_shift"
    ]
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["htf_timeframe"] == "2d"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["bias_timeframe"] == "12h"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["execution_timeframe"] == "15m"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["confirmation_timeframe"] == "15m"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["htf_2d_context_source"] == "synthetic_from_1d"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["candles_12h_count"] == 250
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["candles_15m_count"] == 250
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["candles_5m_count"] == 0
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["execution_sweep_status"] == "passed"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["confirmation_structure_shift_status"] == "failed"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["pullback_zone_status"] == "N/A"
    assert payload["results"][0]["strategy_diagnostics"]["challenge"]["rr_to_tp2"] == "N/A"
    assert (
        payload["results"][0]["strategy_diagnostics"]["challenge"]["confirmation_bos_choch_reason"]
        == "No 15m BOS/CHoCH close beyond the required LTF swing."
    )
    assert (
        payload["results"][0]["strategy_diagnostics"]["challenge"]["first_failed_gate"]
        == "missing_confirmation_structure_shift"
    )
    assert "candles_2d: N/A" in payload["results"][0]["strategy_missing_data"]
    assert payload["results"][0]["display_rank"] == 1
    assert payload["results"][0]["display_bucket"] == "no_setup"
    assert isinstance(payload["results"][0]["display_priority_score"], int)
    assert (
        payload["results"][0]["display_reason"]
        == "No 15m BOS/CHoCH close beyond the required LTF swing."
    )
    assert payload["results"][0]["hidden_by_default"] is True
    assert payload["results"][0]["failed_stage"] == "structure"
    assert payload["results"][0]["display_status"] == "no_setup"
    assert payload["results"][0]["display_status_label"] == "\u26aa REJECTED"
    assert payload["results"][0]["setup_progress_total"] == 4
    assert payload["results"][0]["setup_progress_passed"] == 1
    assert payload["results"][0]["passed_checks"] == ["15m sweep"]
    assert payload["results"][0]["failed_checks"] == ["15m BOS/CHoCH"]
    assert payload["results"][0]["short_reason"] == "No 15m BOS/CHoCH close beyond the required LTF swing."
    assert payload["results"][0]["action_label"] == "Wait for confirmation"
    assert payload["results"][0]["near_miss_intelligence"]["primary_failed_gate"] == (
        "missing_confirmation_structure_shift"
    )
    assert payload["results"][0]["near_miss_intelligence"]["action_label"] == "Wait for confirmation"
    assert payload["results"][0]["setup_quality"]["quality_state"] == "REJECTED_NO_EDGE"
    assert payload["results"][0]["setup_quality"]["quality_grade"] == "Reject"
    assert payload["results"][0]["setup_quality"]["action_label"] == "Wait for confirmation"
    assert payload["results"][0]["setup_quality"]["decision_reason"] == (
        "Sweep passed but 15m BOS/CHoCH confirmation is missing."
    )


def test_replay_output_json_includes_replay_result(tmp_path, monkeypatch) -> None:
    output_path = tmp_path / "scan_output.json"
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    async def fake_run_replay(args, watchlist, scanner_config, cache):
        return _fake_replay_summary()

    monkeypatch.setattr(run_scan, "_run_replay", fake_run_replay)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--replay", "--output-json", str(output_path)]))

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["replay_result"]["strategy"] == "Liquidity Grab Pullback"
    assert payload["replay_result"]["stats"]["total_setups"] == 1
    assert payload["replay_result"]["symbols"][0]["sample_size_warning"] == "low_sample_size"
    assert payload["backtest_summary"]["setups_found"] == 1
    assert "per_symbol_stats" in payload
    assert "per_mode_stats" in payload
    assert "individual_setup_results" in payload


def test_live_symbol_historical_edge_match_updates_json_fields() -> None:
    symbol_result = _valid_rank_result("BTCUSDT")
    condition_key = run_scan._condition_key_for_symbol_result(symbol_result)
    report = build_edge_analytics_report(
        (
            EdgeAnalyticsRecord(condition_key=condition_key, filled=True, tp1_hit=True, r_multiple=Decimal("1")),
            EdgeAnalyticsRecord(condition_key=condition_key, filled=True, tp1_hit=True, r_multiple=Decimal("2")),
        ),
        min_sample=2,
    )

    updated = run_scan._apply_edge_analytics_to_symbol(symbol_result, report)

    assert updated.confidence_label == "HIGH CONFIDENCE"
    assert updated.expectancy_metrics["expectancy"] == "1.50000000"
    assert updated.historical_match_summary["matched"] is True
    assert updated.historical_match_summary["matching_sample_size"] == 2
    assert updated.edge_analytics["condition_key"]["symbol"] == "BTCUSDT"


def test_edge_export_json_writes_phase_27_payload(tmp_path) -> None:
    output_path = tmp_path / "edge.json"
    condition_key = condition_key_from_diagnostics(
        symbol="BTCUSDT",
        mode="swing",
        diagnostics={"bias": "long", "htf_2d_trend": "bullish", "rr_to_tp2": Decimal("3.2")},
        readiness_score=90,
    )
    report = build_edge_analytics_report(
        (
            EdgeAnalyticsRecord(condition_key=condition_key, filled=True, tp1_hit=True, r_multiple=Decimal("1")),
            EdgeAnalyticsRecord(condition_key=condition_key, filled=True, tp1_hit=True, r_multiple=Decimal("2")),
        ),
        min_sample=2,
    )

    run_scan._write_edge_json(output_path, report)

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert "edge_analytics" in payload
    assert "expectancy_metrics" in payload
    assert payload["confidence_label"] == "HIGH CONFIDENCE"


def test_backtest_output_json_writes_phase_26_payload(tmp_path, monkeypatch) -> None:
    output_path = tmp_path / "backtest_output.json"
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    async def fake_run_replay(args, watchlist, scanner_config, cache):
        return _fake_replay_summary()

    monkeypatch.setattr(run_scan, "_run_replay", fake_run_replay)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--backtest-output-json", str(output_path)]))

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["backtest_summary"]["strategy"] == "Liquidity Grab Pullback"
    assert payload["backtest_summary"]["setups_found"] == 1
    assert payload["per_symbol_stats"]["BTCUSDT"]["total_setups"] == 1
    assert "individual_setup_results" in payload


def test_replay_cli_output_includes_replay_summary(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    async def fake_run_replay(args, watchlist, scanner_config, cache):
        return _fake_replay_summary()

    monkeypatch.setattr(run_scan, "_run_replay", fake_run_replay)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--replay", "--show-no-setups"]))

    captured = capsys.readouterr()
    assert "Candle Craft Replay" in captured.out
    assert "Replay edge: mixed" in captured.out
    assert "Sample size warning: low_sample_size" in captured.out


def test_normal_scanner_does_not_run_replay_when_flag_is_absent(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    async def fail_run_replay(args, watchlist, scanner_config, cache):
        raise AssertionError("replay should not run")

    monkeypatch.setattr(run_scan, "_run_replay", fail_run_replay)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--show-no-setups"]))

    captured = capsys.readouterr()
    assert "Candle Craft Scanner" in captured.out
    assert "Candle Craft Replay" not in captured.out


def test_show_strategy_output_prints_formatted_output(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--show-no-setups", "--show-strategy-output"]))

    captured = capsys.readouterr()
    assert "BTCUSDT Candle Craft strategy output:" in captured.out
    assert "Challenge: No valid challenge setup." in captured.out
    assert "Swing: No valid swing setup." in captured.out
    assert "Scalp: No valid scalp setup." in captured.out


def test_show_strategy_output_with_telegram_format_prints_clean_message(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(
        run_scan.main(
            [
                "--symbols",
                "BTCUSDT",
                "--diagnostics-level",
                "summary",
                "--show-no-setups",
                "--show-strategy-output",
                "--telegram-format",
            ]
        )
    )

    captured = capsys.readouterr()
    assert "BTCUSDT Candle Craft strategy output:" in captured.out
    assert "🐺🟠 NO TRADE — BTCUSDT" in captured.out
    assert "The wolf is watching, but not entering." in captured.out
    assert "Reason: Sweep passed but 15m BOS/CHoCH confirmation is missing." in captured.out
    assert "Candle Craft | Signal. Structure. Execution." in captured.out
    assert "Challenge: No valid challenge setup." not in captured.out


def test_display_compact_prints_dashboard_and_one_line_result(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--display", "compact", "--show-no-setups"]))

    captured = capsys.readouterr()
    assert "Candle Craft Scanner" in captured.out
    assert "#1 BTCUSDT — REJECTED_NO_EDGE" in captured.out
    assert "Reject" in captured.out
    assert "Wait for confirmation" in captured.out
    assert "Progress 1/4" not in captured.out
    assert "Gate: missing_confirmation_structure_shift" not in captured.out
    assert "2D HTF:" not in captured.out


def test_default_display_hides_no_setups(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--display", "compact"]))

    captured = capsys.readouterr()
    assert "⚪ Hidden rejected/no-setup symbols: 1" in captured.out
    assert "BTCUSDT — REJECTED" not in captured.out


def test_dashboard_includes_phase_20_cache_and_error_counts() -> None:
    config = ScannerRunConfig.model_validate(
        {
            "symbols": ["BTCUSDT", "FAILUSDT"],
            "exchange": "binance",
            "account_equity": Decimal("1000"),
            "risk_per_trade_pct": Decimal("1"),
        }
    )
    result = ScannerRunResult(
        config=config,
        results=(
            _no_setup_rank_result("BTCUSDT"),
            ScannerSymbolResult(
                symbol="FAILUSDT",
                status=ScannerPipelineStatus.SCAN_ERROR,
                status_history=(ScannerPipelineStatus.SCAN_ERROR,),
                error_message="mocked failure",
                rejection_reason="mocked failure",
                rejection_stage="scanner",
                rejection_reasons=("mocked failure",),
            ),
        ),
        scanned_symbols=2,
        failed_symbols=1,
        trade_ideas_created=0,
        dry_run_alerts_created=0,
        journal_entries_created=0,
        cache_stats={"hits": 3, "misses": 5},
    )

    text = run_scan.format_scan_dashboard(result)

    assert "Symbols scanned: 2" in text
    assert "Completed: 1" in text
    assert "Runtime:" in text
    assert "Average per symbol:" in text
    assert "Slowest symbol:" in text
    assert "Timeouts:" in text
    assert "Skipped/errored: 1" in text
    assert "No setup: 1" in text
    assert "Scan errors: 1" in text
    assert "Cache hits: 3" in text
    assert "Cache misses: 5" in text


def test_retry_warnings_hidden_in_normal_mode(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", RetryDiagnosticsScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "WARNUSDT", "--display", "compact"]))

    captured = capsys.readouterr()
    assert "Data warnings: 1 optional endpoint warnings." in captured.out
    assert "Retry diagnostics:" not in captured.out
    assert "binance_futures GET /fapi/v1/fundingRate" not in captured.out
    assert "mocked retry failure" not in captured.out


def test_retry_details_visible_in_full_diagnostics(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", RetryDiagnosticsScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "WARNUSDT", "--diagnostics-level", "full"]))

    captured = capsys.readouterr()
    assert "Retry diagnostics:" in captured.out
    assert "binance_futures GET /fapi/v1/fundingRate" in captured.out
    assert "attempt 1/3" in captured.out


def test_json_preserves_retry_and_optional_warning_diagnostics(tmp_path, monkeypatch) -> None:
    output_path = tmp_path / "scan_output.json"
    monkeypatch.setattr(run_scan, "ScannerRunner", RetryDiagnosticsScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "WARNUSDT", "--output-json", str(output_path)]))

    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["retry_diagnostics"][0]["operation"] == "binance_futures GET /fapi/v1/fundingRate"
    assert payload["retry_diagnostics"][0]["error_type"] == "ExchangeRateLimitError"
    assert payload["results"][0]["derivatives_warnings"] == [
        "funding_rate unavailable from public endpoint: mocked retry failure"
    ]


def test_bucket_filter_reveals_selected_no_setup_bucket(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--display", "compact", "--bucket-filter", "no_setup"]))

    captured = capsys.readouterr()
    assert "#1 BTCUSDT — REJECTED_NO_EDGE" in captured.out


def test_display_normal_prints_premium_card(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--display", "normal", "--show-no-setups"]))

    captured = capsys.readouterr()
    assert "Candle Craft Scanner" in captured.out
    assert "Strategy: Liquidity Grab Pullback" in captured.out
    assert "Timeframes: 1D → 12H → 4H → 15m → 15m" in captured.out
    assert "🟢 Valid setups: 0" in captured.out
    assert "⚪ Hidden rejected/no-setup symbols: 0" in captured.out
    assert "Phase 12 Scanner Runner" not in captured.out
    assert "#1 ⚪ BTCUSDT — REJECTED" in captured.out
    assert "• Bucket: ⚪ REJECTED" in captured.out
    assert "• Mode(s): rejected challenge, swing, scalp" in captured.out
    assert "• HTF/Bias/Execution:" in captured.out
    assert "• Quality: REJECTED_NO_EDGE | Grade: Reject | Score:" in captured.out
    assert "• Edge:" in captured.out
    assert "• Risk:" in captured.out
    assert "• Action: Wait for confirmation" in captured.out
    assert "• Reason: Sweep passed but 15m BOS/CHoCH confirmation is missing." in captured.out
    assert "📍 Context" in captured.out
    assert "• 2D HTF: Bearish" in captured.out
    assert "• 12H Bias: Neutral" in captured.out
    assert "• Volume Profile: POC 80,750 | VAH 81,200 | VAL 80,100" in captured.out
    assert "• Derivatives: Funding normal | OI rising | Crowding low" in captured.out
    assert "✅ Passed" in captured.out
    assert "• 15m sweep detected" in captured.out
    assert "• Context score: 90" in captured.out
    assert "Derivatives score:" not in captured.out
    assert "❌ Failed" in captured.out
    assert "• 15m BOS/CHoCH: failed" in captured.out
    assert "📊 Setup Progress: 1/4" in captured.out
    assert "🧠 Reason" in captured.out
    assert "🎯 Action" in captured.out
    assert "Wait for confirmation" in captured.out


def test_display_full_preserves_detailed_diagnostics(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--display", "full", "--show-no-setups"]))

    captured = capsys.readouterr()
    assert "Strategy diagnostics:" in captured.out
    assert "challenge 2D context: synthetic from 1D" in captured.out
    assert "challenge 12H bias: direct" in captured.out
    assert "challenge POC: 80750" in captured.out
    assert "challenge 15m execution sweep: passed" in captured.out
    assert "challenge 15m confirmation BOS/CHoCH: failed" in captured.out
    assert "challenge Pullback Zone: N/A | OB/FVG: N/A | Fib: N/A | RR: N/A" in captured.out
    assert "Derivatives enrichment:" in captured.out
    assert "Derivatives context score: 90" in captured.out
    assert "Setup quality:" in captured.out
    assert "State: REJECTED_NO_EDGE" in captured.out


def test_pullback_rejection_normal_formatting_is_readable() -> None:
    text = run_scan._pullback_normal_text(
        {
            "pullback_zone_status": "failed",
            "selected_zone_type": NA,
            "fib_alignment_status": "pullback_too_deep",
            "rr_to_tp2": NA,
            "first_failed_gate": "pullback_too_deep",
            "pullback_failure_reason": "Pullback tagged beyond 0.786 before entry.",
        }
    )

    assert text == (
        "Pullback:\n"
        "Status: failed\n"
        "OB/FVG: N/A\n"
        "Fib: pullback_too_deep\n"
        "RR: N/A"
    )


def test_normal_block_prints_single_failed_gate_reason_for_pullback() -> None:
    symbol_result = ScannerSymbolResult(
        symbol="BTCUSDT",
        status=ScannerPipelineStatus.SCANNED_NO_SETUP,
        status_history=(ScannerPipelineStatus.SCANNED_NO_SETUP,),
        strategy_diagnostics={
            "swing": {
                "htf_2d_trend": "bullish",
                "htf_2d_context_source": "synthetic_from_1d",
                "mtf_12h_trend": "bullish",
                "execution_sweep_status": "passed",
                "confirmation_structure_shift_status": "passed",
                "pullback_zone_status": "failed",
                "pullback_calculation_timeframe": "15m",
                "selected_zone_type": "N/A",
                "fib_alignment_status": "N/A",
                "rr_to_tp2": "N/A",
                "first_failed_gate": "no_ob_or_fvg_zone",
                "pullback_failure_reason": "No valid OB or FVG was found inside the 15m displacement impulse.",
                "sweep_diagnostics": "passed: bullish sweep at candle 30; magnitude 5 (0.5 ATR).",
            }
        },
        rejected_strategy_modes=("swing",),
    )

    text = run_scan._format_symbol_normal_block(symbol_result)

    assert text.count("Failed gate: no_ob_or_fvg_zone") == 1
    assert text.count("Reason") == 1
    assert "Reject: no_ob_or_fvg_zone" not in text
    assert "No valid OB or FVG was found inside the 15m displacement impulse." in text
    assert "🟡 BTCUSDT — NEAR MISS" in text
    assert "Needs next:" in text
    assert "Action: Watchlist only" in text


def test_verbose_maps_to_full_diagnostics(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(run_scan.main(["--symbols", "BTCUSDT", "--verbose", "--show-no-setups"]))

    captured = capsys.readouterr()
    assert "Strategy diagnostics:" in captured.out
    assert "challenge 15m confirmation BOS/CHoCH: failed" in captured.out


def test_diagnostics_level_overrides_verbose(monkeypatch, capsys) -> None:
    monkeypatch.setattr(run_scan, "ScannerRunner", FakeScannerRunner)

    asyncio.run(
        run_scan.main(
            [
                "--symbols",
                "BTCUSDT",
                "--verbose",
                "--diagnostics-level",
                "summary",
                "--display",
                "compact",
                "--show-no-setups",
            ]
        )
    )

    captured = capsys.readouterr()
    assert "BTCUSDT — REJECTED_NO_EDGE" in captured.out
    assert "Strategy diagnostics:" not in captured.out


@pytest.mark.parametrize(
    ("telegram_args", "lifecycle_selected", "legacy_local_selected"),
    (
        pytest.param(("--telegram-manual-signals",), True, False, id="manual"),
        pytest.param(("--telegram-live-alerts", "true"), True, False, id="legacy-live-selector"),
        pytest.param(
            ("--telegram-manual-signals", "--telegram-live-alerts", "true"),
            True,
            False,
            id="both",
        ),
        pytest.param((), False, True, id="local-dry-run"),
    ),
)
def test_telegram_watch_route_selection_is_explicit(
    telegram_args: tuple[str, ...],
    lifecycle_selected: bool,
    legacy_local_selected: bool,
) -> None:
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--watch", *telegram_args])

    assert run_scan._telegram_lifecycle_public_delivery_enabled(args) is lifecycle_selected
    assert run_scan._legacy_watch_activation_delivery_enabled(args) is legacy_local_selected


def test_telegram_manual_lifecycle_label_does_not_say_dry_run_when_enabled(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_SIGNALS_ENABLED", "true")
    monkeypatch.setenv("LOCAL_MANUAL_MODE", "true")
    monkeypatch.setenv("ORDER_EXECUTION_ENABLED", "false")
    args = run_scan.parse_args(["--symbols", "BTCUSDT", "--telegram-manual-signals"])

    label = run_scan._telegram_manual_lifecycle_status_label(args)

    assert label == "enabled"
    assert "dry-run" not in label


def test_telegram_admin_draft_label_reports_disabled_dry_run(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_ADMIN_ENABLED", "false")
    monkeypatch.setenv("TELEGRAM_DRY_RUN", "true")
    monkeypatch.setenv("ORDER_EXECUTION_ENABLED", "false")

    assert run_scan._telegram_admin_draft_status_label() == "disabled/dry-run"


def test_telegram_admin_draft_label_uses_admin_reports_flag(monkeypatch) -> None:
    monkeypatch.setenv("TELEGRAM_ADMIN_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_ADMIN_REPORTS_ENABLED", "false")
    monkeypatch.setenv("TELEGRAM_DRY_RUN", "false")
    monkeypatch.setenv("ORDER_EXECUTION_ENABLED", "false")

    assert run_scan._telegram_admin_draft_status_label() == "disabled"


def test_telegram_manual_lifecycle_summary_output(capsys) -> None:
    run_scan._print_telegram_manual_lifecycle_summary(
        run_scan.TelegramLifecycleDeliverySummary(
            sent=1,
            duplicate=2,
            blocked=3,
            blocked_repeat=4,
            failed=5,
        )
    )

    captured = capsys.readouterr()
    assert "Telegram manual lifecycle summary:" in captured.out
    assert "- sent: 1" in captured.out
    assert "- duplicates skipped: 2" in captured.out
    assert "- blocked: 3" in captured.out
    assert "- blocked repeats compacted: 4" in captured.out
    assert "- failed: 5" in captured.out
