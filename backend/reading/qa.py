import asyncio
import logging
from contextlib import aclosing
from dataclasses import replace
from time import monotonic

import httpx
from pydantic import ValidationError

from backend.observability.diagnostics import (book_ref, elapsed_ms, exception_location, log_input, log_output,
                                               observe_span, trace_span, upstream_request_id, validation_fields)
from backend.reading.answers import Question, checked_answer, local_practice_prompt, stream_model
from backend.reading.learning import matched_card
from backend.reading.model_client import (MODEL_CONTENT_CODES, AnswerCheckError, ModelContentRejected,
                                          ModelStreamError)
from backend.reading.model_retry import ModelRun, retryable


QA_LOG = logging.getLogger("book_assistant.qa")


class AnswerModel:
    """Keep each reply paired with the evidence actually sent on its final attempt."""

    def __init__(self, profiles, client, stats, request, title):
        self.run = ModelRun(profiles)
        self.client = client
        self.stats = stats
        self.request = request
        self.title = title
        self.reply = ""
        self.sent_passages = []

    async def stream(self, evidence, hints, *, repair=False):
        self.reply = ""

        def call(profile, attempt):
            self.sent_passages = evidence
            if profile.local_qwen3:
                # Keep the strongest matches while leaving room for instructions and recent dialogue.
                self.sent_passages = [replace(passage, text=passage.text[:420]) for passage in evidence[:5]]
            return stream_model(self.client, profile, self.request, self.sent_passages, self.title, hints,
                                attempt=attempt, repair=repair, stats=self.stats)

        async with aclosing(self.run.stream(call)) as upstream:
            async for kind, output in upstream:
                if kind == "complete":
                    self.reply = output
                elif kind == "writing":
                    yield "phase", {"phase": "writing"}
                else:
                    yield kind, output


async def retrieve(shelf, book_id, request, topic, learning_path, practice, start):
    ref = book_ref(book_id)
    with trace_span("qa.retrieve", book=ref) as retrieval:
        previous_questions = [item.content for item in request.history if item.role == "user"]
        context_turns = 1 if request.mode == "ask" else 2
        previous = " ".join(previous_questions[-context_turns:])
        query = request.question
        if topic:
            query = f'{query} {topic["title"]}' if request.start_topic else query
            previous = f'{previous} {topic["title"]}'
        log_input("qa.retrieve", book=ref, mode=request.mode, query_chars=len(query),
                  context_turns=min(len(previous_questions), context_turns),
                  topic_id=topic["id"] if topic else None)
        observe_span(input={"query": query, "mode": request.mode,
                            "history_messages": min(len(previous_questions), context_turns)})
        library = await asyncio.to_thread(shelf.library, book_id)
        passages = await asyncio.to_thread(library.search, query, previous, guided=request.mode != "ask")
        anchors = [library.by_id[cid] for cid in practice.source_ids[:4] if cid in library.by_id] if practice else []
        if request.mode == "overview":
            anchors = [library.by_id[item["id"]] for section in learning_path["topics"] for item in section["sources"][:2]]
        elif topic and (request.start_topic or request.mode == "practice"):
            topic_sources = topic["sources"][:2] if practice else topic["sources"]
            anchors.extend(library.by_id[item["id"]] for item in topic_sources)
        if anchors or practice:
            passages = list({p.id: p for p in [*anchors, *passages]}.values())[:8 if practice else 15]
        QA_LOG.info("qa.search book=%s practice_feedback=%s candidates=%s chapters=%s time_ms=%s",
                    ref, practice is not None, len(passages),
                    len({p.chapter for p in passages}), elapsed_ms(start))
        if QA_LOG.isEnabledFor(logging.DEBUG):
            QA_LOG.debug("qa.hits book=%s pages=%s", ref, [p.pages for p in passages])
        retrieval.attributes.update(candidates=len(passages), chapters=len({p.chapter for p in passages}))
        log_output(hits=[{"id": p.id, "pages": p.pages} for p in passages])
        observe_span(output={"passages": [{"id": p.id, "section": p.title, "pdf_pages": list(p.pages)}
                                          for p in passages]})
    return library, passages, f"{query} {previous}"


def validate(reply, candidates, *, attempt, pdf_url, validation):
    with trace_span("qa.validate_reply", attempt=attempt, evidence=len(candidates)) as span:
        log_input("qa.validate_reply", attempt=attempt, reply_chars=len(reply), evidence=len(candidates),
                  guided=validation["guided"], practice=validation["practice"] is not None)
        checks = []
        try:
            result = checked_answer(reply, candidates, pdf_url, checks=checks, **validation)
        except AnswerCheckError as exc:
            span.attributes["reason"] = str(exc)
            raise
        except ValidationError as exc:
            span.attributes["fields"] = validation_fields(exc.errors(include_input=False))
            raise
        finally:
            observe_span(citation_checks=checks)
        span.attributes.update(outcome=result["status"], citations=len(result.get("sources", [])))
        log_output(source_ids=[source["id"] for source in result.get("sources", [])],
                   analysis_points=len(result.get("analysis", [])))
        observe_span(output={"status": result["status"], "sources": result.get("sources", [])})
        return result


