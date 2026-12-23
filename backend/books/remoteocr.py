import base64
import logging
import re
import time
from concurrent.futures import CancelledError
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from math import isfinite
from uuid import uuid4

import httpx
import pymupdf

from backend.books.book_metadata import FRONT_PAGES
from backend.observability.diagnostics import (diagnostic_id, elapsed_ms, log_input, log_output, safe_upstream_code, trace_headers,
                         trace_span, upstream_request_id)

SUBMIT_URL = "https://ocr.invalid/submit"
RESULT_URL = "https://ocr.invalid/result"
KIE_URL = "https://ocr.invalid/extract"
MAX_ENCODED_BYTES = 10_000_000
KIE_TEXT = "页面完整原文"
KIE_TITLE = "明确标注的书名"
KIE_AUTHOR = "明确标注的原作者"
PENDING = re.compile(r"处理中|处理未完成|任务未完成|排队|暂未|暂无|尚未|未查询到|未查到|结果不存在|pending|processing|running|not ready|not found", re.I)
LOG = logging.getLogger("book_assistant.remoteocr")


class OCRError(Exception):
    def __init__(self, message, unavailable=False, transient=False):
        super().__init__(message)
        self.unavailable = unavailable
        self.transient = transient


@dataclass(frozen=True)
class OCRBlock:
    text: str
    box: tuple[float, float, float, float] | None
    title: bool = False
    metadata: bool = False


class TableText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"}:
            self.parts.append(" ")
        if tag == "tr":
            self.parts.append("\n")


def encode_page(page):
    scale = min(200 / 72, 3800 / max(page.rect.width, page.rect.height, 1))
    for quality in (86, 70, 60):
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False)
        if min(pixmap.width, pixmap.height) < 15:
            raise OCRError("扫描页尺寸太小，无法识别。")
        encoded = base64.b64encode(pixmap.tobytes("jpeg", jpg_quality=quality))
        if len(encoded) <= MAX_ENCODED_BYTES:
            return encoded.decode("ascii"), pixmap.width, pixmap.height
        scale *= 0.8
    raise OCRError("扫描页图像超过默认 OCR 的请求大小上限。")


def block_box(value, x_scale, y_scale):
    if not isinstance(value, list) or len(value) != 4:
        return None
    if not all(isinstance(n, (float, int)) and isfinite(n) for n in value):
        return None
    x0, y0, x1, y1 = value
    return x0 * x_scale, y0 * y_scale, x1 * x_scale, y1 * y_scale


def page_blocks(result, page, image_width, image_height):
    for item in result:
        if not isinstance(item, dict):
            continue
        pages = item.get("pages") or []
        chosen = next((entry for entry in pages if isinstance(entry, dict) and str(entry.get("page_id")) == "0"), None)
        if chosen is None and len(pages) == 1 and isinstance(pages[0], dict) and pages[0].get("page_id") is None:
            chosen = pages[0]
        parsed = []
        if chosen:
            width = chosen.get("width")
            height = chosen.get("height")
            x_scale = page.rect.width / (width if isinstance(width, (int, float)) and width > 0 else image_width)
            y_scale = page.rect.height / (height if isinstance(height, (int, float)) and height > 0 else image_height)
            for block in chosen.get("content") or []:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind in {"text", "title", "equation"} and isinstance(block.get("text"), str):
                    value = unescape(block["text"]).strip()
                    if value:
                        parsed.append(OCRBlock(value, block_box(block.get("pos"), x_scale, y_scale), kind == "title"))
                elif kind in {"image", "table"}:
                    for part in block.get("blocks") or []:
                        if not isinstance(part, dict):
                            continue
                        value = part.get("content") if part.get("type") in {"image_caption", "table_caption"} else None
                        if part.get("type") == "table_body" and isinstance(part.get("html"), str):
                            table = TableText()
                            table.feed(unescape(part["html"]))
                            value = "".join(table.parts)
                        if isinstance(value, str) and value.strip():
                            parsed.append(OCRBlock(unescape(value).strip(), block_box(part.get("pos"), x_scale, y_scale)))
        if parsed:
            return parsed
        markdown = item.get("markdown")
        if isinstance(markdown, str):
            for part in re.split(r"\n\s*\n", unescape(markdown)):
                part = re.sub(r"!\[[^\]\n]*\]\([^\n]*?\)", "", part).strip()
                title = bool(re.match(r"^#{1,6}\s+", part))
                part = re.sub(r"^#{1,6}\s+", "", part).strip()
                if part:
                    parsed.append(OCRBlock(part, None, title))
        if parsed:
            return parsed
    return []


