import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from backend.app import app
from backend.books.shelf import Shelf


class ShelfPublicationTest(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_book_can_be_unlisted_and_restored(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            pdf = root / "book.pdf"
            chunks = root / "missing.jsonl"
            pdf.write_bytes(b"%PDF-1.7\n")
            shelf = Shelf(root, pdf, chunks)
            shelf.close()
            with closing(sqlite3.connect(root / "shelf.sqlite3")) as db, db:
                db.execute("ALTER TABLE books DROP COLUMN published")
                db.execute("""INSERT INTO books (id, sha, title, filename, status, passages)
                            VALUES ('carnegie', 'fingerprint', 'Old book', 'book.pdf', 'ready', 12)""")

            shelf = Shelf(root, pdf, chunks)
            self.addCleanup(shelf.close)
            app.state.shelf = shelf
            publication = "/api/books/carnegie/publication"
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                self.assertIs((await client.get("/api/books")).json()[0]["published"], True)
                self.assertEqual((await client.get("/books/carnegie")).status_code, 200)
                updated = await client.put(publication, json={"published": False})
                self.assertEqual(updated.status_code, 200)
                self.assertIs(updated.json()["published"], False)
                self.assertEqual((await client.get("/api/books")).json(), [])
                archived = (await client.get("/api/books?include_unlisted=true")).json()[0]
                self.assertEqual(archived["shelf_state"], "unlisted")
                self.assertEqual(archived["passages"], 12)
                self.assertTrue(archived["can_read"])
                reader = await client.get("/books/carnegie")
                self.assertEqual(reader.headers["location"], "/?shelf=unlisted")
                self.assertEqual((await client.get("/api/books/carnegie/guide")).status_code, 409)
                self.assertEqual((await client.get("/api/book/pdf")).content, pdf.read_bytes())
                question = {"question": "Question about the book"}
                self.assertEqual((await client.post("/api/ask", json=question)).status_code, 409)
                self.assertEqual((await client.post("/api/roundtable", json={
                    **question, "book_ids": ["carnegie", "a" * 64]})).status_code, 409)
                reopened = Shelf(root, pdf, chunks)
                try:
                    self.assertIs(reopened.get("carnegie")["published"], False)
                finally:
                    reopened.close()
                restored = await client.put(publication, json={"published": True})
                self.assertIs(restored.json()["published"], True)
                self.assertEqual((await client.get("/books/carnegie")).status_code, 200)
