import asyncio
import json
import logging
from contextlib import contextmanager
from time import monotonic

import httpx

from backend.observability.diagnostics import (REQUEST_ID, diagnostic_model, elapsed_ms, log_input, log_output, observe_span,
                                               payload_preview, redact_log_text, safe_upstream_code, trace_headers,
                                               trace_span, upstream_request_id)
from backend.observability.model_calls import call_business, model_call


QA_LOG = logging.getLogger("book_assistant.qa")
ANSWER_TOKEN_BUDGET = 10000
MODEL_CONTENT_CODES = {
    "20001": "本轮请求未通过默认平台的内容审核",
    "20002": "本轮回复未通过默认平台的内容审核",
    "content_filter": "本轮回复未通过模型服务的内容审核",
    "content_policy_violation": "本轮请求未通过模型服务的内容审核",
}


class AnswerCheckError(ValueError):
    pass


class ModelStreamError(Exception):
    def __init__(self, reason, response, code="-"):
        super().__init__(reason)
        self.code = code
        self.status = response.status_code
        self.request_id = upstream_request_id(response)


class ModelContentRejected(ModelStreamError):
    def __init__(self, code, response):
        super().__init__("content_rejected", response, code)


def moderation_code(code, provider):
    return code in MODEL_CONTENT_CODES and (not code.isdecimal() or provider == "default_chat")


def model_error_code(packet):
    if not isinstance(packet, dict):
        return ""
    error = packet.get("error")
    nested_code = error.get("code") if isinstance(error, dict) else None
    return str(nested_code or packet.get("code", ""))


async def read_model_http_error(response):
    # A provider may send errors as either a JSON object or an SSE data record.
    limit = 8192
    body = bytearray()
    try:
        async with asyncio.timeout(2):
            async for chunk in response.aiter_bytes():
                body.extend(chunk[:limit - len(body)])
                if len(body) >= limit:
                    break
    except (TimeoutError, httpx.RequestError):
        pass
    return body.decode("utf-8", errors="replace")


def model_http_error_code(text):
    try:
        return model_error_code(json.loads(text))
    except ValueError:
        for line in text.splitlines():
            if not line.startswith("data:"):
                continue
            try:
                code = model_error_code(json.loads(line[5:]))
            except ValueError:
                continue
            if code:
                return code
        return ""


@contextmanager
def record_model_reply(content, api_key):
    try:
        yield
    except BaseException:
        if content:
            observe_span(partial_reply=redact_log_text("".join(content), api_key))
        raise
    finally:
        if content:
            log_output(reply=redact_log_text("".join(content), api_key))