class OCRService:
    label = "默认 OCR"
    submit_operation = "submit"

    def __init__(self, client, key, cancelled=None):
        self.client = client
        self.headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                        "Device-Uuid": str(uuid4())}
        self.cancelled = cancelled
        self.unavailable = ""
        self.transient_failures = 0

    def request(self, method, url, **kwargs):
        if self.cancelled and self.cancelled():
            raise CancelledError()
        operation = "poll" if method == "GET" else self.submit_operation
        level = logging.DEBUG if operation == "poll" else logging.INFO
        with trace_span("ocr.http", kind="client", level=level, operation=operation) as span:
            body = kwargs.get("json", {})
            form = {key: body[key] for key in ("image_type", "return_mode", "html_escape") if key in body}
            if operation == "poll":
                form["task_id"] = diagnostic_id(kwargs.get("params", {}).get("requestId"))
            else:
                form.update(encoded_bytes=len(body.get("image", "")), sequence_id=diagnostic_id(body.get("seqid")))
                if operation == "kie":
                    form["requested_fields"] = list(body["schema"]["properties"])
            log_input("ocr.http", operation=operation, method=method, **form)
            return self.request_payload(method, url, operation, span, **kwargs)

    def request_payload(self, method, url, operation, span, **kwargs):
        start = time.monotonic()
        try:
            response = self.client.request(method, url, headers={**self.headers, **trace_headers()}, **kwargs)
            span.attributes.update(upstream_status=response.status_code, upstream_request=upstream_request_id(response))
            log_output(response_bytes=len(response.content))
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            polling = status in {404, 425, 503} and method == "GET"
            code = "-"
            try:
                body = exc.response.json()
                if isinstance(body, dict):
                    code = safe_upstream_code(body.get("code"))
            except ValueError:
                pass
            span.attributes["upstream_code"] = code
            log_output(reason="pending" if polling else "http_error")
            LOG.log(logging.DEBUG if polling else logging.WARNING,
                    "remoteocr.http operation=%s status=%s api_code=%s upstream_request=%s time_ms=%s",
                    operation, status, code, upstream_request_id(exc.response), elapsed_ms(start))
            if status in {401, 403}:
                raise OCRError(f"{self.label}鉴权失败，请确认密钥已开通对应接口。", unavailable=True) from None
            if status == 429:
                raise OCRError(f"{self.label}调用受限，请稍后重试。", unavailable=True) from None
            if polling:
                span.attributes["outcome"] = "pending"
                return {}
            raise OCRError(f"{self.label}请求失败（HTTP {status}）。", transient=status >= 500) from None
        except httpx.RequestError as exc:
            span.attributes["network_error"] = type(exc).__name__
            log_output(reason="network_error")
            LOG.warning("remoteocr.network operation=%s type=%s time_ms=%s", operation, type(exc).__name__, elapsed_ms(start))
            raise OCRError(f"连接{self.label}失败或超时，请检查网络后重试。", transient=True) from None
        except ValueError:
            log_output(reason="invalid_json")
            LOG.warning("remoteocr.invalid_json operation=%s status=%s upstream_request=%s time_ms=%s",
                        operation, response.status_code, upstream_request_id(response), elapsed_ms(start))
            raise OCRError(f"{self.label}返回了无法解析的响应。", transient=True) from None
        if not isinstance(payload, dict):
            log_output(reason="invalid_payload_type", payload_type=type(payload).__name__)
            raise OCRError(f"{self.label}响应格式异常。", transient=True)
        code = safe_upstream_code(payload.get("code"))
        span.attributes["upstream_code"] = code
        data = payload.get("data")
        words = data.get("words_result") if isinstance(data, dict) else None
        task_id = payload.get("requestId") or (data.get("requestId") if isinstance(data, dict) else data)
        log_output(flag=safe_upstream_code(payload.get("flag")), task_id=diagnostic_id(task_id) if code == "10000" else None,
                   result_type=type(words).__name__ if words is not None else None,
                   result_items=len(words) if isinstance(words, (list, dict)) else None)
        level = logging.WARNING if method == "POST" and code not in {"-", "10000"} else logging.DEBUG
        LOG.log(level, "remoteocr.http operation=%s status=%s api_code=%s upstream_request=%s time_ms=%s",
                operation, response.status_code, code, upstream_request_id(response), elapsed_ms(start))
        return payload

    @staticmethod
    def words(payload):
        data = payload.get("data")
        if str(payload.get("code")) == "10000" and str(payload.get("flag")) == "1" and isinstance(data, dict):
            return data.get("words_result")
        return None

    def error(self, payload):
        message = str(payload.get("message") or payload.get("msg") or "")
        if re.search(r"鉴权|认证|未授权|无权限|失效|unauthori[sz]ed|forbidden|subscription", message, re.I):
            return OCRError(f"{self.label}鉴权失败，请确认密钥已开通对应接口。", unavailable=True)
        if re.search(r"限流|限额|配额|欠费|余额|quota|rate limit|balance", message, re.I):
            return OCRError(f"{self.label}调用受限，请检查账户额度或稍后重试。", unavailable=True)
        code = str(payload.get("code") or "")
        suffix = f"（{code}）" if re.fullmatch(r"-?\d{1,10}", code) else ""
        return OCRError(f"{self.label}未能解析这一页{suffix}。", unavailable=code in {"-1", "10304"})

    def recognize(self, page, image=None):
        if self.unavailable:
            raise OCRError(self.unavailable, unavailable=True)
        try:
            result = self.parse(page, *(image or encode_page(page)))
        except OCRError as exc:
            if exc.unavailable:
                self.unavailable = str(exc)
            elif exc.transient:
                self.transient_failures += 1
                if self.transient_failures >= 2:
                    self.unavailable = str(exc)
                    LOG.info("remoteocr.paused provider=%s consecutive_failures=%s", self.label, self.transient_failures)
            else:
                self.transient_failures = 0
            raise
        self.transient_failures = 0
        return result


