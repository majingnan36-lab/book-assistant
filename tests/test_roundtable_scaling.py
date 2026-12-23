import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from backend.reading.roundtable import Discussion, discuss


class RoundtableScalingTest(unittest.IsolatedAsyncioTestCase):
    async def test_moderator_summarizes_every_finished_turn_without_item_caps(self):
        books = [{"id": f"{index:064x}", "title": f"Book {index}"} for index in range(6)]
        question = Discussion(question="How do we start?", book_ids=[book["id"] for book in books])
        delivered = []
        summary_attempts = []
        expected = [(book["id"], stage) for book in books for stage in ("opening", "reply")]
        report = {
            "overview": "A synthesis of all twelve turns.",
            "agreements": [f"Agreement {index}" for index in range(6)],
            "differences": [f"Difference {index}" for index in range(5)],
            "next_steps": [f"Step {index}" for index in range(6)],
        }

        async def complete(prompt, context, passages, tokens, *, repair=False):
            if context["stage"] == "summary":
                summary_attempts.append(repair)
                self.assertCountEqual(delivered, expected)
                self.assertCountEqual([(turn["book_id"], turn["stage"]) for turn in context["turns"]], expected)
                return json.dumps(report if repair else {"overview": None})
            peers = context["peer_statements"]
            return json.dumps({"status": "grounded", "argument": "Statement",
                               "peer_id": peers[0]["book_id"] if peers else ""})

        passages = [SimpleNamespace(id="source", title="Section", text="Text", pages=[1, 1])]
        with (patch("backend.reading.roundtable.retrieve", return_value=passages),
              patch("backend.reading.roundtable.check_agent_reply", return_value=([{"id": "source"}], None))):
            events = []
            async for name, content in discuss(None, books, question, complete):
                events.append((name, content))
                if name == "statement":
                    delivered.append((content["book_id"], content["stage"]))

        self.assertEqual(summary_attempts, [False, True])
        name, summary = events[-1]
        self.assertEqual(name, "summary")
        self.assertFalse(summary.get("partial", False))
        for key, value in report.items():
            self.assertEqual(summary[key], value)

    async def test_large_discussion_includes_every_book_in_each_phase(self):
        books = [{"id": f"{index:064x}", "title": f"Book {index}"} for index in range(15)]
        ids = {book["id"] for book in books}
        question = Discussion(question="How do we start?", book_ids=sorted(ids))
        summary_turns = []
        peer_sets = {}
        final_batch_count = 0

        async def complete(prompt, context, passages, tokens, **kwargs):
            nonlocal final_batch_count
            if context["stage"] == "summary":
                if "turns" in context:
                    summary_turns.extend((turn["book_id"], turn["stage"]) for turn in context["turns"])
                else:
                    final_batch_count = len(context["section_summaries"])
                return json.dumps({"overview": "Summary"})
            peers = [item["book_id"] for item in context["peer_statements"]]
            if context["stage"] == "reply":
                peer_sets[context["book_id"]] = peers
            return json.dumps({"status": "grounded", "argument": "Statement", "peer_id": next(iter(peers), "")})

        passages = [SimpleNamespace(id="source", title="Section", text="Text", pages=[1, 1])]
        with (patch("backend.reading.roundtable.retrieve", return_value=passages),
              patch("backend.reading.roundtable.check_agent_reply", return_value=([{"id": "source"}], None))):
            events = [item async for item in discuss(None, books, question, complete)]
        self.assertEqual(set(peer_sets), ids)
        self.assertEqual(set(peer for peers in peer_sets.values() for peer in peers), ids)
        self.assertTrue(all(peers and key not in peers and len(peers) <= 5 for key, peers in peer_sets.items()))
        self.assertCountEqual(summary_turns, [(book_id, stage) for book_id in ids for stage in ("opening", "reply")])
        self.assertEqual(final_batch_count, 3)
        self.assertEqual(events[-1][1]["perspectives"], 15)
        self.assertEqual(events[-1][1]["exchanges"], 15)
