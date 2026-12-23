"""Durable model attempts and hourly rollups in Beijing time."""

import json
import logging
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta

from backend.observability.metrics import add_call, summarize
from backend.observability.model_calls import BEIJING


LOG = logging.getLogger("book_assistant.model_stats")
INSERT_CALL = """
    INSERT INTO model_calls(trace_id, span_id, day, hour, model, business, started_ms, complete, payload)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


class ModelStats:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS model_calls (
                    trace_id TEXT NOT NULL, span_id TEXT NOT NULL, day TEXT NOT NULL, hour INTEGER NOT NULL,
                    model TEXT NOT NULL, business TEXT NOT NULL, started_ms INTEGER NOT NULL,
                    complete INTEGER NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (trace_id, span_id)
                );
                CREATE INDEX IF NOT EXISTS model_calls_day ON model_calls(day, model, business, started_ms);
                CREATE TABLE IF NOT EXISTS dirty_days (day TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS hourly_stats (
                    day TEXT NOT NULL, hour INTEGER NOT NULL, model TEXT NOT NULL, business TEXT NOT NULL,
                    totals TEXT NOT NULL, PRIMARY KEY (day, hour, model, business)
                );
                CREATE TABLE IF NOT EXISTS stats_job (id INTEGER PRIMARY KEY, last_run TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS model_call_inserted AFTER INSERT ON model_calls
                BEGIN INSERT OR IGNORE INTO dirty_days VALUES (NEW.day); END;
                CREATE TRIGGER IF NOT EXISTS model_call_updated AFTER UPDATE ON model_calls
                BEGIN INSERT OR IGNORE INTO dirty_days VALUES (NEW.day); END;
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=3)

    @staticmethod
    def parameters(call, complete):
        when = datetime.fromtimestamp(call["started_ms"] / 1000, BEIJING)
        return (call["trace_id"], call["span_id"], when.date().isoformat(), when.hour, call["model"],
                call["business"], call["started_ms"], bool(complete), json.dumps(call, ensure_ascii=False))

    def record(self, call):
        try:
            with closing(self.connect()) as db, db:
                db.execute(INSERT_CALL + """
                    ON CONFLICT(trace_id, span_id) DO UPDATE SET complete=excluded.complete, payload=excluded.payload
                    WHERE model_calls.complete=0 OR model_calls.payload<>excluded.payload
                """, self.parameters(call, True))
        except sqlite3.Error as error:
            LOG.warning("model_stats.record_failed type=%s", type(error).__name__)

    def collect(self, records, complete, now, *, include_current=False):
        """Import available legacy traces and refresh changed dates in one transaction."""
        cutoff = now.date() + timedelta(days=include_current)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.executemany(INSERT_CALL + " ON CONFLICT(trace_id, span_id) DO NOTHING",
                           (self.parameters(call, complete) for call in records))
            days = [row[0] for row in db.execute("SELECT day FROM dirty_days WHERE day<?", (cutoff.isoformat(),))]
            for day in days:
                groups = defaultdict(Counter)
                for hour, model, business, payload, trusted in db.execute(
                    "SELECT hour, model, business, payload, complete FROM model_calls WHERE day=?", (day,)
                ):
                    add_call(groups[(hour, model, business)], json.loads(payload), trusted)
                db.execute("DELETE FROM hourly_stats WHERE day=?", (day,))
                db.executemany("INSERT INTO hourly_stats VALUES (?, ?, ?, ?, ?)",
                               ((day, *key, json.dumps(totals)) for key, totals in groups.items()))
                db.execute("DELETE FROM dirty_days WHERE day=?", (day,))
            db.execute("INSERT OR REPLACE INTO stats_job VALUES (1, ?)", (now.isoformat(timespec="seconds"),))
        return len(days)

    def report(self, start, end, model, business, page=1, page_size=10):
        where = "day BETWEEN ? AND ?"
        args = [start.isoformat(), end.isoformat()]
        for column, value in (("model", model), ("business", business)):
            if value:
                where += f" AND {column}=?"
                args.append(value)
        hours = start == end
        totals = Counter()
        trend = defaultdict(Counter)

        def add_bucket(day, hour, counts):
            key = hour if hours else (date.fromisoformat(day) - start).days
            trend[key].update(counts)
            totals.update(counts)

        with closing(self.connect()) as db:
            db.execute("BEGIN")
            for day, hour, encoded in db.execute(
                f"SELECT day, hour, totals FROM hourly_stats WHERE {where} AND day NOT IN (SELECT day FROM dirty_days)", args
            ):
                add_bucket(day, hour, json.loads(encoded))
            for day, hour, payload, trusted in db.execute(
                f"SELECT day, hour, payload, complete FROM model_calls WHERE {where} AND day IN (SELECT day FROM dirty_days)", args
            ):
                counts = Counter()
                add_call(counts, json.loads(payload), trusted)
                add_bucket(day, hour, counts)
            call_count = db.execute(f"SELECT COUNT(*) FROM model_calls WHERE {where}", args).fetchone()[0]
            page_count = max(1, (call_count + page_size - 1) // page_size)
            page = min(page, page_count)
            latest = [json.loads(row[0]) for row in db.execute(
                f"SELECT payload FROM model_calls WHERE {where} "
                "ORDER BY started_ms DESC, span_id DESC, trace_id DESC LIMIT ? OFFSET ?",
                (*args, page_size, (page - 1) * page_size),
            )]
            models = [row[0] for row in db.execute("SELECT DISTINCT model FROM model_calls ORDER BY model")]
            last_run = db.execute("SELECT last_run FROM stats_job WHERE id=1").fetchone()
            last_run = last_run[0] if last_run else None
            archived = db.execute(
                "SELECT MAX(day) FROM hourly_stats WHERE day<? AND day NOT IN (SELECT day FROM dirty_days)",
                (last_run[:10],),
            ).fetchone()[0] if last_run else None
        count = 24 if hours else (end - start).days + 1
        return {
            "log_available": bool(models), "all_statuses_logged": not totals["incomplete"],
            "start": start.isoformat(), "end": end.isoformat(), "timezone": "Asia/Shanghai",
            "models": models, "summary": summarize(totals), "recent": latest,
            "pagination": {"page": page, "page_size": page_size, "total": call_count, "total_pages": page_count},
            "trend": [{"label": f"{i:02d}:00" if hours else (start + timedelta(days=i)).strftime("%m-%d"),
                       **summarize(trend[i])} for i in range(count)],
            "aggregation": {"last_run": last_run, "archived_through": archived},
        }