class RemoteOCR(OCRService):
    def __init__(self, client, key, poll_timeout=75, poll_interval=1.5, cancelled=None, *,
                 url=SUBMIT_URL, result_url=RESULT_URL):
        super().__init__(client, key, cancelled)
        self.url = url
        self.result_url = result_url
        self.poll_timeout = poll_timeout
        self.poll_interval = poll_interval

    def parse(self, page, encoded, width, height):
        payload = self.request("POST", self.url, json={"image": encoded, "image_type": 1,
            "return_mode": 1, "seqid": uuid4().hex, "html_escape": True})
        found = self.words(payload)
        if isinstance(found, list):
            return page_blocks(found, page, width, height)
        data = payload.get("data")
        request_id = payload.get("requestId") or (data.get("requestId") if isinstance(data, dict) else data)
        if not isinstance(request_id, str) or not request_id:
            raise self.error(payload)
        deadline = time.monotonic() + self.poll_timeout
        while time.monotonic() < deadline:
            time.sleep(min(self.poll_interval, max(0, deadline - time.monotonic())))
            payload = self.request("GET", self.result_url, params={"requestId": request_id})
            found = self.words(payload)
            if isinstance(found, list):
                return page_blocks(found, page, width, height)
            message = str(payload.get("message") or payload.get("msg") or "")
            if payload and str(payload.get("code")) != "10000" and not PENDING.search(message):
                raise self.error(payload)
        raise OCRError("等待默认 OCR 结果超时，请稍后重试。", transient=True)


class BackupOCR(OCRService):
    label = "备用 OCR（Backup OCR）"
    submit_operation = "kie"

    def __init__(self, client, key, cancelled=None, *, url=KIE_URL):
        super().__init__(client, key, cancelled)
        self.url = url

    def parse(self, page, encoded, width, height):
        if min(width, height) < 20:
            raise OCRError("扫描页图像尺寸小于备用 OCR 的要求。")
        fields = [KIE_TEXT]
        if page.number < FRONT_PAGES:
            fields.extend((KIE_TITLE, KIE_AUTHOR))
        # The KIE service accepts only the type key inside each property.
        properties = {field: {"type": "string"} for field in fields}
        payload = self.request("POST", self.url, timeout=55, json={"image": encoded, "image_type": 1,
            "seqid": uuid4().hex, "html_escape": True, "schema": {"type": "object", "properties": properties}})
        words = self.words(payload)
        if not isinstance(words, dict):
            raise self.error(payload)

        value = words.get(KIE_TEXT)
        if not isinstance(value, str) or value.strip() in {"", "无", "无可读文字", "未识别到文字"}:
            return []
        blocks = [OCRBlock(part.strip(), None) for part in re.split(r"\n\s*\n", unescape(value)) if part.strip()]
        for label, field in (("书名", KIE_TITLE), ("作者", KIE_AUTHOR)):
            value = words.get(field)
            if field in properties and isinstance(value, str) and value.strip():
                entry = " ".join(unescape(value).split())[:120]
                blocks.append(OCRBlock(f"{label}：{entry}", None, metadata=True))
        return blocks
