import asyncio
import json
import logging
import os
import re
import sys
import traceback
from concurrent.futures import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import monotonic, time_ns
from uuid import uuid4

from starlette.responses import JSONResponse

from backend.observability.observations import OBSERVATIONS


REQUEST_ID = ContextVar("book_request_id", default="-")
JOB_ID = ContextVar("book_import_id", default="-")
CURRENT_SPAN = ContextVar("book_span", default=None)
OBSERVED_REQUEST = ContextVar("observed_request", default=None)
OBSERVED_SECRETS = ContextVar("observed_secrets", default=())
HTTP_LOG = logging.getLogger("book_assistant.http")
TRACE_LOG = logging.getLogger("book_assistant.trace")
IO_LOG = logging.getLogger("book_assistant.io")
PAYLOAD_PREVIEWS = False
PREVIEW_LIMIT = 480
SECRET_PATTERN = re.compile(
    r'''\bBearer\s+[^\s"'`,;]+|\bsk-[A-Za-z0-9_-]{6,}|'''
    r'''\b(?:api[_ -]?key|authorization|token|password)["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;}]+)''',
    re.I,
)
TRACEPARENT = re.compile(rb"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
POLL_ROUTES = {"/api/books", "/api/books/{book_id}", "/api/book", "/assets",
               "/api/book/pdf", "/api/books/{book_id}/pdf", "/api/books/{book_id}/cover",
               "/api/observations/{request_id}", "/api/model-observation"}
QUESTION_ROUTE = re.compile(r"/api/(?:books/(?:carnegie|[a-f0-9]{64})/)?ask/?")
TEST_ROUTE = re.compile(r"/api/model-settings/[^/]+/test/?")


def session_business(scope):
    if scope.get("method") != "POST":
        return None
    path = scope.get("path", "")
    if QUESTION_ROUTE.fullmatch(path):
        return "book_qa"
    if path.rstrip("/") == "/api/roundtable":
        return "roundtable"
    if TEST_ROUTE.fullmatch(path):
        return "model_test"
    return None


def archive_trace(request_id, archive):
    try:
        OBSERVATIONS.archive(request_id, archive)
    except Exception:
        HTTP_LOG.exception("session.archive_failed request=%s", request_id)




def elapsed_ms(start):
    return round((monotonic() - start) * 1000)


def book_ref(value):
    if value == "carnegie":
        return value
    return value[:12] if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) else "-"


def exception_location(error):
    frames = traceback.extract_tb(error.__traceback__, limit=-5)
    locations = " > ".join(f"{Path(item.filename).name}:{item.lineno}:{item.name}" for item in frames)
    return f"{type(error).__name__} locations={locations or '-'}"


def validation_fields(errors):
    return ",".join(
        f"{'.'.join(str(part) for part in item['loc'] if re.fullmatch(r'[A-Za-z0-9_]{1,48}', str(part)))}:{item['type']}"
        for item in errors[:8]
    )


def upstream_request_id(response):
    for header in ("x-request-id", "x-eop-request-id", "trace-id", "x-trace-id", "x-tt-logid"):
        value = response.headers.get(header, "")
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,95}", value):
            return value
    return "-"


def diagnostic_id(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,95}", value):
        if not SECRET_PATTERN.search(value):
            return value
    return None


def safe_upstream_code(value):
    code = str(value)
    if re.fullmatch(r"-?[0-9]{1,10}", code):
        return code
    return "-"


def diagnostic_model(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,159}", value):
        if not SECRET_PATTERN.search(value):
            return value
    return None


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_span_id: str
    flags: str
    level: int
    attributes: dict = field(default_factory=dict)
    status: str = "ok"
    io_name: str = ""
    io_result: dict = field(default_factory=dict)
    io_previews: dict = field(default_factory=dict)


def redact_log_text(value, *secrets):
    environment_keys = ("READER_API_KEY", "READER_OCR_API_KEY", "READER_OCR_BACKUP_API_KEY")
    for secret in (*secrets, *(os.environ.get(name, "").strip() for name in environment_keys)):
        if secret:
            escaped = json.dumps(secret, ensure_ascii=False)[1:-1]
            value = value.replace(escaped, "[已隐藏]").replace(secret, "[已隐藏]")
    return SECRET_PATTERN.sub("[已隐藏]", value)


def payload_preview(value):
    value = redact_log_text(value)
    return value if len(value) <= PREVIEW_LIMIT else value[:PREVIEW_LIMIT - 1] + "…"


def write_io(name, direction, details, previews=None, *, level=logging.INFO):
    if not IO_LOG.isEnabledFor(level):
        return
    if PAYLOAD_PREVIEWS and previews:
        details = {**details, "previews": {key: payload_preview(value) for key, value in previews.items()
                                          if isinstance(value, str) and value}}
    IO_LOG.log(level, "io.%s name=%s data=%s", direction, name, json.dumps(details, ensure_ascii=False, separators=(",", ":")))