async def stream_completion(client, profile, system_prompt, context, passages, *, attempt, repair=False,
                            thinking=True, token_budget=ANSWER_TOKEN_BUDGET, stats=None, structured=True,
                            timeout=httpx.USE_CLIENT_DEFAULT):
    token_budget = min(token_budget, profile.token_limit)
    payload = {
        "model": profile.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False) if structured else context["question"]},
        ],
        "stream": True,
    }
    if profile.include_usage:
        payload["stream_options"] = {"include_usage": True}
    if profile.token_field != "default":
        payload[profile.token_field] = token_budget
    if structured and profile.json_mode:
        payload["response_format"] = {"type": "json_object"}
    if profile.local_qwen3:
        payload["reasoning_effort"] = "none"
    if profile.local and timeout is httpx.USE_CLIENT_DEFAULT:
        timeout = httpx.Timeout(120.0, connect=15.0)
    stage = context.get("stage", context.get("mode", "ask"))
    model = (diagnostic_model(profile.model) if profile.model != profile.api_key else None) or "custom"
    business = call_business(stage)

    def record_call(span, started_at, duration):
        stats.record(model_call(span.trace_id, span.span_id, REQUEST_ID.get(), started_at, span.status, model,
                                stage, business, {**span.attributes, **span.io_result, "duration_ms": duration}))

    content = []
    with (trace_span("model.chat", kind="client", on_finish=record_call if stats else None,
                     attempt=attempt, passages=len(passages), repair=repair) as span,
          record_model_reply(content, profile.api_key)):
        evidence_chars = sum(len(p.text) for p in passages)
        logged_payload = {
            **payload,
            "model": redact_log_text(profile.model, profile.api_key),
            "messages": [{**message, "content": redact_log_text(message["content"], profile.api_key)}
                         for message in payload["messages"]],
        }
        log_input("model.chat", method="POST", path="/v1/chat/completions", model=model, attempt=attempt, repair=repair,
                  stage=stage, business=business, provider=profile.provider, stream=True, include_usage=profile.include_usage,
                  response_format=payload.get("response_format", {}).get("type"),
                  thinking=False if profile.local_qwen3 else payload.get("chat_template_kwargs", {}).get("enable_thinking"),
                  token_field=profile.token_field, token_limit=token_budget,
                  history_messages=len(context.get("history", [])), peer_statements=len(context.get("peer_statements", [])),
                  discussion_turns=len(context.get("turns", [])), passage_ids=[p.id for p in passages],
                  evidence_chars=evidence_chars, question_chars=len(context["question"]), payload=logged_payload)
        span.io_result.update(response_phase="connect", sse_frames=0, output_chars=0)
        # Keep local page references separate from the actual outbound JSON.
        observe_span(input={"model": model, "provider": profile.provider,
                            "question": redact_log_text(context["question"], profile.api_key),
                            "history_messages": len(context.get("history", [])), "passage_ids": [p.id for p in passages],
                            "evidence_chars": evidence_chars, "payload": logged_payload,
                            "pdf_pages": {p.id: list(p.pages) for p in passages}})
        start = monotonic()
        received_chars = 0
        first_text_ms = None
        finish = "-"
        usage = {}
        done = False
        QA_LOG.info("model.submit model=%s passages=%s evidence_chars=%s output_token_limit=%s",
                    model, len(passages), evidence_chars, token_budget)
        headers = {"Accept": "text/event-stream", **trace_headers()}
        if profile.api_key:
            headers["Authorization"] = f"Bearer {profile.api_key}"
        async with client.stream("POST", profile.endpoint, json=payload, headers=headers,
                                 follow_redirects=False, timeout=timeout) as response:
            span.io_result["response_phase"] = "http"
            upstream_id = upstream_request_id(response)
            span.attributes.update(upstream_status=response.status_code, upstream_request=upstream_id,
                                   time_to_headers_ms=elapsed_ms(start))
            observe_span(attributes=dict(span.attributes))
            QA_LOG.debug("model.response status=%s time_to_headers_ms=%s upstream_request=%s",
                         response.status_code, span.attributes["time_to_headers_ms"], upstream_id)

            def record_error(reason, body="", code="-"):
                log_output(reason=reason)
                if reason == "content_rejected":
                    log_output(provider_detail=MODEL_CONTENT_CODES[code])
                if profile.api_key:
                    body = body.replace(profile.api_key, "[已隐藏]")
                observe_span(output={
                    "status": "error",
                    "error": {"reason": reason, "code": code},
                    "response": {"status": response.status_code, "request_id": upstream_id,
                                 "body_preview": payload_preview(body) if body else None},
                })

            if not response.is_success:
                body = await read_model_http_error(response)
                code = model_http_error_code(body)
                response.extensions["book_error_code"] = safe_upstream_code(code)
                span.attributes["upstream_code"] = safe_upstream_code(code)
                if moderation_code(code, profile.provider):
                    record_error("content_rejected", code=code)
                    raise ModelContentRejected(code, response)
                record_error("upstream_http_error", body, safe_upstream_code(code))
            response.raise_for_status()
            span.io_result["response_phase"] = "sse"
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                span.io_result["sse_frames"] += 1
                value = line[5:].strip()
                if value == "[DONE]":
                    done = True
                    break
                try:
                    packet = json.loads(value)
                except json.JSONDecodeError:
                    record_error("invalid_stream_json", value)
                    raise ModelStreamError("invalid_stream_json", response) from None
                if not isinstance(packet, dict):
                    record_error("invalid_stream_packet", value)
                    raise ModelStreamError("invalid_stream_packet", response)
                code = model_error_code(packet)
                if moderation_code(code, profile.provider):
                    span.attributes["upstream_code"] = code
                    record_error("content_rejected", code=code)
                    raise ModelContentRejected(code, response)
                if packet.get("error") or (code and "choices" not in packet and "usage" not in packet):
                    error_code = safe_upstream_code(code)
                    span.attributes["upstream_code"] = error_code
                    record_error("upstream_stream_error", value, error_code)
                    raise ModelStreamError("upstream_stream_error", response, error_code)
                if isinstance(packet.get("usage"), dict):
                    usage = packet["usage"]
                choices = packet.get("choices") or []
                if not choices:
                    continue
                if not isinstance(choices, list) or not isinstance(choices[0], dict):
                    record_error("invalid_stream_packet", value)
                    raise ModelStreamError("invalid_stream_packet", response)
                choice = choices[0]
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"] if choice["finish_reason"] in {"stop", "length", "content_filter", "tool_calls"} else "other"
                    if finish == "content_filter":
                        span.attributes.update(finish=finish, upstream_code=finish)
                        record_error("content_rejected", code=finish)
                        raise ModelContentRejected(finish, response)
                delta = choice.get("delta") or {}
                if not isinstance(delta, dict):
                    record_error("invalid_stream_packet", value)
                    raise ModelStreamError("invalid_stream_packet", response)
                text = delta.get("content")
                if isinstance(text, str) and text:
                    if first_text_ms is None:
                        first_text_ms = elapsed_ms(start)
                        span.attributes["first_text_ms"] = first_text_ms
                        observe_span(attributes=dict(span.attributes))
                        yield "writing", ""
                    content.append(text)
                    received_chars += len(text)
                    span.io_result["output_chars"] = received_chars
                    if received_chars > 22000:
                        log_output(reason="output_chars_over_limit")
                        raise AnswerCheckError("output_chars_over_limit")
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        prompt_tokens = prompt_tokens if type(prompt_tokens) is int else None
        completion_tokens = completion_tokens if type(completion_tokens) is int else None
        span.attributes.update(finish=finish, done=done, output_chars=received_chars, first_text_ms=first_text_ms,
                               prompt_tokens=prompt_tokens, completion_tokens=completion_tokens)
        QA_LOG.log(logging.INFO if done and finish != "length" else logging.WARNING,
                    "model.complete time_ms=%s first_text_ms=%s chars=%s finish=%s done=%s prompt_tokens=%s completion_tokens=%s upstream_request=%s",
                    elapsed_ms(start), first_text_ms, received_chars, finish, done,
                    prompt_tokens, completion_tokens, upstream_id)
        reply = "".join(content).strip()
        if not reply:
            log_output(reason="empty_model_stream")
            raise ModelStreamError("empty_model_stream", response)
        if not done and finish == "-":
            log_output(reason="incomplete_model_stream")
            raise ModelStreamError("incomplete_model_stream", response)
        if len(profile.api_key) >= 8:
            reply = reply.replace(profile.api_key, "[已隐藏]")
        log_output(response_phase="complete")
        observe_span(output={"reply": redact_log_text("".join(content), profile.api_key)})
        yield "complete", reply
