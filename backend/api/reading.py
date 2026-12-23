import asyncio
import json
import logging
from collections import Counter
from contextlib import aclosing

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from backend.api.books import get_book, guide
from backend.books.shelf import DEFAULT_ID
from backend.observability.diagnostics import OBSERVED_SECRETS, book_ref, log_input, log_output, observe_span, trace_span
from backend.reading.answers import Question
from backend.reading.qa import AnswerSession
from backend.reading.roundtable import Discussion, discuss
from backend.reading.roundtable_model import RoundtableModel


router = APIRouter()
QA_LOG = logging.getLogger("book_assistant.qa")


def require_profiles(request, ref=None):
    profiles = request.app.state.models.candidates()
    if not profiles:
        request.state.failure_code = "missing_api_key"
        request.state.failure_stage = "model_config"
        if ref is not None:
            QA_LOG.warning("qa.reject book=%s reason=missing_api_key", ref)
        raise HTTPException(503, "请在「模型配置」保存并启用一个可用的模型。")
    OBSERVED_SECRETS.set(tuple(profile.api_key for profile in profiles if profile.api_key))
    return profiles


def event_response(events):
    async def encode():
        async with aclosing(events):
            async for name, payload in events:
                yield event(name, payload)

    return StreamingResponse(encode(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


def event(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/api/roundtable")
async def start_roundtable(discussion: Discussion, request: Request):
    state = request.app.state
    log_input("api.roundtable", books=[book_ref(book_id) for book_id in discussion.book_ids],
              question_chars=len(discussion.question), followup=bool(discussion.previous_question),
              previous_summary_chars=len(discussion.previous_summary), previews={"question": discussion.question})
    context = discussion.model_dump()
    observe_span(input=context)
    books = [get_book(state.shelf, book_id, ready=True) for book_id in discussion.book_ids]
    profiles = require_profiles(request)
    observe_span(input={**context, "titles": [book["title"] for book in books]})
    complete = RoundtableModel(profiles, state.client, state.model_stats, state.roundtable_slots)

    async def generate():
        statements = Counter()
        turns = []
        result = {}
        with trace_span("roundtable.discuss", books=len(books), followup=bool(discussion.previous_question)) as span:
            async with aclosing(discuss(state.shelf, books, discussion, complete)) as events:
                async for name, payload in events:
                    if name == "statement":
                        turns.append(payload)
                        statements[f'{payload["stage"]}.{payload["status"]}'] += 1
                    elif name == "summary":
                        fallback_models = complete.fallback_models
                        if fallback_models:
                            payload = {**payload, "fallback_models": fallback_models}
                        span.attributes.update(perspectives=payload["perspectives"], exchanges=payload["exchanges"],
                                               partial=payload.get("partial", False))
                        result = {"summary": payload}
                    elif name == "failure":
                        result = {"failure": payload}
                        span.status = "error"
                        request.state.stream_failure = True
                        request.state.failure_code = "roundtable_unavailable"
                        request.state.failure_stage = "discussion"
                    if name in {"summary", "failure"}:
                        observe_span(output=result)
                    yield name, payload
        observe_span(output={"statements": turns, **result})
        log_output(statements=dict(statements), perspectives=span.attributes.get("perspectives", 0),
                   exchanges=span.attributes.get("exchanges", 0), partial=span.attributes.get("partial", False))

    return event_response(generate())


@router.post("/api/ask")
@router.post("/api/books/{book_id}/ask")
async def ask(request: Question, http_request: Request, book_id: str = DEFAULT_ID):
    state = http_request.app.state
    log_input("api.ask", book=book_ref(book_id), mode=request.mode, start_topic=request.start_topic,
              requested_topic=request.topic is not None, question_chars=len(request.question),
              history_roles=[turn.role for turn in request.history], previews={"question": request.question})
    context = {"book_id": book_id, **request.model_dump(), "history_messages": len(request.history)}
    observe_span(input=context)
    book = get_book(state.shelf, book_id, ready=True)
    profiles = require_profiles(http_request, book_ref(book_id))
    observe_span(input={**context, "titles": [book["title"]]})
    topic = None
    learning_path = None
    if request.mode == "overview" or (request.topic and request.mode in {"learn", "practice"}):
        learning_path = await asyncio.to_thread(guide, book_id, http_request)
    if request.topic and request.mode in {"learn", "practice"}:
        topic = next((item for item in learning_path["topics"] if item["id"] == request.topic), None)
        if topic is None:
            http_request.state.failure_code = "unknown_topic"
            http_request.state.failure_stage = "request_validation"
            raise HTTPException(422, "这个主题不在当前书籍的学习路径中，请重新选择。")

    session = AnswerSession(shelf=state.shelf, client=state.client, stats=state.model_stats, profiles=profiles)
    pdf_url = "/api/book/pdf" if book_id == DEFAULT_ID else book["pdf_url"]

    async def generate():
        async with aclosing(session.events(request, book_id, book, pdf_url, topic, learning_path)) as events:
            async for name, payload in events:
                if name == "failure":
                    http_request.state.stream_failure = True
                    http_request.state.failure_stage = session.stage
                    http_request.state.failure_code = payload["code"]
                yield name, payload

    return event_response(generate())
