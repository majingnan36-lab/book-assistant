import asyncio
from contextlib import aclosing
from time import monotonic
from typing import Literal

import httpx
import pymupdf
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, StringConstraints
from typing_extensions import Annotated

from backend.config import FRONTEND
from backend.books.remoteocr import OCRError
from backend.observability.diagnostics import elapsed_ms, log_input, log_output, observe_span, redact_log_text
from backend.reading.model_client import ModelStreamError, stream_completion
from backend.reading.model_settings import OCRConnectionInput, OCRCredentialInput, PRESETS, ProfileInput


router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}


class TestQuestion(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def settings_write(request: Request):
    if request.headers.get("X-Book-Settings") != "model":
        raise HTTPException(403, "请从本地模型配置页面提交操作。")


@router.get("/model-settings", include_in_schema=False)
def settings_page():
    return FileResponse(FRONTEND / "pages/model-settings/index.html", headers={"Cache-Control": "no-cache"})


@router.get("/api/model-settings")
def list_profiles(request: Request):
    models = request.app.state.models
    return JSONResponse(models.listing() | {"presets": PRESETS, "ocr": models.ocr_settings().public()}, headers=NO_STORE)


@router.put("/api/model-settings/ocr/{service}/credential", dependencies=[Depends(settings_write)])
def save_ocr_credential(service: Literal["primary", "backup"], payload: OCRCredentialInput, request: Request):
    models = request.app.state.models
    log_input("api.model_settings.ocr", service=service, restoring=payload.api_key is None)
    models.save_ocr_credential(service, payload.api_key)
    settings = models.ocr_settings().public()
    service_status = next(item for item in settings["services"] if item["id"] == service)
    log_output(configured=service_status["configured"], enabled=service_status["enabled"])
    return JSONResponse(settings, headers=NO_STORE)


@router.put("/api/model-settings/ocr/{service}", dependencies=[Depends(settings_write)])
def save_ocr_connection(service: Literal["primary", "backup"], payload: OCRConnectionInput, request: Request):
    models = request.app.state.models
    log_input("api.model_settings.ocr", service=service, enabled=payload.enabled, key_mode=payload.key_mode)
    try:
        models.save_ocr_connection(service, payload)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return JSONResponse(models.ocr_settings().public(), headers=NO_STORE)


@router.post("/api/model-settings/ocr/{service}/test", dependencies=[Depends(settings_write)])
def test_ocr_connection(service: Literal["primary", "backup"], request: Request):
    ocr = request.app.state.models.ocr_settings()
    log_input("api.model_settings.ocr_test", service=service)
    if ocr.local_only:
        raise HTTPException(409, "当前仅使用本机 OCR。请调整 BOOK_OCR_MODE 后再测试云端接口。")
    if not ocr.credential(service).value:
        raise HTTPException(409, "请先保存可用的 OCR 密钥配置。")
    start = monotonic()
    try:
        with httpx.Client(timeout=httpx.Timeout(15, connect=5), follow_redirects=False) as client, pymupdf.open() as sample:
            page = sample.new_page(width=420, height=150)
            page.insert_text((42, 85), "Book OCR 12345", fontsize=26)
            blocks = ocr.provider(service, client, poll_timeout=30).recognize(page)
    except OCRError as error:
        log_output(outcome="failed", duration_ms=elapsed_ms(start))
        raise HTTPException(502, str(error)) from None
    content = "".join(char for block in blocks if not block.metadata for char in block.text if char.isalnum())
    if "12345" not in content:
        log_output(outcome="sample_not_recognized", duration_ms=elapsed_ms(start))
        raise HTTPException(502, "接口有响应，但未正确识别示例编号 12345。")
    duration = elapsed_ms(start)
    log_output(outcome="recognized", duration_ms=duration)
    return JSONResponse({"answer": "示例编号 12345 识别成功", "duration_ms": duration}, headers=NO_STORE)


@router.post("/api/model-settings", dependencies=[Depends(settings_write)])
@router.put("/api/model-settings/{profile_id}", dependencies=[Depends(settings_write)])
def save_profile(payload: ProfileInput, request: Request, profile_id: str | None = None):
    settings = request.app.state.models
    log_input("api.model_settings.save", provider=payload.provider, updating=profile_id is not None,
              has_key=payload.api_key is not None)
    try:
        if profile_id is not None:
            settings.get(profile_id)
        saved = settings.save(payload, profile_id)
    except LookupError:
        raise HTTPException(404, "这条模型配置不存在。") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    log_output(profile_id=saved.id, configured=saved.configured)
    return JSONResponse(saved.public(), status_code=200 if profile_id else 201, headers=NO_STORE)


@router.put("/api/model-settings/{profile_id}/active", dependencies=[Depends(settings_write)])
def choose_profile(profile_id: str, request: Request):
    log_input("api.model_settings.select")
    try:
        profile = request.app.state.models.select(profile_id)
    except LookupError:
        raise HTTPException(404, "这条模型配置不存在。") from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    log_output(profile_id=profile.id, provider=profile.provider)
    return JSONResponse(profile.public(), headers=NO_STORE)


@router.post("/api/model-settings/{profile_id}/test", dependencies=[Depends(settings_write)])
async def test_profile(profile_id: str, payload: TestQuestion, request: Request):
    state = request.app.state
    try:
        profile = await asyncio.to_thread(state.models.get, profile_id)
    except LookupError:
        raise HTTPException(404, "这条模型配置不存在。") from None
    observe_span(input={"question": redact_log_text(payload.question, profile.api_key), "profile_id": profile.id})
    if not profile.configured:
        raise HTTPException(409, "请先保存接口地址、模型 ID 和 API 密钥。")
    log_input("api.model_settings.test", profile_id=profile.id, provider=profile.provider, question_chars=len(payload.question))
    start = monotonic()
    deadline = 120 if profile.local else 60
    reply = ""
    try:
        async with asyncio.timeout(deadline), aclosing(stream_completion(
            state.client, profile, "请用用户的语言简短回答问题。", {"question": payload.question, "stage": "connectivity"},
            [], attempt=1, thinking=False, token_budget=768, stats=state.model_stats, structured=False,
            timeout=httpx.Timeout(deadline, connect=15.0),
        )) as stream:
            async for kind, output in stream:
                if kind == "complete":
                    reply = output
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        message = {
            400: "服务拒绝了请求参数，请核对模型 ID 和高级兼容选项。",
            401: "密钥认证失败，请检查 API 密钥。",
            403: "服务拒绝了访问，请检查账号权限。",
            404: "接口或模型不存在，请核对接口地址和模型 ID。",
            429: "服务达到调用频率或用量限制，请稍后重试。",
        }.get(status, "模型服务暂时无法完成请求。")
        log_output(outcome="failed", upstream_status=status)
        raise HTTPException(502, f"{message}（HTTP {status}）") from None
    except (TimeoutError, httpx.TimeoutException):
        log_output(outcome="timeout")
        hint = "本地模型首次加载可能较慢，可等待加载后重试。" if profile.local else "请检查服务状态后重试。"
        raise HTTPException(504, f"等待模型回复超时。{hint}") from None
    except httpx.RequestError:
        log_output(outcome="connection_failed")
        raise HTTPException(502, "无法连接模型服务，请检查接口地址和网络。") from None
    except (ModelStreamError, ValueError, AttributeError, IndexError):
        log_output(outcome="invalid_reply")
        raise HTTPException(502, "接口未返回可用正文，请检查模型是否支持流式 Chat Completions。") from None
    tested_at = await asyncio.to_thread(state.models.mark_tested, profile)
    if not tested_at:
        raise HTTPException(409, "测试期间配置已变更，请对新配置重新测试。")
    duration = elapsed_ms(start)
    log_output(outcome="answered", duration_ms=duration, output_chars=len(reply))
    observe_span(output={"answer": redact_log_text(reply, profile.api_key)})
    return JSONResponse({"answer": reply, "duration_ms": duration, "tested_at": tested_at}, headers=NO_STORE)
