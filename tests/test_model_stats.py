import asyncio
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from backend.observability.daily import collect, next_run, schedule
from backend.observability.model_calls import BEIJING, model_call
from backend.observability.store import ModelStats


DAY = date(2026, 12, 10)
BEFORE = datetime(2026, 12, 10, 23, 59, tzinfo=BEIJING)
AFTER = datetime(2026, 12, 11, 0, 0, tzinfo=BEIJING)


def call(span, when=BEFORE, business="book_qa", status="ok", settings=None):
    return model_call("a" * 32, f"{span:016x}", "b" * 16, int(when.timestamp() * 1000),
                      status, "gpt-4o-mini", "ask", business, settings or {})


class ModelStatsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = ModelStats(Path(temp.name) / "model-stats.sqlite3")

    def report(self, start=DAY, end=DAY, business=""):
        return self.db.report(start, end, "", business)

    def test_midnight_idempotent_and_restored(self):
        row = call(1, settings={"prompt_tokens": 10, "completion_tokens": 5, "first_text_ms": 20, "duration_ms": 50})
        self.db.record(row)
        self.assertEqual(self.db.collect([row], True, BEFORE), 0)
        self.assertEqual(self.db.collect([row], True, AFTER), 1)
        self.assertEqual(self.db.collect([row], True, AFTER), 0)
        self.db = ModelStats(self.db.path)
        report = self.report()
        self.assertEqual(report["aggregation"]["archived_through"], DAY.isoformat())
        self.assertEqual(report["summary"]["requests"], 1)
        self.assertEqual(report["summary"]["tokens"], 15)
        self.assertEqual(report["trend"][23]["ttft_ms"], 20)
        self.assertIsNone(report["trend"][22]["ttft_ms"])
        self.assertEqual(next_run(BEFORE), AFTER)

    def test_late_call_keeps_its_starting_day_and_is_not_double_counted(self):
        self.db.record(call(1, settings={"first_text_ms": 20}))
        self.db.collect([], True, AFTER)
        self.db.record(call(2, status="error", business="roundtable"))
        self.db.record(call(3, AFTER, settings={"first_text_ms": 80, "prompt_tokens": 0}))
        report = self.report(DAY, AFTER.date())
        self.assertEqual(report["summary"]["requests"], 3)
        self.assertEqual(report["summary"]["ttft_ms"], 50)
        self.assertEqual(report["summary"]["prompt_tokens"], 0)
        self.assertIsNone(report["summary"]["completion_tokens"])
        self.assertEqual(self.report(business="roundtable")["summary"]["success_rate"], 0)
        self.assertEqual(self.db.collect([], True, AFTER + timedelta(days=1)), 2)
        self.assertEqual(self.report(DAY, AFTER.date())["summary"], report["summary"])

    def test_incomplete_legacy_does_not_fabricate_rate_or_hide_real_measurements(self):
        self.db.collect([call(1, status="error")], False, AFTER)
        self.assertIsNone(self.report()["summary"]["success_rate"])
        self.assertIsNone(self.report()["summary"]["tokens"])
        self.db.record(call(1, status="error"))
        self.assertEqual(self.report()["summary"]["success_rate"], 0)

    def test_five_minute_rollup_includes_today_and_keeps_new_calls_visible(self):
        self.db.record(call(1))
        with patch("backend.observability.daily.read_calls") as read_calls:
            collect(self.db, BEFORE, full=False)
            read_calls.assert_not_called()
        self.assertEqual(self.report()["aggregation"]["last_run"], BEFORE.isoformat())
        self.assertIsNone(self.report()["aggregation"]["archived_through"])
        self.assertEqual(self.report()["trend"][23]["requests"], 1)
        self.db.record(call(2))
        self.assertEqual(self.report()["trend"][23]["requests"], 2)
        collect(self.db, AFTER, full=False)
        self.assertEqual(self.report()["trend"][23]["requests"], 2)
        self.assertEqual(self.report()["aggregation"]["archived_through"], DAY.isoformat())
        self.assertEqual(next_run(AFTER + timedelta(minutes=7, seconds=20)), AFTER + timedelta(minutes=10))

    def test_recent_calls_are_paginated_without_changing_metrics(self):
        for index in range(1, 106):
            self.db.record(call(index))
        self.db.record(call(106, business="roundtable"))
        expected = list(range(105, 0, -1))
        for size in (10, 30, 50, 100):
            received = []
            pages = (len(expected) + size - 1) // size
            for page in range(1, pages + 1):
                report = self.db.report(DAY, DAY, "gpt-4o-mini", "book_qa", page, size)
                self.assertEqual(report["pagination"], {"page": page, "page_size": size, "total": 105, "total_pages": pages})
                self.assertEqual(report["summary"]["requests"], 105)
                received.extend(int(row["span_id"], 16) for row in report["recent"])
            self.assertEqual(received, expected)
        self.assertEqual(self.db.report(DAY, DAY, "", "", page=20)["pagination"]["page"], 11)


class SchedulerTest(unittest.IsolatedAsyncioTestCase):
    async def test_startup_and_five_minute_collection_then_midnight(self):
        stop, ready = asyncio.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()
        runs = []

        def collect(_store, now, *, full):
            runs.append((now, full))
            if len(runs) == 3:
                loop.call_soon_threadsafe(stop.set)

        startup, periodic = AFTER - timedelta(minutes=10), AFTER - timedelta(minutes=5)
        with patch("backend.observability.daily.collect", collect), patch(
            "backend.observability.daily.next_run", lambda now: now + timedelta(milliseconds=10)
        ), patch("backend.observability.daily.datetime") as clock:
            clock.now.side_effect = [startup, startup, periodic, periodic, AFTER, AFTER]
            await asyncio.wait_for(schedule(object(), stop, ready), timeout=2)
        self.assertTrue(ready.is_set())
        self.assertEqual(runs, [(startup, True), (periodic, False), (AFTER, True)])