def log_input(name, *, previews=None, **fields):
    if span := CURRENT_SPAN.get():
        span.io_name = name
        write_io(name, "request", fields, previews, level=span.level)


def log_output(*, previews=None, **fields):
    if (span := CURRENT_SPAN.get()) and span.io_name:
        span.io_result.update(fields)
        if PAYLOAD_PREVIEWS and previews:
            span.io_previews.update(previews)


def failed_output(span):
    if span.status not in {"error", "cancelled"}:
        return None
    attributes = span.attributes
    status = attributes.get("upstream_status", attributes.get("status"))
    return {
        "status": span.status,
        "error": {key: value for key, value in {
            "type": attributes.get("error_type"),
            "code": attributes.get("upstream_code", attributes.get("error")),
            "reason": span.io_result.get("reason", attributes.get("reason")),
            "phase": span.io_result.get("response_phase", attributes.get("stage")),
        }.items() if value not in (None, "-")},
        "response": None if status is None else {"status": status, "body_preview": None},
    }


def remote_trace(scope):
    values = [value for name, value in scope.get("headers", []) if name == b"traceparent"]
    if len(values) == 1 and (match := TRACEPARENT.fullmatch(values[0])):
        trace_id, parent_id, flags = (value.decode("ascii") for value in match.groups())
        if trace_id != "0" * 32 and parent_id != "0" * 16:
            return trace_id, parent_id, f"{int(flags, 16) & 1:02x}"
    return None


@contextmanager
def trace_span(name, *, kind="internal", level=logging.INFO, remote=None, on_finish=None, **attributes):
    parent = CURRENT_SPAN.get()
    trace_id, parent_id, flags = (
        remote or ((parent.trace_id, parent.span_id, parent.flags) if parent else (uuid4().hex, "-", "01"))
    )
    span = Span(trace_id, uuid4().hex[:16], parent_id, flags, level, attributes)
    started_at = time_ns() // 1_000_000
    start = monotonic()
    token = CURRENT_SPAN.set(span)
    observed = OBSERVED_REQUEST.get()
    try:
        if observed:
            OBSERVATIONS.start_span(observed, {
                "trace_id": span.trace_id, "span_id": span.span_id,
                "parent_span_id": span.parent_span_id, "name": name, "kind": kind,
                "status": "running", "start_unix_ms": started_at, "end_unix_ms": None,
                "duration_ms": None, "attributes": dict(attributes),
            })
        yield span
    except (asyncio.CancelledError, CancelledError, GeneratorExit):
        span.status = "cancelled"
        raise
    except Exception as exc:
        span.status = "error"
        span.attributes.setdefault("error_type", type(exc).__name__)
        raise
    finally:
        try:
            duration = elapsed_ms(start)
            if observed:
                OBSERVATIONS.update_span(observed, span.span_id, status=span.status,
                                         duration_ms=duration, end_unix_ms=started_at + duration,
                                         attributes=dict(span.attributes), fallback_output=failed_output(span))
            attributes_text = " ".join(f"{key}={value}" for key, value in span.attributes.items())
            log_level = max(span.level, logging.WARNING) if span.status == "error" else span.level
            if span.io_name:
                write_io(span.io_name, "response", {**span.attributes, **span.io_result,
                                                    "span_status": span.status, "duration_ms": duration},
                         span.io_previews, level=log_level)
            TRACE_LOG.log(log_level, "span.end name=%s %s kind=%s span_status=%s start_unix_ms=%s duration_ms=%s",
                          name, attributes_text, kind, span.status, started_at, duration)
            if on_finish is not None:
                on_finish(span, started_at, duration)
        finally:
            CURRENT_SPAN.reset(token)


def _safe_observation(value):
    if isinstance(value, str):
        return redact_log_text(value, *OBSERVED_SECRETS.get())
    if isinstance(value, dict):
        return {key: _safe_observation(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_observation(item) for item in value]
    return value


def observe_span(**values):
    observed = OBSERVED_REQUEST.get()
    span = CURRENT_SPAN.get()
    if observed and span:
        OBSERVATIONS.update_span(observed, span.span_id, **_safe_observation(values))


def trace_headers():
    span = CURRENT_SPAN.get()
    if span:
        return {"traceparent": f"00-{span.trace_id}-{span.span_id}-{span.flags}"}
    return {}


@contextmanager
def import_job():
    token = JOB_ID.set(uuid4().hex[:12])
    try:
        yield
    finally:
        JOB_ID.reset(token)


class TraceFilter(logging.Filter):
    def filter(self, record):
        span = CURRENT_SPAN.get()
        record.trace_id = span.trace_id if span else "-"
        record.span_id = span.span_id if span else "-"
        record.parent_span_id = span.parent_span_id if span else "-"
        record.request_id = REQUEST_ID.get()
        record.job_id = JOB_ID.get()
        return True


def configure_logging(level, log_file=None, *, payloads=False):
    global PAYLOAD_PREVIEWS
    PAYLOAD_PREVIEWS = payloads
    logger = logging.getLogger("book_assistant")
    console = logging.StreamHandler(sys.stderr)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s trace_id=%(trace_id)s span_id=%(span_id)s parent_span_id=%(parent_span_id)s "
        "request=%(request_id)s job=%(job_id)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S")
    previous = list(logger.handlers)
    logger.handlers.clear()
    for handler in previous:
        handler.close()
    logger.setLevel(level.upper())
    logger.propagate = False
    console.addFilter(TraceFilter())
    console.setFormatter(formatter)
    logger.addHandler(console)
    if log_file is None:
        return
    try:
        path = Path(log_file).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    except OSError as error:
        logger.error("logging.file_unavailable path=%s %s", log_file, exception_location(error))
        return
    file_handler.addFilter(TraceFilter())
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.info("logging.ready level=%s file=%s payload_previews=%s", level.upper(), path, payloads)


