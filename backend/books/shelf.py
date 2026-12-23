import hashlib
import json
import logging
import sqlite3
import threading
from collections import OrderedDict
from concurrent.futures import CancelledError, ThreadPoolExecutor
from contextlib import closing, contextmanager
from contextvars import copy_context
from pathlib import Path
from time import monotonic
from uuid import uuid4

from backend.observability.diagnostics import book_ref, elapsed_ms, exception_location, import_job, trace_span
from backend.books.errors import ImportProblem
from backend.books.ingest import extract_book
from backend.books.pipeline import ARTIFACTS, ProcessingOptions
from backend.reading.library import Library


DEFAULT_ID = "carnegie"
DEFAULT_TITLE = "人性的弱点"
DEFAULT_QUESTIONS = [
    "我在会上当众反驳了同事，后来发现是我看错了数据。明天该怎么开口？",
    "同事做得不够好，我怎么指出问题又让他愿意听？",
    "书里为什么说你不可能在争辩中获胜？",
]
LOG = logging.getLogger("book_assistant.shelf")


class PublicationProblem(ValueError):
    pass


class Shelf:
    def __init__(self, folder: Path, classic_pdf: Path, classic_chunks: Path, *, ocr_settings=None):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.db = self.folder / "shelf.sqlite3"
        self.classic_pdf = classic_pdf
        self.classic_chunks = classic_chunks
        self.ocr_settings = ocr_settings
        self.cache = OrderedDict()
        self.lock = threading.Lock()
        self.stopping = threading.Event()

        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS books (
                id TEXT PRIMARY KEY, sha TEXT NOT NULL UNIQUE, title TEXT NOT NULL, author TEXT NOT NULL DEFAULT '',
                filename TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', stage TEXT NOT NULL DEFAULT 'queued',
                pages_done INTEGER NOT NULL DEFAULT 0, pages_total INTEGER NOT NULL DEFAULT 0,
                passages INTEGER NOT NULL DEFAULT 0, ocr_pages INTEGER NOT NULL DEFAULT 0,
                review_pages TEXT NOT NULL DEFAULT '[]', questions TEXT NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT '',
                metadata_ready INTEGER NOT NULL DEFAULT 0, title_locked INTEGER NOT NULL DEFAULT 0,
                author_locked INTEGER NOT NULL DEFAULT 0, published INTEGER NOT NULL DEFAULT 1 CHECK (published IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            )""")
            self.migrate_schema(db)
            if classic_pdf.is_file() and classic_chunks.is_file():
                if not db.execute("SELECT 1 FROM books WHERE id = ?", (DEFAULT_ID,)).fetchone():
                    library = Library(classic_chunks, use_book_topics=True, card_file=self.folder / DEFAULT_ID / "card-index.json")
                    self.cache_index(DEFAULT_ID, library)
                    with classic_pdf.open("rb") as stream:
                        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
                    pages = max(p.pages[1] for p in library.passages)
                    db.execute("""INSERT OR IGNORE INTO books
                        (id, sha, title, author, filename, status, stage, passages, pages_done, pages_total, questions,
                         metadata_ready, title_locked, author_locked)
                        VALUES (?, ?, ?, ?, ?, 'ready', 'ready', ?, ?, ?, ?, 1, 1, 1)""",
                        (DEFAULT_ID, fingerprint, DEFAULT_TITLE, "戴尔·卡耐基", classic_pdf.name,
                         len(library.passages), pages, pages, json.dumps(DEFAULT_QUESTIONS, ensure_ascii=False)))
            recovered = db.execute("UPDATE books SET status = 'queued', stage = 'queued', pages_done = 0 WHERE status = 'processing'").rowcount
            pending = db.execute("SELECT id FROM books WHERE status = 'queued' ORDER BY rowid").fetchall()
            total = db.execute("SELECT COUNT(*) FROM books").fetchone()[0]

        # PyMuPDF jobs run sequentially; SQLite uses independent connections for progress and reads.
        self.workers = ThreadPoolExecutor(max_workers=1, thread_name_prefix="book-import")
        LOG.info("shelf.open books=%s queued=%s recovered=%s", total, len(pending), recovered)
        for row in pending:
            self.enqueue(row["id"])

    @staticmethod
    def migrate_schema(db):
        columns = {row["name"] for row in db.execute("PRAGMA table_info(books)")}
        if "metadata_ready" not in columns:
            db.execute("ALTER TABLE books ADD COLUMN metadata_ready INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE books SET metadata_ready = 1 WHERE status IN ('ready', 'failed')")
        if "title_locked" not in columns:
            db.execute("ALTER TABLE books ADD COLUMN title_locked INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE books SET title_locked = 1")
        if "author_locked" not in columns:
            db.execute("ALTER TABLE books ADD COLUMN author_locked INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE books SET author_locked = 1 WHERE author <> ''")
        if "published" not in columns:
            db.execute("ALTER TABLE books ADD COLUMN published INTEGER NOT NULL DEFAULT 1 CHECK (published IN (0, 1))")
        if "ever_published" not in columns:
            db.execute("ALTER TABLE books ADD COLUMN ever_published INTEGER NOT NULL DEFAULT 1 CHECK (ever_published IN (0, 1))")
            db.execute("""UPDATE books SET published = 0, ever_published = 0
                WHERE published = 1 AND passages = 0 AND status IN ('uploaded', 'queued', 'processing', 'failed')""")
        for column, declaration in (
            ("processing_options", "TEXT NOT NULL DEFAULT '{}'"),
            ("generation", "TEXT NOT NULL DEFAULT ''"),
            ("step_done", "INTEGER NOT NULL DEFAULT 0"),
            ("step_total", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in columns:
                db.execute(f"ALTER TABLE books ADD COLUMN {column} {declaration}")

    def connect(self):
        db = sqlite3.connect(self.db, timeout=8)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def transaction(self):
        """Commit or roll back before closing the SQLite connection."""
        with closing(self.connect()) as db, db:
            yield db

    def pdf(self, book_id):
        return self.classic_pdf if book_id == DEFAULT_ID else self.folder / book_id / "book.pdf"

    def slices(self, book_id):
        return self.classic_chunks if book_id == DEFAULT_ID else self.folder / book_id / "chunks.jsonl"

    def cover(self, book_id):
        return self.folder / book_id / "cover.png"

    def artifact(self, book_id, name):
        with closing(self.connect()) as db:
            row = db.execute("SELECT generation FROM books WHERE id = ?", (book_id,)).fetchone()
        if row and row["generation"]:
            return self.folder / book_id / row["generation"] / ARTIFACTS[name][0]
        return None

    def serialize(self, row):
        result = dict(row)
        result.pop("sha")
        result.pop("title_locked")
        result.pop("author_locked")
        generation = result.pop("generation")
        result["processing_options"] = ProcessingOptions.model_validate_json(row["processing_options"]).model_dump()
        result["metadata_ready"] = bool(row["metadata_ready"])
        result["published"] = bool(row["published"])
        ever_published = result.pop("ever_published")
        result["shelf_state"] = "published" if row["published"] else "unlisted" if ever_published else "pending"
        result["can_read"] = row["status"] == "ready" or row["passages"] > 0
        result["can_publish"] = not row["published"] and row["passages"] > 0
        result["questions"] = json.loads(row["questions"])
        result["review_pages"] = json.loads(row["review_pages"])
        book_id = row["id"]
        result["reader_url"] = f"/books/{book_id}"
        result["pdf_url"] = f"/api/books/{book_id}/pdf"
        result["cover_url"] = f"/api/books/{book_id}/cover" if self.cover(book_id).is_file() else None
        result["artifacts"] = {
            name: f"/api/books/{book_id}/artifacts/{name}"
            for name, (filename, _, _) in ARTIFACTS.items()
            if generation and (self.folder / book_id / generation / filename).is_file()
        }
        return result

    def all(self, include_unlisted=False):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT * FROM books WHERE published = 1 OR ? ORDER BY rowid DESC",
                              (include_unlisted,)).fetchall()
        return [self.serialize(row) for row in rows]

    def get(self, book_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        return self.serialize(row) if row else None

    def register(self, upload: Path, digest: str, title: str, author: str, filename: str, title_override: bool):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM books WHERE sha = ?", (digest,)).fetchone()
            if existing:
                return self.serialize(existing), True
            folder = self.folder / digest
            folder.mkdir(exist_ok=True)
            upload.replace(self.pdf(digest))
            db.execute("""INSERT INTO books (id, sha, title, author, filename, title_locked, author_locked,
                       status, stage, published, ever_published)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'uploaded', 'uploaded', 0, 0)""",
                       (digest, digest, title, author, filename, title_override, bool(author)))
        return self.get(digest), False

    def update_metadata(self, book_id, title, author):
        with self.transaction() as db:
            db.execute("""UPDATE books SET title = COALESCE(?, title), author = COALESCE(?, author),
                       title_locked = CASE WHEN ? IS NOT NULL THEN 1 ELSE title_locked END,
                       author_locked = CASE WHEN ? IS NOT NULL THEN 1 ELSE author_locked END WHERE id = ?""",
                       (title, author, title, author, book_id))
        return self.get(book_id)

    def set_published(self, book_id, published):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            if row is None:
                return None
            if bool(row["published"]) != published:
                if published and not row["passages"]:
                    raise PublicationProblem("加工完成并通过索引校验后，即可上架这本书。")
                row = db.execute("""UPDATE books SET published = ?, ever_published = MAX(ever_published, ?)
                    WHERE id = ? RETURNING *""", (published, published, book_id)).fetchone()
        return self.serialize(row)

    def retry(self, book_id):
        with self.transaction() as db:
            updated = db.execute("""UPDATE books SET status = 'queued', stage = 'queued', pages_done = 0,
                step_done = 0, step_total = 0, error = '' WHERE id = ?
                AND (status = 'failed' OR (status = 'ready' AND review_pages <> '[]'))""",
                (book_id,)).rowcount
        if updated:
            LOG.info("import.retry book=%s", book_ref(book_id))
            self.enqueue(book_id)
        return bool(updated)

    def start_processing(self, book_id, options):
        with self.transaction() as db:
            updated = db.execute("""UPDATE books SET status = 'queued', stage = 'queued', pages_done = 0,
                step_done = 0, step_total = 0, error = '', processing_options = ?
                WHERE id = ? AND status IN ('uploaded', 'failed', 'ready')""",
                (options.model_dump_json(), book_id)).rowcount
        if updated:
            LOG.info("import.requested book=%s strategy=%s cards=%s", book_ref(book_id), options.strategy, options.cards)
            self.enqueue(book_id)
        return bool(updated)

    def cache_index(self, book_id, index):
        self.cache[book_id] = index
        self.cache.move_to_end(book_id)
        if len(self.cache) > 6:
            self.cache.popitem(last=False)

    def library(self, book_id):
        start = monotonic()
        with self.lock:
            if book_id in self.cache:
                self.cache.move_to_end(book_id)
                LOG.debug("index.cache_hit book=%s time_ms=%s", book_ref(book_id), elapsed_ms(start))
                return self.cache[book_id]
            path = self.artifact(book_id, "chunks")
            if path:
                index = Library(path, use_book_topics=book_id == DEFAULT_ID, use_curated_guide=False)
            else:
                index = Library(self.slices(book_id), use_book_topics=book_id == DEFAULT_ID,
                                card_file=self.folder / book_id / "card-index.json")
            self.cache_index(book_id, index)
            LOG.info("index.loaded book=%s passages=%s card_triggers=%s time_ms=%s", book_ref(book_id),
                     len(index.passages), len(index.triggers), elapsed_ms(start))
            return index

    def enqueue(self, book_id):
        self.workers.submit(copy_context().run, self.process, book_id)

    def process(self, book_id):
        with import_job():
            try:
                with trace_span("book.import", book=book_ref(book_id)) as job:
                    self.process_import(book_id, job)
            except Exception as exc:
                LOG.error("import.worker_failure book=%s %s", book_ref(book_id), exception_location(exc))

    def process_import(self, book_id, job):
        started = monotonic()
        ref = book_ref(book_id)
        with self.transaction() as db:
            claimed = db.execute("""UPDATE books SET status = 'processing', stage = 'validate', error = '',
                                   step_done = 0, step_total = 0 WHERE id = ? AND status = 'queued'
                                   RETURNING processing_options""", (book_id,)).fetchone()
        if not claimed:
            job.attributes["outcome"] = "not_queued"
            LOG.debug("import.skipped book=%s reason=not_queued", ref)
            return
        LOG.info("import.start book=%s", ref)
        current_stage = "validate"
        pages_done = pages_total = 0

        def progress(stage, done, total, step_done=0, step_total=0):
            nonlocal current_stage, pages_done, pages_total
            current_stage, pages_done, pages_total = stage, done, total or pages_total
            with self.transaction() as db:
                db.execute("""UPDATE books SET stage = ?, pages_done = ?, pages_total = COALESCE(NULLIF(?, 0), pages_total),
                            step_done = ?, step_total = ? WHERE id = ?""", (stage, done, total, step_done, step_total, book_id))
            important = stage in {"validate", "structure", "chunk", "quality", "index"} or (stage == "extract" and (done == total or done % 25 == 0))
            LOG.log(logging.INFO if important else logging.DEBUG,
                    "import.progress book=%s stage=%s pages_done=%s pages_total=%s time_ms=%s",
                    ref, stage, done, total, elapsed_ms(started))

        def publish_metadata(title, author):
            with self.transaction() as db:
                db.execute("""UPDATE books SET title = CASE WHEN title_locked = 0 AND ? <> '' THEN ? ELSE title END,
                    author = CASE WHEN author_locked = 0 AND ? <> '' THEN ? ELSE author END,
                    metadata_ready = 1 WHERE id = ?""", (title, title, author, author, book_id))
            LOG.info("import.metadata book=%s detected_title=%s detected_author=%s", ref, bool(title), bool(author))

        generation = f"processing-{uuid4().hex}"
        candidate = self.folder / book_id / generation
        failed_review = None
        published = False
        try:
            candidate.mkdir(parents=True)
            options = ProcessingOptions.model_validate_json(claimed["processing_options"])
            count, questions, review, ocr_pages, ocr_error, total = extract_book(
                self.pdf(book_id), candidate, self.cover(book_id), options, progress, publish_metadata,
                self.stopping.is_set, ocr_settings=self.ocr_settings() if self.ocr_settings else None)
            progress("index", total, total)
            with trace_span("index.build", book=ref, passages=count):
                index = Library(candidate / "chunks.jsonl", use_book_topics=book_id == DEFAULT_ID, use_curated_guide=False)
                if any(not card["chunks"] or any(cid not in index.by_id for cid in card["chunks"]) for card in index.cards):
                    raise ImportProblem("知识卡片的原文引用校验未通过。请重试加工。")
                if self.stopping.is_set():
                    raise CancelledError()
                # Publish the index and all its exports together after verification.
                with self.lock:
                    with self.transaction() as db:
                        db.execute("""UPDATE books SET status = 'ready', stage = 'ready', passages = ?, generation = ?,
                            questions = ?, review_pages = ?, ocr_pages = ?, error = ?
                            WHERE id = ?""", (count, generation, json.dumps(questions, ensure_ascii=False),
                                             json.dumps(review), ocr_pages, ocr_error, book_id))
                    published = True
                    self.cache_index(book_id, index)
            LOG.info("import.complete book=%s passages=%s ocr_pages=%s review_pages=%s time_ms=%s",
                     ref, count, ocr_pages, len(review), elapsed_ms(started))
            job.attributes.update(outcome="partial" if review else "ready", passages=count, review_pages=len(review))
            return
        except CancelledError:
            job.status = "cancelled"
            job.attributes.update(outcome="requeued", stage=current_stage)
            with self.transaction() as db:
                db.execute("UPDATE books SET status = 'queued', stage = 'queued' WHERE id = ?", (book_id,))
            LOG.info("import.requeued book=%s reason=service_stopping time_ms=%s", ref, elapsed_ms(started))
            return
        except ImportProblem as exc:
            job.status = "error"
            job.attributes.update(error_type=type(exc).__name__, stage=current_stage)
            error = str(exc)
            if exc.review_pages is not None:
                failed_review = json.dumps(exc.review_pages)
            LOG.warning("import.rejected book=%s stage=%s pages_done=%s pages_total=%s reason=%s time_ms=%s",
                        ref, current_stage, pages_done, pages_total, error, elapsed_ms(started))
        except Exception as exc:
            job.status = "error"
            job.attributes.update(error_type=type(exc).__name__, stage=current_stage)
            LOG.error("import.failure book=%s stage=%s pages_done=%s pages_total=%s %s time_ms=%s",
                      ref, current_stage, pages_done, pages_total, exception_location(exc), elapsed_ms(started))
            error = "处理 PDF 时发生错误。请重试，或上传重新导出的文件。"
        finally:
            if not published and candidate.is_dir():
                try:
                    for path in candidate.iterdir():
                        path.unlink()
                    candidate.rmdir()
                except OSError as exc:
                    LOG.warning("index.temp_cleanup_failure book=%s type=%s", ref, type(exc).__name__)
        with self.transaction() as db:
            db.execute("""UPDATE books SET status = CASE WHEN passages > 0 THEN 'ready' ELSE 'failed' END,
                stage = ?, review_pages = CASE WHEN passages > 0 THEN review_pages ELSE COALESCE(?, review_pages) END,
                error = ? WHERE id = ?""", (current_stage, failed_review, error, book_id))

    def close(self):
        self.stopping.set()
        self.workers.shutdown(wait=True, cancel_futures=True)
