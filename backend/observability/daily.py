"""Refresh call metrics every five minutes in Beijing time and reconcile logs daily."""

import asyncio
import logging
from datetime import datetime, timedelta

from backend.observability.diagnostics import rotating_log_paths
from backend.observability.model_calls import BEIJING, read_calls


LOG = logging.getLogger("book_assistant.model_stats")


def next_run(now):
    minute = now.replace(second=0, microsecond=0)
    return minute + timedelta(minutes=5 - minute.minute % 5)


def collect(store, now=None, *, full=True):
    now = now or datetime.now(BEIJING)
    rows, _ = read_calls(rotating_log_paths()) if full else ((), False)
    complete = full and logging.getLogger("book_assistant").isEnabledFor(logging.INFO)
    days = store.collect(rows, complete, now, include_current=True)
    LOG.info("model_stats.collected kind=%s scanned=%s refreshed_days=%s cutoff=%s",
             "full" if full else "five_minute", len(rows), days, now.date())


async def schedule(store, stop, ready):
    delay = None
    last_daily = None
    while not stop.is_set():
        if delay is not None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
                return
            except TimeoutError:
                pass
        try:
            run_at = datetime.now(BEIJING)
            full = last_daily != run_at.date()
            await asyncio.to_thread(collect, store, run_at, full=full)
            if full:
                last_daily = run_at.date()
            delay = max(0.1, (next_run(run_at) - datetime.now(BEIJING)).total_seconds())
        except Exception as error:
            LOG.error("model_stats.collect_failed type=%s", type(error).__name__)
            delay = 60
        finally:
            ready.set()
