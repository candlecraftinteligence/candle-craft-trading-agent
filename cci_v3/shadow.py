"""Append-only shadow evidence, reproducible decisions and local Telegram previews."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import zlib
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from . import VERSION
from .feed import Batch
from .market import M15, DataIssue, Snapshot
from .strategy import CONFIRMATIONS, LEVELS, ROUND_TRIP, RR_FLOOR, Decision, decisions

APP_ID = 0x43434933
SCHEMA = """
CREATE TABLE scans(
 symbol TEXT NOT NULL, cutoff INTEGER NOT NULL, version TEXT NOT NULL,
 fingerprint TEXT NOT NULL, source_sha TEXT NOT NULL, source BLOB NOT NULL,
 decisions TEXT NOT NULL, PRIMARY KEY(symbol,cutoff,version)
);
CREATE TABLE previews(
 id TEXT PRIMARY KEY, symbol TEXT NOT NULL, cutoff INTEGER NOT NULL, body TEXT NOT NULL
);
CREATE TABLE receipts(
 id INTEGER PRIMARY KEY, summary TEXT NOT NULL, timings TEXT NOT NULL
);
"""


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"), allow_nan=False)


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def open_store(directory: Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Fixed private filename. Refuse an unrelated database before any write."""
    path = directory / "cci-v3-shadow-v1.sqlite3"
    if path.is_symlink():
        raise DataIssue("unsafe_store")
    if not path.exists() and not readonly:
        directory.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=False, mode=0o600)
        db = sqlite3.connect(path)
        try:
            db.executescript(f"BEGIN; PRAGMA application_id={APP_ID};" + SCHEMA + "COMMIT;")
        finally:
            db.close()
    uri = path.resolve().as_uri()
    with_mode = "ro" if readonly else "rw"
    db = sqlite3.connect(f"{uri}?mode={with_mode}", uri=True)
    if db.execute("PRAGMA application_id").fetchone()[0] != APP_ID:
        db.close()
        raise DataIssue("foreign_store")
    return db


def telegram_preview(d: Decision, cutoff: int) -> str | None:
    """Plain-text body only. No token, chat, bot polling or network capability."""
    if not isinstance(d, Decision):
        return None
    p = d.plan
    times = d.confirmations
    if d.state != "CONFIRMED" or not p or not d.touched_at or d.at != cutoff:
        return None
    if not times or not (d.sweep_end < p.shifted_at < d.touched_at <= times[0]):
        return None
    if (len(times) != CONFIRMATIONS or times[-1] != cutoff
            or any(t % M15 for t in (d.sweep_end, p.shifted_at, d.touched_at, *times))
            or any(b - a != M15 for a, b in zip(times, times[1:]))):
        return None
    risk = p.direction * (p.entry - p.stop)
    reward = p.direction * (p.target - p.entry)
    cost = ROUND_TRIP * p.entry
    if (p.direction not in (-1, 1) or p.ratio not in LEVELS or min(p.entry, p.stop, p.target) <= 0
            or risk <= 0 or p.rr < RR_FLOOR or (reward - cost) / (risk + cost) != p.rr):
        return None
    side = "LONG" if p.direction == 1 else "SHORT"
    when = datetime.fromtimestamp(cutoff / 1000, UTC).isoformat()
    return (
        f"CCI V3 | SHADOW ONLY | {d.symbol} {side}\n"
        f"Closed {when} | {p.zone} | Fib {p.ratio:.3f} | 3/3\n"
        f"Future retest {p.entry} | Invalidation / SL {p.stop} | Target {p.target}\n"
        f"Model RR {p.rr:.2f} after assumed 12 bps, funding N/A.\n"
        "No fill assumed. Risk of loss. Research only."
    )


def encode(raw: dict):
    snapshot = Snapshot.parse(raw)
    # Exclude mutable exchange metadata unrelated to the decision and receipt clocks.
    key = [VERSION, snapshot.symbol, snapshot.cutoff, snapshot.tick, raw["15m"], raw["4h"]]
    return snapshot, digest(canonical(key).encode()), decisions(snapshot)


