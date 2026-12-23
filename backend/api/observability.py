from datetime import date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from backend.config import FRONTEND
from backend.observability.model_calls import BEIJING
from backend.observability.observations import OBSERVATIONS


router = APIRouter()


@router.get("/model-observation", include_in_schema=False)
def model_observation_page():
    return FileResponse(FRONTEND / "pages/model-observation/index.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/model-observation")
def model_observation(request: Request, start: date | None = None, end: date | None = None, model: str = Query("", max_length=160),
                      business: Literal["", "book_qa", "roundtable", "model_test", "unknown"] = "",
                      page: int = Query(1, ge=1), page_size: int = Query(10)):
    today = datetime.now(BEIJING).date()
    end = end or today
    if end > today or end < date(2000, 1, 1):
        raise HTTPException(422, "结束日期超出可查询范围。")
    start = start or end - timedelta(days=6)
    if start < date(2000, 1, 1) or start > end or (end - start).days >= 90:
        raise HTTPException(422, "请选择有效的日期范围，最多查询 90 天。")
    if page_size not in (10, 30, 50, 100):
        raise HTTPException(422, "每页条数请选择 10、30、50 或 100。")
    return JSONResponse(request.app.state.model_stats.report(start, end, model, business, page=page, page_size=page_size),
                        headers={"Cache-Control": "no-store"})


@router.get("/session-observation", include_in_schema=False)
def sessions_page():
    return FileResponse(FRONTEND / "pages/session-observation/index.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/observations")
def session_index(request: Request, business: Literal["", "book_qa", "roundtable", "model_test", "unknown"] = "",
                  status: Literal["", "running", "ok", "partial", "cancelled", "error", "unknown"] = "",
                  q: str = Query("", max_length=200), page: int = Query(1, ge=1, le=10000000),
                  session: str = Query("", max_length=90)):
    result = request.app.state.sessions.browse(OBSERVATIONS.recent(), business=business, status=status,
                                               q=q, page=page, session=session)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/api/observations/{request_id}")
def observation_detail(request_id: str, request: Request):
    record = OBSERVATIONS.snapshot(request_id)
    if not record and getattr(request.app.state, "sessions", None):
        record = request.app.state.sessions.snapshot(request_id)
    if not record:
        raise HTTPException(404, "没有找到这轮观测记录。")
    return JSONResponse(record, headers={"Cache-Control": "no-store"})
