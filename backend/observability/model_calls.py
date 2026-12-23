"""Read model-call metrics from the service's structured traces."""

import json
import re
from datetime import timedelta, timezone

from backend.observability.diagnostics import diagnostic_id, diagnostic_model


BEIJING = timezone(timedelta(hours=8))
ROUND_STAGES = {"opening", "reply", "summary"}


def call_business(stage, fallback="unknown"):
    if stage == "connectivity":
        return "model_test"
    if isinstance(stage, str) and stage in ROUND_STAGES:
        return "roundtable"
    return "book_qa" if isinstance(stage, str) else fallback


LINE = re.compile(
    r"^.{19}\s+\w+\s+book_assistant\.\w+ trace_id=([a-f0-9]{32}) span_id=([a-f0-9]{16}) "
    r"parent_span_id=\S+ request=([a-f0-9]{16}|-) job=\S+ (.*)$"
)
ATTRIBUTES = re.compile(r"(\w+)=([^\s]+)")
PREFIXES = ("io.request name=model.chat data=", "io.response name=model.chat data=",
            "span.end name=model.chat ", "model.submit ", "model.complete ")
NUMBER_FIELDS = ("attempt", "upstream_status", "time_to_headers_ms", "first_text_ms", "duration_ms",
                 "prompt_tokens", "completion_tokens", "sse_frames", "output_chars")
LABEL_FIELDS = ("finish", "upstream_request", "upstream_code", "error_type", "response_phase", "reason")


def integer(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,15}", value):
        return int(value)
    return None


def model_call(trace, span, request, start, status, model, stage, business, fields):
    row = {field: integer(fields.get(field)) for field in NUMBER_FIELDS}
    row.update({field: diagnostic_id(fields.get(field)) for field in LABEL_FIELDS})
    row.update(started_ms=start, status=status, trace_id=trace, span_id=span, request_id=request,
               business=business, stage=diagnostic_id(stage), model=diagnostic_model(model) or "unknown",
               repair=fields.get("repair") in (True, "True"))
    return row


def read_calls(paths):
    calls, inputs, outputs, legacy, routes = {}, {}, {}, {}, {}
    available = False
    for path in paths:
        try:
            with path.open(encoding="utf-8", errors="replace") as log:
                for line in log:
                    if not any(prefix in line for prefix in (*PREFIXES, "span.end name=http.request ")):
                        continue
                    match = LINE.match(line)
                    if not match:
                        continue
                    trace, span, request, message = match.groups()
                    key = (trace, span)
                    if message.startswith(PREFIXES[:2]):
                        prefix = PREFIXES[0] if message.startswith(PREFIXES[0]) else PREFIXES[1]
                        try:
                            fields = json.loads(message[len(prefix):])
                        except ValueError:
                            continue
                        if isinstance(fields, dict):
                            (inputs if prefix == PREFIXES[0] else outputs)[key] = fields
                    elif message.startswith(PREFIXES[2]):
                        calls[key] = (request, dict(ATTRIBUTES.findall(message)))
                    elif message.startswith(PREFIXES[3:]):
                        legacy.setdefault(key, {}).update(ATTRIBUTES.findall(message))
                    elif message.startswith("span.end name=http.request method=POST "):
                        route = dict(ATTRIBUTES.findall(message)).get("route", "")
                        if route == "/api/roundtable":
                            routes[(trace, request)] = "roundtable"
                        elif route.endswith("/ask"):
                            routes[(trace, request)] = "book_qa"
            available = True
        except OSError:
            continue

    records = []
    for (trace, span), (request, terminal) in calls.items():
        key = (trace, span)
        start = integer(terminal.get("start_unix_ms"))
        status = terminal.get("span_status")
        if not start or start > 253402214399000 or status not in {"ok", "error", "cancelled"}:
            continue
        info = inputs.get(key, {})
        merged = {**legacy.get(key, {}), **terminal, **outputs.get(key, {})}
        stage = info.get("stage")
        business = call_business(stage, routes.get((trace, request), "unknown"))
        records.append(model_call(trace, span, request, start, status, info.get("model") or merged.get("model"),
                                  stage, business, merged))
    return sorted(records, key=lambda row: row["started_ms"], reverse=True), available
