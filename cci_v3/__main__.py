"""python -m cci_v3: one finite scan, exact evidence replay, or archive research."""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
import time
import zipfile
import zlib
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .feed import acquire
from .market import DataIssue, number
from .research import study
from .shadow import canonical, open_store, record, replay


def utc_midnight(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC).timestamp()) * 1000


def main(args=None) -> int:
    parser = argparse.ArgumentParser(description="CCI V3 • shadow research only")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("scan", "replay", "previews"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--store", required=True, type=Path, help="directory for the V3 shadow ledger only")
        if name == "scan":
            cmd.add_argument("symbols", nargs="+")
    study_cmd = commands.add_parser("study")
    study_cmd.add_argument("symbol")
    study_cmd.add_argument("--archives", type=Path, required=True)
    study_cmd.add_argument("--months", nargs="+", required=True)
    study_cmd.add_argument("--start", type=utc_midnight, required=True)
    study_cmd.add_argument("--end", type=utc_midnight, required=True)
    study_cmd.add_argument("--tick-proxy", required=True)
    study_cmd.add_argument("--daily-break", action="store_true", help="separate research hypothesis only")
    opt = parser.parse_args(args)
    try:
        if opt.command == "study":
            print(canonical(study(opt.archives, opt.symbol, opt.months, opt.start, opt.end,
                                  number(opt.tick_proxy), daily_break=opt.daily_break)))
            return 0
        with closing(open_store(opt.store, readonly=opt.command != "scan")) as db:
            if opt.command == "scan":
                started = time.monotonic()
                summary = record(db, asyncio.run(acquire(opt.symbols)))
                summary["elapsed_s"] = round(time.monotonic() - started, 3)
                print(canonical(summary))
                return 0 if summary["status"] in {"NO_NEW_CLOSE", "EVALUATED"} else 1
            if opt.command == "replay":
                result = replay(db)
                print(canonical(result))
                return 0 if result["verified"] else 1
            print(canonical([{"id": key, "text": text} for key, text in
                             db.execute("SELECT id, body FROM previews ORDER BY cutoff DESC, id LIMIT 50")]))
            return 0
    except (ValueError, KeyError, OSError, sqlite3.Error, zipfile.BadZipFile, zlib.error) as exc:
        print(canonical({"status": "FAILED", "reason": str(exc) if isinstance(exc, DataIssue)
                         else type(exc).__name__}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