def record(db: sqlite3.Connection, batch: Batch) -> dict:
    summary = {"version": VERSION, "mode": "SHADOW_ONLY", "cutoff": batch.cutoff,
               "requested": len(batch.inputs) + len(batch.errors), "evaluated": 0,
               "duplicates": 0, "issues": dict(batch.errors), "preview_ids": [], "by_symbol": {}}
    counts = Counter()
    with db:
        db.execute("BEGIN IMMEDIATE")
        for symbol, raw in sorted(batch.inputs.items()):
            snapshot, fingerprint, events = encode(raw)
            if snapshot.symbol != symbol or snapshot.cutoff != batch.cutoff:
                raise DataIssue("input_identity_mismatch")
            cutoff = snapshot.cutoff
            prior = db.execute(
                "SELECT cutoff,fingerprint,decisions FROM scans WHERE symbol=? AND version=? ORDER BY cutoff DESC LIMIT 1",
                (symbol, VERSION),
            ).fetchone()
            if prior and prior[0] >= cutoff:
                if prior[:2] == (cutoff, fingerprint):
                    summary["duplicates"] += 1
                else:
                    summary["issues"][symbol] = "conflicting_or_old_input"
                continue
            if prior:
                previous = {e["sweep_end"]: e for e in json.loads(prior[2]) if e["plan"]}
                if any(e.sweep_end in previous and
                       canonical(asdict(e.plan) if e.plan else None) != canonical(previous[e.sweep_end]["plan"])
                       for e in events):
                    summary["issues"][symbol] = "plan_revision"
                    continue
            if any(e.state == "CONFIRMED" and db.execute(
                "SELECT 1 FROM previews WHERE id=?", (e.key,)
            ).fetchone() for e in events):
                summary["issues"][symbol] = "conflicting_confirmation"
                continue
            payload = canonical(raw).encode()
            db.execute("INSERT INTO scans VALUES(?,?,?,?,?,?,?)", (
                symbol, cutoff, VERSION, fingerprint, digest(payload), zlib.compress(payload),
                canonical([asdict(e) for e in events]),
            ))
            summary["evaluated"] += 1
            summary["by_symbol"][symbol] = [[e.state, e.reason] for e in events]
            counts.update(e.reason for e in events)
            for event in events:
                body = telegram_preview(event, cutoff)
                if body is not None:
                    db.execute("INSERT INTO previews VALUES(?,?,?,?)", (event.key, symbol, cutoff, body))
                    summary["preview_ids"].append(event.key)
        summary["event_reasons"] = dict(counts)
        if summary["issues"]:
            status = "PARTIAL" if summary["evaluated"] else "FAILED"
        elif not summary["evaluated"]:
            status = "NO_NEW_CLOSE" if summary["duplicates"] else "EMPTY"
        else:
            status = "EVALUATED"
        summary["status"] = status
        db.execute("INSERT INTO receipts(summary,timings) VALUES(?,?)",
                   (canonical(summary), canonical(batch.timings)))
    return summary


def replay(db: sqlite3.Connection) -> dict:
    checked = 0
    expected = {}
    for symbol, cutoff, version, fingerprint, sha, blob, encoded in db.execute("SELECT * FROM scans"):
        payload = zlib.decompress(blob)
        if digest(payload) != sha or version != VERSION:
            raise DataIssue("source_or_version_mismatch")
        snapshot, actual, events = encode(json.loads(payload))
        if (symbol, cutoff, fingerprint, encoded) != (
            snapshot.symbol, snapshot.cutoff, actual, canonical([asdict(e) for e in events])
        ):
            raise DataIssue("replay_mismatch")
        for event in events:
            if (body := telegram_preview(event, cutoff)) is not None:
                expected[event.key] = (symbol, cutoff, body)
        checked += 1
    if expected != {key: (s, t, body) for key, s, t, body in db.execute("SELECT * FROM previews")}:
        raise DataIssue("preview_mismatch")
    return {"verified": checked, "previews": len(expected), "status": "MATCH" if checked else "EMPTY"}
