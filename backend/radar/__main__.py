"""Run with python3.12 -m radar from the backend directory."""
import argparse
from datetime import datetime, timezone
import json
import logging
import signal
import sqlite3
import os
from pathlib import Path

from . import api, backfill, collector, monitor, recovery
from .data.history import KEYS
from .macro import calendar_sync
from .macro.catalog import NEW_KEYS, RELEASE_KEYS


def main():
    parser = argparse.ArgumentParser(prog="radar")
    parser.add_argument("--data", type=Path, default=Path(os.getenv("RADAR_DATA", "var")))
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Serve the read-only API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--static", type=Path, help="Optional frontend build directory")
    serve.add_argument("--mode", choices=["live","demo","offline"], default="live")
    job = sub.add_parser("collect", help="Update public metrics and the equity universe")
    job.add_argument("--once", action="store_true")
    job.add_argument("--macro-only", action="store_true", help="Skip the equity universe")
    job.add_argument("--interval", type=int, default=900, help="Seconds between schedule checks (minimum 60)")
    job.add_argument("--recover-history", action="store_true",
                     help="Back up SQLite and refill recent history on startup and daily")
    sub.add_parser("verify-backup", help="Test the most recent local backup in isolation")
    sub.add_parser("audit", help="Report 30-day history gaps without changing data")
    sub.add_parser("sync-calendar", help="Refresh and validate official release schedules")
    load = sub.add_parser("import", help="Import raw, dated call quotes")
    load.add_argument("csv", type=Path)
    history = sub.add_parser("backfill", help="Backfill dated EOD metric history")
    history.add_argument("--days", type=int, default=30, choices=(30, 90, 365))
    history.add_argument("--v2-only", action="store_true", help="Backfill only the 23 V2 macro metrics")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    root = args.data.expanduser().resolve()
    if args.command == "serve":
        static = args.static.resolve() if args.static else None
        if static and not (static / "index.html").is_file():
            parser.error("Build the dashboard before using --static")
        api.serve(root, args.mode, args.host, args.port, static)
        return
    raw = os.getenv("RADAR_SYMBOLS")
    symbols = [s.strip() for s in raw.split(",")] if raw else None
    if args.command == "verify-backup":
        print(json.dumps(recovery.verify(root, datetime.now(timezone.utc)), indent=2))
    elif args.command == "audit":
        print(json.dumps(monitor.audit(root, datetime.now(timezone.utc)), indent=2))
    elif args.command == "sync-calendar":
        result = calendar_sync.sync(root, datetime.now(timezone.utc), force=True)
        print(json.dumps(result, indent=2))
        if any(item["status"] == "rejected" for item in result["results"].values()):
            raise SystemExit(1)
    elif args.command == "import":
        print("Imported observations:", collector.ingest(root, args.csv, symbols))
    elif args.command == "backfill":
        start, end, expected, counts = backfill.run(root, datetime.now(timezone.utc), args.days, symbols,
                                                    v2_only=args.v2_only)
        print(f"{start} – {end} ({expected} NYSE sessions)")
        for key in NEW_KEYS if args.v2_only else KEYS:
            if key in RELEASE_KEYS:
                print(f"{key}: {counts.get(key, 0)} releases")
            else:
                print(f"{key}: {counts.get(key, 0)}/{expected}")
    else:
        if args.interval < 60:
            parser.error("--interval must be at least 60 seconds")
        if args.once and args.recover_history:
            parser.error("--recover-history requires a continuous collector")
        def request_stop(_signal, _frame):
            # Unwind the active SQLite context and wake the collector even when it is idle.
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            raise KeyboardInterrupt

        # Leave Ctrl-C's existing KeyboardInterrupt behavior intact.
        previous = signal.signal(signal.SIGTERM, request_stop)
        try:
            collector.run(root, symbols, args.interval, args.once, args.macro_only,
                          recover_history=args.recover_history)
        except KeyboardInterrupt:
            logging.info("Collector stopped")
        finally:
            signal.signal(signal.SIGTERM, previous)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except BlockingIOError:
        raise SystemExit("Another collector or import is running")
    except (OSError, ValueError, sqlite3.Error) as error:
        raise SystemExit(str(error))
