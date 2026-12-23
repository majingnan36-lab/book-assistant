import asyncio
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.api import books, models, observability, reading
from backend.api.assets import FrontendAssets
from backend.books.shelf import Shelf
from backend.config import CHUNKS, FRONTEND, MAX_UPLOAD_MB, PDF, data_folder
from backend.observability.daily import schedule
from backend.observability.diagnostics import RequestLogging, configure_logging, log_input, log_output, validation_fields
from backend.observability.store import ModelStats
from backend.observability.sessions import SessionArchive
from backend.observability.diagnostics import rotating_log_paths
from backend.reading.model_settings import LOCAL_HOSTS, ModelSettings


LOG = logging.getLogger("book_assistant.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not logging.getLogger("book_assistant").handlers:
        configure_logging("info")
    folder = data_folder()
    app.state.models = ModelSettings(folder / "model-settings.sqlite3")
    ocr = app.state.models.ocr_settings()
    app.state.shelf = Shelf(folder, PDF, CHUNKS, ocr_settings=app.state.models.ocr_settings)
    chat_configured = app.state.models.active().configured
    LOG.info("app.start model_configured=%s ocr_primary=%s ocr_backup=%s upload_limit_mb=%s",
             chat_configured, ocr.enabled("primary"), ocr.enabled("backup"), MAX_UPLOAD_MB)
    timeout = httpx.Timeout(75.0, connect=15.0)
    local_routes = {f"all://{httpx.URL(scheme='http', host=host).netloc.decode()}": None for host in LOCAL_HOSTS}
    stop, ready = asyncio.Event(), asyncio.Event()
    stats_task = None
    try:
        app.state.model_stats = ModelStats(folder / "model-stats.sqlite3")
        stats_task = asyncio.create_task(schedule(app.state.model_stats, stop, ready), name="model-stats-scheduler")
        await ready.wait()
        app.state.sessions = SessionArchive(folder / "sessions.sqlite3")
        try:
            await asyncio.to_thread(app.state.sessions.import_metrics, app.state.model_stats, rotating_log_paths())
        except Exception:
            LOG.exception("session.legacy_import_failed")
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, mounts=local_routes) as client:
            app.state.client = client
            app.state.roundtable_slots = asyncio.Semaphore(4)
            yield
    finally:
        if stats_task is not None:
            stop.set()
            await stats_task
        await asyncio.to_thread(app.state.shelf.close)
        LOG.info("app.stop")


app = FastAPI(title="书页问答", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.add_middleware(RequestLogging)
app.mount("/assets", FrontendAssets(directory=FRONTEND), name="assets")
for module in (books, reading, models, observability):
    app.include_router(module.router)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    request.state.failure_code = "validation_error"
    request.state.failure_stage = "request_validation"
    errors = exc.errors()
    fields = validation_fields(errors)
    LOG.warning("http.validation_error fields=%s count=%s", fields, len(errors))
    log_input("api.validation", method=request.method, route=getattr(request.scope.get("route"), "path", None))
    log_output(fields=fields, invalid_fields=len(errors))
    if request.url.path.startswith("/api/model-settings"):
        return JSONResponse({"detail": [
            {field: error[field] for field in ("loc", "msg", "type")} for error in errors
        ]}, status_code=422)
    return await request_validation_exception_handler(request, exc)