def describe_failure(exc, *, ref, stage, run, start):
    """Map technical failures to stable client codes without exposing upstream payloads."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        QA_LOG.warning("qa.failure book=%s stage=%s upstream_status=%s upstream_code=%s upstream_request=%s attempts=%s time_ms=%s",
                       ref, stage, status, exc.response.extensions.get("book_error_code", "-"),
                       upstream_request_id(exc.response), run.attempts, elapsed_ms(start))
        message = {
            401: "模型服务拒绝了密钥，请在「模型配置」检查后重试。",
            403: "模型服务拒绝访问，请检查密钥权限和模型授权。",
            429: "模型服务当前达到调用限额，请稍后重试。",
        }.get(status, f"模型暂时无法回答（HTTP {status}），请稍后重试。")
        if run.position:
            message = f"自动切换后，当前及备用模型仍无法完成回答（HTTP {status}）。请稍后再试。"
        elif retryable(exc):
            message = f"模型服务暂时无法响应（HTTP {status}），自动重试后仍未成功。请稍后再试。"
        return f"upstream_http_{status}", message
    if isinstance(exc, ModelStreamError):
        QA_LOG.warning("qa.failure book=%s stage=%s reason=%s upstream_status=%s upstream_code=%s upstream_request=%s attempts=%s time_ms=%s",
                       ref, stage, str(exc), exc.status, exc.code, exc.request_id, run.attempts, elapsed_ms(start))
        message = "已尝试当前及备用模型，仍未收到完整回答。" if run.position else "自动重试后仍未收到完整回答，请稍后再试。"
        return str(exc), message
    if isinstance(exc, (httpx.RequestError, TimeoutError)):
        QA_LOG.warning("qa.failure book=%s stage=%s type=%s attempts=%s time_ms=%s",
                       ref, stage, type(exc).__name__, run.attempts, elapsed_ms(start))
        message = ("已尝试当前及备用模型，连接失败或等待回复超时。" if run.position else
                   "连接失败或等待回复超时，自动重试后仍未成功。请稍后再试。")
        return "upstream_connection", message
    if isinstance(exc, (OSError, KeyError)):
        QA_LOG.error("qa.failure book=%s stage=%s type=%s time_ms=%s", ref, stage, exception_location(exc), elapsed_ms(start))
        return "library_read_error", "读取知识库时遇到问题，请重试。"
    if isinstance(exc, (ValueError, TypeError, AttributeError)):
        reason = str(exc) if isinstance(exc, AnswerCheckError) else (
            "schema_validation" if isinstance(exc, ValidationError) else type(exc).__name__)
        fields = validation_fields(exc.errors(include_input=False)) if isinstance(exc, ValidationError) else "-"
        QA_LOG.warning("qa.failure book=%s stage=%s reason=%s fields=%s time_ms=%s",
                       ref, stage, reason, fields, elapsed_ms(start))
        return reason, "这次回复未通过格式或引用核对，请重试。"
    QA_LOG.error("qa.unhandled book=%s stage=%s %s time_ms=%s",
                 ref, stage, exception_location(exc), elapsed_ms(start))
    return "internal_error", "处理回复时遇到内部错误，请凭请求编号查看日志。"


class AnswerSession:
    """One question. Emit domain events and retain the current stage for diagnostics."""

    def __init__(self, *, shelf, client, stats, profiles):
        self.shelf = shelf
        self.client = client
        self.stats = stats
        self.profiles = profiles

    async def events(self, request: Question, book_id, book, pdf_url, topic=None, learning_path=None):
        ref = book_ref(book_id)
        start = monotonic()
        self.stage = "search"
        model = AnswerModel(self.profiles, self.client, self.stats, request, book["title"])
        run = model.run
        practice = request.previous_practice()

        def failed(code, message, *, retryable=True):
            failure = {"code": code, "message": message, "retryable": retryable}
            log_output(answer_status="failed", attempts=run.attempts, fallback_count=run.position, retryable=retryable)
            observe_span(output=failure)
            return "failure", failure

        QA_LOG.info("qa.start book=%s mode=%s topic_selected=%s question_chars=%s history_messages=%s",
                    ref, request.mode, topic is not None, len(request.question), len(request.history))
        try:
            yield "phase", {"phase": "search"}
            library, passages, search_text = await retrieve(
                self.shelf, book_id, request, topic, learning_path, practice, start,
            )
            self.stage = "model"
            yield "phase", {"phase": "answer", "candidates": len(passages)}
            hints = topic
            if hints is None and passages and request.mode in {"auto", "experience", "practice"}:
                hints = await asyncio.to_thread(matched_card, library, search_text, passages, book["pdf_url"])
            async with aclosing(model.stream(passages, hints)) as events:
                async for update in events:
                    yield update
            self.stage = "citations"
            validation = {"guided": request.mode != "ask", "clarification_remaining": request.clarification_remaining(),
                          "practice": practice}

            def check():
                return validate(model.reply, model.sent_passages, attempt=run.attempts,
                                pdf_url=pdf_url, validation=validation)

            try:
                outcome = check()
            except (AnswerCheckError, ValidationError) as exc:
                reason = str(exc) if isinstance(exc, AnswerCheckError) else "schema_validation"
                fields = validation_fields(exc.errors(include_input=False)) if isinstance(exc, ValidationError) else "-"
                QA_LOG.warning("qa.repair book=%s reason=%s fields=%s", ref, reason, fields)
                self.stage = "repair"
                yield "answer_repair", {}
                async with aclosing(model.stream(passages, hints, repair=True)) as events:
                    async for update in events:
                        yield update
                self.stage = "citations"
                try:
                    outcome = check()
                except (AnswerCheckError, ValidationError) as repair_error:
                    if passages and isinstance(repair_error, AnswerCheckError) and str(repair_error) in {
                        "no_verified_citations", "analysis_without_verified_citations"
                    }:
                        outcome = {"status": "insufficient"}
                    elif not practice:
                        raise
                    else:
                        outcome = local_practice_prompt(practice, passages)
                        QA_LOG.warning("qa.practice_continued_locally book=%s reason=repair_unverified", ref)
            if outcome["status"] == "insufficient":
                self.stage = "context_answer"
                QA_LOG.info("qa.context_answer book=%s reason=insufficient_evidence", ref)
                yield "context_answer", {}
                hints = None
                async with aclosing(model.stream([], hints, repair=True)) as events:
                    async for update in events:
                        yield update
                try:
                    outcome = check()
                except (AnswerCheckError, ValidationError) as exc:
                    QA_LOG.warning("qa.context_answer_unverified book=%s reason=%s",
                                   ref, str(exc) if isinstance(exc, AnswerCheckError) else "schema_validation")
                    if not practice:
                        raise
                    outcome = local_practice_prompt(practice, passages)
                if outcome["status"] == "insufficient" and practice:
                    outcome = local_practice_prompt(practice, passages)
            if outcome.get("sources"):
                yield "phase", {"phase": "citations"}
        except asyncio.CancelledError:
            QA_LOG.info("qa.cancelled book=%s stage=%s time_ms=%s", ref, self.stage, elapsed_ms(start))
            raise
        except ModelContentRejected as exc:
            QA_LOG.warning("qa.content_rejected book=%s stage=%s upstream_status=%s upstream_code=%s upstream_request=%s attempts=%s time_ms=%s",
                           ref, self.stage, exc.status, exc.code, exc.request_id, run.attempts, elapsed_ms(start))
            message = f"{MODEL_CONTENT_CODES[exc.code]}（错误码 {exc.code}）。"
            if not (practice and topic):
                yield failed(f"content_rejected_{exc.code}", message, retryable=False)
                return
            outcome = {
                "status": "practice_review",
                "notice": message,
                "review": topic.get("review") or "把你的做法写成一步能执行的行动，并写下你准备观察什么结果。",
                "question": topic["reflection"],
                "sources": topic["sources"][:1],
            }
        except Exception as exc:
            code, message = describe_failure(exc, ref=ref, stage=self.stage, run=run, start=start)
            yield failed(code, message)
            return
        QA_LOG.info("qa.complete book=%s outcome=%s analysis_points=%s citations=%s time_ms=%s", ref,
                    outcome["status"], len(outcome.get("analysis", [])), len(outcome.get("sources", [])), elapsed_ms(start))
        if run.position and outcome["status"] != "practice_review":
            outcome["fallback_model"] = run.profile.label
        log_output(answer_status=outcome["status"], attempts=run.attempts, fallback_count=run.position,
                   analysis_points=len(outcome.get("analysis", [])),
                   source_ids=[source["id"] for source in outcome.get("sources", [])],
                   previews={"answer": outcome.get("principle") or outcome.get("message") or outcome.get("question")})
        observe_span(output=outcome)
        yield "answer", outcome
