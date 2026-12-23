import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend.app import app
from backend.observability.observations import OBSERVATIONS
from backend.observability.sessions import SessionArchive
from backend.observability.store import ModelStats
from backend.reading.library import Passage
from backend.reading.model_settings import ModelProfile, PRESETS


class SessionOverviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_sessions_live_archive_and_parallel_roundtable(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(OBSERVATIONS, "requests", {}):
            path = Path(folder) / "sessions.sqlite3"
            stats = ModelStats(Path(folder) / "stats.sqlite3")
            model = ModelProfile(id="test", provider="default_chat", api_key="fixture-secret", **PRESETS["default_chat"])
            gate, started = asyncio.Event(), asyncio.Event()
            quote = "一段可逐字核对的测试原文。"
            passage = Passage("C1", "第一章", "正文", "正文", (2, 3), quote)
            books = ["carnegie", "a" * 64]

            async def upstream(request):
                content = json.loads(request.content)["messages"][1]["content"]
                if content == "连通性":
                    reply = "正常"
                else:
                    data = json.loads(content)
                    stage = data.get("stage")
                    if data["question"] == "第一次提问":
                        started.set()
                        await gate.wait()
                    if stage == "summary":
                        answer = {"overview": "两本书的共识"}
                    elif stage:
                        peers = data["peer_statements"]
                        answer = {"status": "grounded", "argument": "观点",
                                  "peer_id": peers[0]["book_id"] if peers else "",
                                  "sources": [{"id": "C1", "quote": quote}]}
                    else:
                        answer = {"status": "general", "principle": "参考回答"}
                    reply = json.dumps(answer, ensure_ascii=False)
                packet = {"choices": [{"delta": {"content": reply}, "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
                return httpx.Response(200, text=f"data: {json.dumps(packet)}\n\ndata: [DONE]\n\n")

            def book(shelf, book_id, **kwargs):
                return {"id": book_id, "title": "书甲" if book_id == books[0] else "书乙",
                        "pdf_url": f"/api/books/{book_id}/pdf"}

            async with (httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider,
                        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client):
                state = SimpleNamespace(sessions=SessionArchive(path), client=provider, model_stats=stats,
                                        models=SimpleNamespace(candidates=lambda: [model], get=lambda _: model,
                                                               mark_tested=lambda _: 1), roundtable_slots=asyncio.Semaphore(4),
                                        shelf=SimpleNamespace(library=lambda _: SimpleNamespace(search=lambda *a, **kw: [passage])))
                headers = {"X-Book-Session": "b" * 32}
                with patch.object(app, "state", state), patch("backend.api.reading.get_book", book):
                    task = asyncio.create_task(client.post("/api/ask", headers=headers, json={"question": "第一次提问"}))
                    try:
                        await asyncio.wait_for(started.wait(), 3)
                        live = (await client.get("/api/observations?status=running")).json()
                        self.assertEqual((live["total"], live["calls"]), (1, 1))
                    finally:
                        gate.set()
                        await task
                    await client.post("/api/ask", headers=headers, json={"question": "追问"})
                    result = await client.post("/api/roundtable", headers=headers,
                                               json={"question": "两书有哪些共识？", "book_ids": books})
                    self.assertIn("event: summary", result.text)
                    probe = await client.post("/api/model-settings/test/test", json={"question": "连通性"},
                                              headers={"X-Book-Settings": "model"})
                    self.assertEqual(probe.status_code, 200)
                    state.sessions = SessionArchive(path)
                    self.assertEqual(OBSERVATIONS.recent(), [])
                    data = (await client.get("/api/observations")).json()
                    self.assertEqual((data["total"], data["sessions"], data["calls"], data["tokens"]), (4, 3, 8, 120))
                    self.assertNotIn("fixture-secret", json.dumps(data))
                    selected = (await client.get("/api/observations", params={"q": "书乙"})).json()
                    self.assertEqual(selected["total"], 1)
                    record = (await client.get("/api/observations/" + selected["items"][0]["id"])).json()
                    self.assertEqual(len(record["spans"][0]["output"]["statements"]), 4)
                    self.assertEqual(record["spans"][0]["output"]["summary"]["overview"], "两本书的共识")
                    checks = [s for s in record["spans"] if s["name"] == "roundtable.check"]
                    self.assertEqual(len(checks), 4)
                    self.assertTrue(all(s["citation_checks"][0]["status"] == "verified" for s in checks))
                    group = live["items"][0]["session"]
                    turns = (await client.get("/api/observations", params={"session": group})).json()["turns"]
                    self.assertEqual([t["question"] for t in turns], ["第一次提问", "追问"])
                    backup = SessionArchive(Path(folder) / "legacy.sqlite3")
                    backup.import_metrics(stats)
                    backup.import_metrics(stats)
                    self.assertEqual(backup.browse([])["calls"], 8)

