import asyncio
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend.app import app
from backend.observability.store import ModelStats
from backend.reading.library import Passage
from backend.reading.model_settings import ModelSettings, PRESETS, ProfileInput


def sse(value, *, finished=True, complete=True):
    choice = {"delta": {"content": json.dumps(value, ensure_ascii=False)}}
    if finished:
        choice["finish_reason"] = "stop"
    text = f"data: {json.dumps({'choices': [choice]})}\n\n"
    return httpx.Response(200, text=text + ("data: [DONE]\n\n" if complete else ""))


def events(response):
    return [(name.removeprefix("event: "), json.loads(body.removeprefix("data: ")))
            for name, body in (frame.splitlines() for frame in response.text.strip().split("\n\n"))]


class ModelFailoverTest(unittest.IsolatedAsyncioTestCase):
    async def test_retry_and_fallback(self):
        with (TemporaryDirectory() as directory,
              patch.dict(os.environ, {"READER_API_KEY": "fixture-primary-key", "READER_MODEL": ""}),
              patch("backend.reading.model_retry.RETRY_DELAYS", (0, 0, 0))):
            root = Path(directory)
            settings = ModelSettings(root / "settings.sqlite3")
            settings.save(ProfileInput(**{**PRESETS["openai"], "provider": "openai", "model": "missing-key"}))
            settings.save(ProfileInput(**{**PRESETS["ollama"], "provider": "ollama", "label": "本机备用",
                                           "model": "qwen3:14b"}))
            app.state.models = settings
            app.state.model_stats = ModelStats(root / "stats.sqlite3")
            app.state.roundtable_slots = asyncio.Semaphore(4)
            quote = "这是一段可从原文逐字核对的引用。"
            passages = [Passage(f"C{i:04}", "章节", "小节", "正文", (i, i), quote) for i in range(1, 7)]
            app.state.shelf = SimpleNamespace(library=lambda _: SimpleNamespace(search=lambda *a, **kw: passages))
            book = {"title": "测试书籍", "pdf_url": "/test.pdf"}
            calls = []
            reply = {"status": "answered", "principle": "实测回复", "advice": "做一次简单练习。",
                     "sources": [{"id": "C0001", "quote": quote}]}

            def upstream(request):
                payload = json.loads(request.content)
                context = json.loads(payload["messages"][-1]["content"])
                model, question = payload["model"], context["question"]
                calls.append(model)
                if model == "gpt-4o-mini":
                    if question == "审核示例":
                        return httpx.Response(500, json={"code": 20001})
                    if question == "流中断":
                        return sse(reply, finished=False, complete=False)
                    if question == "密钥错误":
                        return httpx.Response(401, json={"error": {"message": "Rejected fixture-primary-key"}})
                    if question == "限流示例":
                        return httpx.Response(429)
                    raise httpx.ReadTimeout("read timeout", request=request)
                self.assertEqual(model, "qwen3:14b")
                if question == "全部失败":
                    return httpx.Response(503)
                if context.get("stage") == "summary":
                    return sse({"overview": "圆桌已改用备用模型。"})
                self.assertEqual(len(context["passages"]), 5)
                return sse(reply)

            async def discuss(shelf, books, discussion, complete):
                text = await complete("总结讨论", {"question": discussion.question, "stage": "summary"}, [], 100)
                yield "summary", {**json.loads(text), "perspectives": 0, "exchanges": 0}

            async with (httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider,
                        httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                          base_url="http://localhost") as client):
                app.state.client = provider
                with patch("backend.api.reading.get_book", return_value=book), patch("backend.api.reading.discuss", discuss):
                    for question in ("读取超时", "流中断", "限流示例", "密钥错误"):
                        calls.clear()
                        response = await client.post("/api/ask", json={"question": question})
                        frames = events(response)
                        retries = 0 if question == "密钥错误" else 3
                        self.assertEqual(calls, ["gpt-4o-mini"] * (1 + retries) + ["qwen3:14b"])
                        self.assertEqual([body["retry"] for name, body in frames if name == "model_retry"],
                                         list(range(1, retries + 1)))
                        self.assertIn(("model_fallback", {"from_model": "默认模型", "model": "本机备用"}), frames)
                        self.assertEqual(frames[-1][0], "answer")
                        self.assertEqual(frames[-1][1]["sources"][0]["id"], "C0001")
                        self.assertEqual(frames[-1][1]["fallback_model"], "本机备用")
                        trace = (await client.get("/api/observations/" + response.headers["x-request-id"])).json()
                        model_spans = [span for span in trace["spans"] if span["name"] == "model.chat"]
                        self.assertIn("reply", model_spans[-1]["output"])
                        first = model_spans[0]["output"]
                        if question == "流中断":
                            self.assertEqual(json.loads(model_spans[0]["partial_reply"]), reply)
                        self.assertEqual(len(model_spans[-1]["input"]["pdf_pages"]), 5)
                        if question == "读取超时":
                            self.assertEqual(first["error"]["type"], "ReadTimeout")
                            self.assertIsNone(first["response"])
                        elif question == "密钥错误":
                            self.assertEqual(first["response"]["status"], 401)
                            self.assertIn("Rejected [已隐藏]", first["response"]["body_preview"])
                            self.assertNotIn("fixture-primary-key", json.dumps(trace))
                        else:
                            self.assertEqual(first["status"], "error")
                            self.assertIsNotNone(first["response"])

                    calls.clear()
                    failed = events(await client.post("/api/ask", json={"question": "全部失败"}))
                    self.assertEqual(calls, ["gpt-4o-mini"] * 4 + ["qwen3:14b"] * 4)
                    self.assertEqual(failed[-1][0], "failure")
                    self.assertIn("当前及备用模型", failed[-1][1]["message"])

                    calls.clear()
                    moderated = events(await client.post("/api/ask", json={"question": "审核示例"}))
                    self.assertEqual(calls, ["gpt-4o-mini"])
                    self.assertFalse(moderated[-1][1]["retryable"])

                    calls.clear()
                    roundtable = events(await client.post("/api/roundtable", json={
                        "question": "圆桌回退", "book_ids": ["carnegie", "a" * 64],
                    }))
                    self.assertEqual(calls, ["gpt-4o-mini"] * 4 + ["qwen3:14b"])
                    self.assertEqual(roundtable[-1][1]["fallback_models"], ["本机备用"])
                self.assertEqual(settings.active().id, "default_chat")

                invalid = await client.post("/api/ask", json={"question": ""})
                snapshot = (await client.get("/api/observations/" + invalid.headers["x-request-id"])).json()
                output = snapshot["spans"][0]["output"]
                self.assertEqual(output["response"]["status"], 422)
                self.assertIn("detail", output["response"]["body_preview"])
