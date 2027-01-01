"""Equity history and publication evidence in the caller's SQLite database."""
import csv
import hashlib
from itertools import groupby
import json

from .reference import SERIES, FIELDS, solve_reference



def initialize(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS equity_pool(
            name TEXT, session TEXT, version TEXT, members TEXT, attempted_at TEXT, reason TEXT,
            PRIMARY KEY(name, session))""")
        db.execute("""CREATE TABLE IF NOT EXISTS equity_iv(
            symbol TEXT, series TEXT, session TEXT, iv REAL, evidence TEXT, digest TEXT, conflict TEXT,
            PRIMARY KEY(symbol, series, session))""")
        db.execute("""CREATE TABLE IF NOT EXISTS equity_breadth(
            symbol TEXT, session TEXT, above INTEGER, source TEXT, closes TEXT,
            PRIMARY KEY(symbol,session))""")


def pool_record(db, name, day, symbols, now, reason):
    encoded = json.dumps(symbols)
    version = hashlib.sha256(encoded.encode()).hexdigest()
    with db:
        db.execute("INSERT OR REPLACE INTO equity_pool VALUES (?,?,?,?,?,?)",
                   (name, str(day), version, encoded, now.isoformat() if now else None, reason))


def save_breadth(db, symbol, day, closes, source):
    if len(closes) != 50:
        raise ValueError("50 completed sessions required")
    above = closes[0] > sum(closes)/50
    with db:
        db.execute("INSERT OR REPLACE INTO equity_breadth VALUES (?,?,?,?,?)",
                   (symbol, str(day), above, source, json.dumps(closes)))


def save_iv(db, record):
    legs = record["legs"]
    evidence = json.dumps(legs, sort_keys=True)
    stable = [{k: v for k, v in row.items() if k != "retrieved_at"} for row in legs]
    digest = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
    key = (record["symbol"], SERIES, record["session"])
    count = db.execute("INSERT OR IGNORE INTO equity_iv VALUES (?,?,?,?,?,?,NULL)",
                       (*key, record["iv"], evidence, digest)).rowcount
    if not count:
        db.execute("""UPDATE equity_iv SET conflict = ?
            WHERE symbol=? AND series=? AND session=? AND digest<>? AND conflict IS NULL""",
                   (evidence, *key, digest))
    return count


def import_csv(db, path, now, *, reconcile=None):
    """Read contiguous raw rows per (symbol, session). Any invalid group rolls back the file."""
    initialize(db)
    inserted = 0
    with path.open(newline="", encoding="utf-8-sig") as stream, db:
        reader = csv.DictReader(stream)
        if sorted(reader.fieldnames or []) != sorted(FIELDS):
            raise ValueError("expected raw quote CSV header: " + ",".join(FIELDS))
        for _, group in groupby(reader, key=lambda r: (r["symbol"], r["session"])):
            try:
                rows = {}
                for row in group:
                    if None in row or None in row.values():
                        raise ValueError("incomplete CSV row")
                    if rows.setdefault(row["contract"], row) != row:
                        raise ValueError("conflicting rows for one contract")
                    if len(rows) > 20000:
                        raise ValueError("too many quotes for one session")
                record = solve_reference(rows.values(), now)
                inserted += save_iv(db, record)
            except (ValueError, TypeError, OverflowError) as exc:
                raise ValueError(f"CSV group ending at row {reader.line_num}: {exc}") from exc
        if reconcile is not None:
            reconcile(db)
    return inserted


def current_members(db, name, day):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='equity_pool'").fetchone():
        return None
    return db.execute("""SELECT * FROM equity_pool WHERE name=? AND session=?
                       ORDER BY attempted_at DESC LIMIT 1""", (name, str(day))).fetchone()


def completed(db, table, day):
    if table == "breadth":
        rows = db.execute("SELECT symbol FROM equity_breadth WHERE session=?", (str(day),))
    else:
        rows = db.execute("SELECT symbol FROM equity_iv WHERE session=? AND series=?", (str(day), SERIES))
    return {r[0] for r in rows}

