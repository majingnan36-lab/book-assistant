import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend.app import app
from backend.reading.library import Passage, chapter_overview
from backend.reading.model_settings import ModelProfile, PRESETS


class ModelExchangeTest(unittest.IsolatedAsyncioTestCase):
    def test_chapter_scope_and_section_coverage(self):
        def row(index, path, text):
            return Passage(str(index), path, path.split(" > ")[-1], "正文", (index, index), text)
        items = [row(1, "目录 > 第一章", "第一章 示例"), row(2, "第一章", "第一章"),
                 row(3, "版权页 > 第一章", "第一章 示例"), row(4, "第十一章", "其他章节")]
        items.extend(row(i, "第一章 > 开篇", "第一段说明") for i in range(5, 25))
        items.append(row(25, "第一章 > 结尾", "结尾正文"))
        selected = chapter_overview("书里「第一章」讲了什么？", items)
        self.assertTrue(all(int(p.id) >= 5 for p in selected))
        self.assertIn(items[-1], selected)
        self.assertIn(items[-2], selected)
        self.assertFalse(chapter_overview("第一章介绍的投资方法有哪些？", items))
        self.assertFalse(chapter_overview("比较第一章和第十一章的主要内容", items))
        self.assertFalse(chapter_overview("第一章中的例子有哪些？", items))

    async def test_observed_payload_matches_wire_and_audit_is_per_attempt(self):
        key = 'secret-"fixture-key'
        profile = ModelProfile(id="fixture", provider="default_chat", api_key=key, **PRESETS["default_chat"])
        quote = "这是可以逐字核对的原文内容。"
        passage = Passage("C00001", "第一章", "第一节", "正文", (12, 13), quote + key)
        shelf = SimpleNamespace(library=lambda _: SimpleNamespace(search=lambda *a, **kw: [passage]))
        posted = []

        def upstream(request):
            posted.append(json.loads(request.content))
            source = {"id": passage.id, "quote": "这条引文并不在书里。"}
            sources = [source] if len(posted) == 1 else [
                {"id": passage.id, "quote": quote}, source, {"id": "C99999", "quote": quote}]
            reply = json.dumps(dict(status="answered", principle="概括", advice="阅读", sources=sources), ensure_ascii=False)
            packet = {"choices": [{"delta": {"content": reply}, "finish_reason": "stop"}],
                      "usage": {"prompt_tokens": 310, "completion_tokens": 70}}
            return httpx.Response(200, text=f"data: {json.dumps(packet)}\n\ndata: [DONE]\n\n")

        async with (httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider,
                    httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client):
            state = SimpleNamespace(client=provider, shelf=shelf, model_stats=None,
                                    models=SimpleNamespace(candidates=lambda: [profile]))
            with patch.object(app, "state", state), patch("backend.api.reading.get_book", return_value={"title": "测试书"}):
                answer = await client.post("/api/ask", json={"question": "第一章讲了什么？"})
                trace = await client.get("/api/observations/" + answer.headers["x-request-id"])
        self.assertNotIn("fixture-key", trace.text)
        spans = trace.json()["spans"]
        models = [s for s in spans if s["name"] == "model.chat"]
        checks = [s for s in spans if s["name"] == "qa.validate_reply"]
        self.assertEqual(len(models), 2)
        self.assertEqual(len(checks), 2)
        for index, model in enumerate(models):
            data = model["input"]
            expected = posted[index]
            message = expected["messages"][1]
            message["content"] = message["content"].replace(json.dumps(key)[1:-1], "[已隐藏]")
            self.assertEqual(data["payload"], expected)
            self.assertEqual(data["pdf_pages"][passage.id], [12, 13])
            self.assertEqual(data["evidence_chars"], len(passage.text))
            self.assertEqual(model["attributes"]["prompt_tokens"], 310)
            self.assertEqual(model["attributes"]["attempt"], checks[index]["attributes"]["attempt"])
            self.assertEqual(json.loads(model["output"]["reply"])["principle"], "概括")
        self.assertEqual(checks[0]["citation_checks"][0]["status"], "mismatch")
        self.assertEqual([item["status"] for item in checks[1]["citation_checks"]], ["verified", "duplicate", "unknown"])