def rotating_log_paths():
    for handler in logging.getLogger("book_assistant").handlers:
        if isinstance(handler, RotatingFileHandler):
            path = handler.baseFilename
            return [Path(f"{path}.{i}") for i in range(handler.backupCount, 0, -1)] + [Path(path)]
    return []


class RequestLogging:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid4().hex[:16]
        token = REQUEST_ID.set(request_id)
        track = session_business(scope)
        observation = OBSERVED_REQUEST.set(request_id if track else None)
        secrets = OBSERVED_SECRETS.set(())
        try:
            with trace_span("http.request", kind="server", remote=remote_trace(scope)) as span:
                if track:
                    header = dict(scope.get("headers", [])).get(b"x-book-session", b"")
                    group = header.decode() if re.fullmatch(rb"[a-f0-9]{32}", header) else request_id
                    observe_span(business=track, session=f"{track}-{group}")
                await self.handle_request(scope, receive, send, request_id, span)
        finally:
            OBSERVED_REQUEST.reset(observation)
            OBSERVED_SECRETS.reset(secrets)
            REQUEST_ID.reset(token)
            archive = getattr(scope["app"].state, "sessions", None) if track else None
            if archive:
                await asyncio.shield(asyncio.to_thread(archive_trace, request_id, archive))

    async def handle_request(self, scope, receive, send, request_id, span):
        state = scope.setdefault("state", {})
        start = monotonic()
        status = None
        completed = disconnected = False
        response_bytes = 0
        error_body = bytearray()
        observed = OBSERVED_REQUEST.get()
        outcome = "completed"

        async def observe_receive():
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        async def observe_send(message):
            nonlocal status, completed, response_bytes
            if message["type"] == "http.response.start":
                status = message["status"]
                message = {**message, "headers": [*message.get("headers", []),
                           (b"x-request-id", request_id.encode()), (b"x-trace-id", span.trace_id.encode())]}
            elif message["type"] == "http.response.body":
                body = message.get("body", b"")
                response_bytes += len(body)
                if observed and status is not None and status >= 400:
                    error_body.extend(body[:max(0, PREVIEW_LIMIT * 4 - len(error_body))])
                completed = not message.get("more_body", False)
            await send(message)

        try:
            await self.app(scope, observe_receive, observe_send)
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        except Exception as error:
            outcome = "error"
            state["failure_code"] = "internal_error"
            HTTP_LOG.error("http.unhandled %s", exception_location(error))
            if status is not None:
                raise
            response = JSONResponse({"detail": "服务遇到内部错误，请按请求编号查阅日志。"}, status_code=500)
            await response(scope, observe_receive, observe_send)
        finally:
            if disconnected and not completed and outcome == "completed":
                outcome = "disconnected"
            if outcome == "completed" and state.get("stream_failure"):
                outcome = "stream_failure"
            code = status if status is not None else 499 if outcome in {"disconnected", "cancelled"} else 500
            if outcome == "completed" and code >= 400:
                outcome = "error" if code >= 500 else "rejected"
                state.setdefault("failure_code", f"http_{code}")
            route = getattr(scope.get("route"), "path", None) or scope.get("root_path", "") or "(unmatched)"
            method = scope.get("method", "-")
            level = logging.INFO
            if outcome == "error":
                level = logging.ERROR
            elif outcome in {"stream_failure", "rejected"}:
                level = logging.WARNING
            elif method in {"GET", "HEAD"} and route in POLL_ROUTES:
                level = logging.DEBUG
            span.level = level
            if outcome in {"cancelled", "disconnected"}:
                span.status = "cancelled"
            elif outcome != "completed":
                span.status = "error"
            span.attributes.update(method=method, route=route, book=book_ref(scope.get("path_params", {}).get("book_id")),
                                   status=code, outcome=outcome, time_ms=elapsed_ms(start), response_bytes=response_bytes,
                                   error=state.get("failure_code", "-"), stage=state.get("failure_stage", "-"))
            if error_body:
                output = failed_output(span)
                output["response"]["body_preview"] = payload_preview(error_body.decode("utf-8", errors="replace"))
                observe_span(output=output)
