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
from backend.reading.model_settings import ModelSettings, PRESETS


WRITE = {"X-Book-Settings": "model"}


def reply(text):
    packet = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
    return httpx.Response(200, text=f"data: {json.dumps(packet)}\n\ndata: [DONE]\n\n")


class ModelSettingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_settings_probe_and_shared_model(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"READER_API_KEY": "fixture-default_chat-key", "READER_MODEL": ""}):
            root = Path(directory)
            app.state.models = ModelSettings(root / "settings.sqlite3")
            app.state.model_stats = ModelStats(root / "stats.sqlite3")
            app.state.roundtable_slots = asyncio.Semaphore(4)
            app.state.shelf = SimpleNamespace(library=lambda _: SimpleNamespace(search=lambda *args, **kwargs: [], by_id={}))
            calls = []

            def handle(request):
                self.assertEqual(request.url.host, "models.example.test")
                self.assertEqual(request.headers["Authorization"], "Bearer fixture-compat-key")
                body = json.loads(request.content)
                self.assertEqual(body["model"], "team/model:example")
                self.assertIn("max_tokens", body)
                for field in ("max_completion_tokens", "response_format", "stream_options", "chat_template_kwargs"):
                    self.assertNotIn(field, body)
                question = body["messages"][-1]["content"]
                calls.append(question)
                if question == "这是什么模型？":
                    return reply("这是联调模型。")
                return reply('{"status":"general","principle":"试着写下书中的方法，再用一个新场景检验。"}')

            async def discuss(shelf, books, discussion, complete):
                for stage in ("opening", "reply", "summary"):
                    await complete("回答测试问题", {"question": discussion.question, "stage": stage}, [], 100)
                yield "summary", {"perspectives": len(books), "exchanges": len(books)}

            book = {"title": "测试图书", "pdf_url": "/sample.pdf"}
            async with (httpx.AsyncClient(transport=httpx.MockTransport(handle)) as upstream,
                        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client):
                app.state.client = upstream
                self.assertEqual((await client.get("/api/model-settings")).json()["active_id"], "default_chat")
                profile = {**PRESETS["compatible"], "provider": "compatible", "label": "联调模型",
                           "base_url": "https://models.example.test/v1/chat/completions",
                           "model": "team/model:example", "api_key": "fixture-compat-key"}
                self.assertEqual((await client.post("/api/model-settings", json=profile)).status_code, 403)
                invalid = await client.post("/api/model-settings", headers=WRITE, json={**profile, "base_url": "http://example.test"})
                self.assertEqual(invalid.status_code, 422)
                self.assertNotIn("fixture-compat-key", invalid.text)
                created = await client.post("/api/model-settings", json=profile, headers=WRITE)
                self.assertEqual(created.status_code, 201, created.text)
                self.assertNotIn("fixture-compat-key", created.text)
                pid = created.json()["id"]
                url = f"/api/model-settings/{pid}"
                result = await client.post(f"{url}/test", headers=WRITE, json={"question": "这是什么模型？"})
                self.assertEqual(result.status_code, 200, result.text)
                self.assertEqual(result.json()["answer"], "这是联调模型。")
                activated = await client.put(f"{url}/active", headers=WRITE)
                self.assertEqual(activated.status_code, 200, activated.text)
                app.state.models = ModelSettings(root / "settings.sqlite3")
                self.assertEqual(app.state.models.active().id, pid)
                listing = (await client.get("/api/model-settings")).json()
                self.assertTrue(next(item for item in listing["profiles"] if item["id"] == pid)["tested_at"])

                with patch("backend.api.reading.get_book", return_value=book), patch("backend.api.reading.discuss", discuss):
                    answer = await client.post("/api/books/carnegie/ask", json={"question": "如何实践书中的知识？"})
                    self.assertIn('event: answer', answer.text, answer.text)
                    roundtable = await client.post("/api/roundtable", json={
                        "question": "怎样学以致用？", "book_ids": ["carnegie", *(digit * 64 for digit in "abcdef")]})
                    self.assertIn("event: summary", roundtable.text, roundtable.text)
                    self.assertIn('"perspectives": 7', roundtable.text)
                self.assertEqual(len(calls), 5)
                test_calls = (await client.get("/api/model-observation", params={
                    "business": "model_test", "model": "team/model:example"})).json()
                self.assertEqual(test_calls["summary"]["requests"], 1)
                self.assertEqual(test_calls["pagination"], {"page": 1, "page_size": 10, "total": 1, "total_pages": 1})
                invalid_size = await client.get("/api/model-observation", params={"page_size": 15})
                self.assertEqual(invalid_size.status_code, 422)
                updated = await client.put(url, json={**profile, "api_key": None,
                                                      "base_url": "https://other.example.test/v1"}, headers=WRITE)
                self.assertEqual(updated.status_code, 200, updated.text)
                self.assertFalse(updated.json()["has_key"])
                self.assertIsNone(updated.json()["tested_at"])
