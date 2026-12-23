from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from time import time_ns

from backend.observability.sessions import summary


class ObservationStore:
    """Recent question traces, independent of console log levels."""

    def __init__(self, limit=128):
        self.limit = limit
        self.lock = Lock()
        self.requests = OrderedDict()

    def start_span(self, request_id, span):
        with self.lock:
            if request_id not in self.requests:
                if span["kind"] != "server":
                    return
                self.requests[request_id] = {}
                span["request_id"] = request_id
                if len(self.requests) > self.limit:
                    for key, entries in self.requests.items():
                        if entries and next(iter(entries.values()))["status"] != "running":
                            del self.requests[key]
                            break
            self.requests[request_id][span["span_id"]] = span

    def update_span(self, request_id, span_id, *, fallback_output=None, **values):
        with self.lock:
            spans = self.requests.get(request_id)
            if spans is not None and span_id in spans:
                span = spans[span_id]
                span.update(values)
                if fallback_output is not None:
                    span.setdefault("output", fallback_output)

    def recent(self):
        with self.lock:
            return [summary(list(entries.values())) for entries in self.requests.values()
                    if "session" in next(iter(entries.values()))]

    def archive(self, request_id, archive):
        record = self.snapshot(request_id)
        if record:
            archive.save(record)
            with self.lock:
                self.requests.pop(request_id, None)

    def snapshot(self, request_id):
        with self.lock:
            spans = self.requests.get(request_id)
            if not spans:
                return None
            records = deepcopy(list(spans.values()))
        root = records[0]
        return {
            "request_id": request_id,
            "trace_id": root["trace_id"],
            "root_span_id": root["span_id"],
            "status": root["status"],
            "server_time_ms": time_ns() // 1_000_000,
            "spans": records,
        }


OBSERVATIONS = ObservationStore()
