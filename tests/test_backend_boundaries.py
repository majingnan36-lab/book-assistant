import asyncio
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.api.reading import event_response
from backend.books.artifacts import verify_chunks
from backend.books.errors import ImportProblem
from backend.books.pipeline import ProcessingOptions, build_slices
from backend.books.shelf import Shelf
from backend.reading.answers import Question
from backend.reading.library import Passage
from backend.reading.qa import AnswerSession
from backend.reading.roundtable import RoundtableUnavailable
from backend.reading.roundtable_model import RoundtableModel


class ProcessingContracts(unittest.TestCase):
    def test_strategy_boundaries_and_context(self):
        rows = [dict(section=("正文",), page=page, printed=None, text=text, heading=False)
                for page, text in [(1, "甲"), (1, "乙"), (2, "丙")]]
        for strategy, spans in (("page", [[1, 1], [2, 2]]), ("paragraph", [[1, 1], [1, 1], [2, 2]]),
                                ("semantic", [[1, 2]])):
            with self.subTest(strategy=strategy):
                updates = []
                chunks = build_slices(rows, ProcessingOptions(strategy=strategy), lambda *args: updates.append(args))
                self.assertEqual(updates, [(0, 3), (3, 3)])
                self.assertEqual([c["pdf_page_span"] for c in chunks], spans)
                self.assertEqual(verify_chunks(rows, chunks, 2, Mock()), 3)
                if strategy == "page":
                    self.assertEqual([c["section_context"] for c in chunks], ["正文", "正文"])
                if strategy == "paragraph":
                    self.assertEqual(chunks[1]["section_context"], "正文\n上文 甲\n下文 丙")

    def test_quality_rejects_lost_text_and_out_of_range_pages(self):
        for text, span in [("甲", [1, 1]), ("甲乙", [1, 3])]:
            with self.subTest(text=text, span=span), self.assertRaises(ImportProblem):
                verify_chunks([{"text": "甲乙"}], [{"text": text, "pdf_page_span": span}], 2, Mock())

    def test_failed_write_rolls_back_and_closes_connection(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            shelf = Shelf(root, root / "classic.pdf", root / "classic.jsonl")
            try:
                with shelf.transaction() as db:
                    db.execute("CREATE TABLE probe (id INTEGER)")
                with self.assertRaises(RuntimeError), shelf.transaction() as db:
                    db.execute("INSERT INTO probe VALUES (1)")
                    raise RuntimeError("abort")
                with self.assertRaises(sqlite3.ProgrammingError):
                    db.execute("SELECT 1")
                with shelf.transaction() as check:
                    self.assertEqual(check.execute("SELECT COUNT(*) FROM probe").fetchone()[0], 0)
            finally:
                shelf.close()


class StreamingContracts(unittest.IsolatedAsyncioTestCase):
    async def test_repair_then_context_answer_clears_book_evidence(self):
        shelf = Mock()
        passage = Passage("C1", "章节", "标题", "论述", (1, 1), "书中证据")
        shelf.library.return_value.search.return_value = [passage]
        calls = []
        replies = iter(['invalid', '{"status":"insufficient"}',
                        '{"status":"general","principle":"仅依据当前对话回答。"}'])

        async def stream(client, profile, request, evidence, title, hints, **kwargs):
            calls.append((kwargs["repair"], evidence))
            yield "complete", next(replies)

        session = AnswerSession(shelf=shelf, client=None, stats=None, profiles=[SimpleNamespace(local_qwen3=False)])
        with patch("backend.reading.qa.stream_model", stream):
            events = session.events(Question(question="如何理解？"), "sample", {"title": "测试"}, "/pdf")
            updates = [item async for item in events]
        self.assertEqual(calls, [(False, [passage]), (True, [passage]), (True, [])])
        self.assertEqual([name for name, _ in updates], ["phase", "phase", "answer_repair", "context_answer", "answer"])
        self.assertEqual(updates[-1][1]["status"], "general")
        self.assertNotIn("sources", updates[-1][1])

    async def test_sse_consumer_close_releases_producer(self):
        closed = asyncio.Event()

        async def events():
            try:
                yield "phase", {"phase": "search"}
            finally:
                closed.set()

        response = event_response(events())
        self.assertEqual(await anext(response.body_iterator), 'event: phase\ndata: {"phase": "search"}\n\n')
        await response.body_iterator.aclose()
        self.assertTrue(closed.is_set())

    async def test_search_failure_is_reported_without_http_context(self):
        shelf = Mock()
        shelf.library.side_effect = OSError("private path")
        session = AnswerSession(shelf=shelf, client=None, stats=None, profiles=[])
        stream = session.events(Question(question="如何理解？"), "sample", {"title": "测试"}, "/pdf")
        updates = [item async for item in stream]
        self.assertEqual(session.stage, "search")
        self.assertEqual(updates[-1][0], "failure")
        self.assertEqual(updates[-1][1]["code"], "library_read_error")
        self.assertNotIn("private path", str(updates))

    async def test_incomplete_roundtable_stream_releases_slot(self):
        async def incomplete(*args, **kwargs):
            yield "writing", {}

        slots = asyncio.Semaphore(1)
        model = RoundtableModel([SimpleNamespace(local=False)], None, None, slots)
        with patch("backend.reading.roundtable_model.stream_completion", incomplete):
            with self.assertRaises(RoundtableUnavailable):
                await model("prompt", {"stage": "summary"}, [], 1024)
        self.assertFalse(slots.locked())

    async def test_retry_attempts_are_scoped_to_stage_and_book(self):
        async def stream(*args, **kwargs):
            yield "complete", str(kwargs["attempt"])

        model = RoundtableModel([SimpleNamespace(local=False)], None, None, asyncio.Semaphore(1))
        with patch("backend.reading.roundtable_model.stream_completion", stream):
            for stage, book, expected in [("speak", "a", "1"), ("speak", "a", "2"),
                                          ("speak", "b", "1"), ("respond", "a", "1")]:
                result = await model("prompt", {"stage": stage, "book_id": book}, [], 1024)
                self.assertEqual(result, expected)

