import asyncio
import hashlib
import json
import os
import threading
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
import pymupdf
from openpyxl import load_workbook

from backend.app import app
from backend.books.ingest import ImportProblem
from backend.books.pipeline import ProcessingOptions, build_slices, compact
from backend.books.shelf import Shelf
from backend.observability.store import ModelStats
from backend.reading.model_settings import ModelSettings


def sample_pdf():
    with pymupdf.open() as document:
        for title in ("Chapter One", "Chapter Two"):
            page = document.new_page()
            page.insert_text((72, 70), title)
            for index in range(3):
                page.insert_text((72, 120 + index * 36), f"Paragraph {index} describes how to read the original evidence.")
        return document.tobytes()


class BookProcessingTest(unittest.IsolatedAsyncioTestCase):
    def test_semantic_slicing_preserves_paragraphs_and_chapter_boundaries(self):
        paragraphs = [
            {"section": ("Chapter One",), "page": 1, "printed": "i", "text": "甲" * 70, "heading": False},
            {"section": ("Chapter One",), "page": 2, "printed": "ii", "text": "乙" * 70, "heading": False},
            {"section": ("Chapter One",), "page": 2, "printed": "ii", "text": "例如" + "丙" * 180, "heading": False},
            {"section": ("Chapter Two",), "page": 3, "printed": "iii", "text": "丁" * 50, "heading": True},
        ]
        chunks = build_slices(paragraphs, ProcessingOptions(min_chars=80, max_chars=160), lambda *_: None)
        self.assertEqual([item["pdf_page_span"] for item in chunks], [[1, 2], [2, 2], [3, 3]])
        self.assertEqual(chunks[0]["printed_page_span"], ["i", "ii"])
        self.assertEqual(chunks[1]["type"], "案例")
        self.assertEqual(chunks[1]["text"], paragraphs[2]["text"])
        self.assertEqual(compact("".join(row["text"] for row in chunks)), "".join(row["text"] for row in paragraphs))

    async def test_upload_waits_for_processing_and_rebuild_preserves_previous_results(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = sample_pdf()
            book_id = hashlib.sha256(pdf).hexdigest()
            base = f"/api/books/{book_id}"
            shelf = Shelf(root, root / "classic.pdf", root / "classic.jsonl")
            app.state.shelf = shelf
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                async def book_when(predicate):
                    for _ in range(150):
                        book = shelf.get(book_id)
                        if book and predicate(book):
                            return book
                        await asyncio.sleep(0.02)
                    self.fail(f"加工状态未更新: {shelf.get(book_id)}")

                try:
                    added = await client.post("/api/books", params={"filename": "fixture.pdf"}, content=pdf,
                                              headers={"Content-Type": "application/pdf"})
                    self.assertEqual(added.status_code, 202, added.text)
                    self.assertEqual(added.json()["book"]["status"], "uploaded")
                    self.assertEqual(added.json()["book"]["shelf_state"], "pending")
                    self.assertFalse(added.json()["book"]["can_publish"])
                    publication = f"{base}/publication"
                    self.assertEqual((await client.put(publication, json={"published": True})).status_code, 409)
                    self.assertEqual((await client.get("/api/books")).json(), [])
                    self.assertEqual((await client.get("/api/books?include_unlisted=true")).json()[0]["id"], book_id)
                    page = await client.get(f"/books/{book_id}/processing")
                    self.assertEqual(page.status_code, 200)
                    self.assertIn('data-page="book-processing"', page.text)
                    self.assertEqual((await client.get(f"{base}/pdf")).content, pdf)
                    self.assertEqual((await client.get(f"{base}/guide")).status_code, 409)
                    self.assertFalse((root / book_id / "page-cache-v1").exists())
                    shelf.close()
                    shelf = Shelf(root, root / "classic.pdf", root / "classic.jsonl")
                    app.state.shelf = shelf
                    self.assertEqual(shelf.get(book_id)["status"], "uploaded")

                    bad = await client.post(f"{base}/processing", json={"min_chars": 500, "max_chars": 160})
                    self.assertEqual(bad.status_code, 422)
                    self.assertEqual(shelf.get(book_id)["status"], "uploaded")
                    first = await client.post(f"{base}/processing", json={"strategy": "paragraph"})
                    self.assertEqual(first.status_code, 202)
                    ready = await book_when(lambda book: book["stage"] == "ready")
                    self.assertTrue(ready["can_publish"])
                    self.assertFalse(ready["published"])
                    self.assertEqual((await client.get(f"/books/{book_id}")).headers["location"], "/?shelf=pending")
                    self.assertEqual((await client.get("/api/books")).json(), [])
                    self.assertEqual((await client.get(f"{base}/guide")).status_code, 409)
                    question = {"question": "What does Chapter One explain?"}
                    self.assertEqual((await client.post(f"{base}/ask", json=question)).status_code, 409)
                    self.assertEqual((await client.post("/api/roundtable", json={
                        **question, "book_ids": [book_id, "carnegie"]})).status_code, 409)
                    self.assertEqual(ready["processing_options"]["strategy"], "paragraph")
                    self.assertEqual(set(ready["artifacts"]), {"text", "chunks", "chunk_excel", "cards", "card_excel", "report"})
                    saved = (await client.get(ready["artifacts"]["chunks"])).content
                    slices = [json.loads(line) for line in saved.splitlines()]
                    self.assertEqual(len(slices), 8)
                    self.assertEqual(set(chunk["chap_path"] for chunk in slices), {"Chapter One", "Chapter Two"})
                    card_excel = await client.get(ready["artifacts"]["card_excel"])
                    with BytesIO(card_excel.content) as data:
                        workbook = load_workbook(data, read_only=True)
                        try:
                            self.assertEqual(workbook.sheetnames, ["知识卡片"])
                            self.assertGreater(len(list(workbook.active.values)), 1)
                        finally:
                            workbook.close()

                    placed = await client.put(publication, json={"published": True})
                    self.assertEqual(placed.status_code, 200)
                    self.assertEqual(placed.json()["shelf_state"], "published")
                    self.assertEqual((await client.put(publication, json={"published": True})).status_code, 200)
                    self.assertEqual((await client.get("/api/books")).json()[0]["id"], book_id)
                    self.assertEqual((await client.get(f"/books/{book_id}")).status_code, 200)
                    guide = await client.get(f"{base}/guide")
                    self.assertEqual(guide.status_code, 200)
                    self.assertTrue(guide.json()["topics"][0]["sources"])
                    self.assertEqual((await client.get(f"{base}/artifacts/chunks")).content, saved)

                    def answer_from_index(request):
                        payload = json.loads(request.content)
                        context = json.loads(payload["messages"][-1]["content"])
                        passage = next(item for item in context["passages"] if "original evidence" in item["text"])
                        reply = {"status": "answered", "principle": "Read the original evidence.",
                                 "advice": "Check the cited page.",
                                 "sources": [{"id": passage["id"], "quote": passage["text"]}]}
                        packet = {"choices": [{"delta": {"content": json.dumps(reply)}, "finish_reason": "stop"}]}
                        return httpx.Response(200, text=f"data: {json.dumps(packet)}\n\ndata: [DONE]\n\n")

                    with patch.dict(os.environ, {"READER_API_KEY": "test-only-key"}):
                        app.state.models = ModelSettings(root / "models.sqlite3")
                        app.state.model_stats = ModelStats(root / "stats.sqlite3")
                        async with httpx.AsyncClient(transport=httpx.MockTransport(answer_from_index)) as provider:
                            app.state.client = provider
                            answer = await client.post(f"{base}/ask", json={"question": "请介绍 PDF 第 1 页的原文。"})
                            self.assertIn("event: answer", answer.text)
                            self.assertIn(f"{base}/pdf#page=", answer.text)

                    hit = threading.Event()
                    release = threading.Event()

                    def fail(*args, ocr_settings):
                        progress = args[4]
                        progress("ocr", 1, 2)
                        hit.set()
                        release.wait(3)
                        raise ImportProblem("测试中的识别失败")

                    with patch("backend.books.shelf.extract_book", side_effect=fail):
                        try:
                            second = await client.post(f"{base}/processing", json={"strategy": "page", "cards": False})
                            self.assertEqual(second.status_code, 202)
                            self.assertTrue(await asyncio.to_thread(hit.wait, 3))
                            running = shelf.get(book_id)
                            self.assertEqual((running["stage"], running["pages_done"], running["pages_total"]), ("ocr", 1, 2))
                            self.assertTrue(running["can_read"])
                            duplicate = await client.post(f"{base}/processing", json={})
                            self.assertEqual(duplicate.status_code, 409)
                            self.assertEqual((await client.get(f"{base}/artifacts/chunks")).content, saved)
                        finally:
                            release.set()
                        failed = await book_when(lambda book: book["error"])
                        self.assertTrue(failed["can_read"])
                        self.assertEqual((await client.get(f"{base}/artifacts/chunks")).content, saved)

                    third = await client.post(f"{base}/processing", json={"strategy": "page", "cards": False})
                    self.assertEqual(third.status_code, 202)
                    updated = await book_when(lambda book: book["stage"] == "ready")
                    self.assertEqual(updated["passages"], 2)
                    self.assertEqual(updated["shelf_state"], "published")
                    self.assertNotIn("cards", updated["artifacts"])
                    self.assertEqual(len(shelf.library(book_id).passages), 2)
                finally:
                    shelf.close()
