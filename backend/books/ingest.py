import json
import logging
import os
import re
from collections import Counter, defaultdict
from concurrent.futures import CancelledError
from contextlib import nullcontext
from dataclasses import asdict
from functools import cache
from math import ceil
from pathlib import Path
from time import monotonic

import httpx
import pymupdf

from backend.books.book_metadata import FRONT_PAGES, FrontLine, detect_metadata, front_lines
from backend.books.artifacts import export_artifacts
from backend.books.errors import ImportProblem
from backend.books.pipeline import compact
from backend.observability.diagnostics import elapsed_ms, exception_location, log_input, log_output, trace_span
from backend.books.ocr_settings import resolve_ocr_settings
from backend.books.remoteocr import OCRBlock, OCRError, encode_page


MAX_PAGES = 2000
TEXT_FLAGS = pymupdf.TEXTFLAGS_BLOCKS & ~pymupdf.TEXT_PRESERVE_IMAGES
CHAPTER = re.compile(r"^(?:第[一二三四五六七八九十百零〇\d]+[篇卷部章节回]|章节\s*\d+|Chapter\s+\w+|序言$|前言$|后记$|附录[一二三四五六七八九十\d\s：:]|Appendix\s+\w+)", re.I)
CJK_WRAP = re.compile(r"(?<=[\u3400-\u9fff])\n(?=[\u3400-\u9fff。，！？；：])")
PAGE_MARKER = re.compile(r"^[-–—·\s]*[0-9０-９]{1,5}[-–—·\s]*$")
MISSING_GLYPH = re.compile(r"\(cid:\s*\d+\)", re.I)
PDF_ERRORS = (RuntimeError, ValueError, pymupdf.mupdf.FzErrorBase)
LOG = logging.getLogger("book_assistant.ingest")


def clean_block(raw):
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    return CJK_WRAP.sub("", "\n".join(lines)).replace("\n", " ")


def readable_characters(text):
    if PAGE_MARKER.fullmatch(text):
        return 0
    return sum(char.isalnum() for char in MISSING_GLYPH.sub("", text))


def scan_candidate(page, characters):
    if characters >= 40:
        return False
    try:
        # Image bounds are unrotated and may represent separate tiles of one scan.
        bounds = page.rect * page.derotation_matrix
        area = sum((pymupdf.Rect(image["bbox"]) & bounds).get_area() for image in page.get_image_info())
    except PDF_ERRORS as error:
        LOG.debug("pdf.image_detection_error page=%s type=%s", page.number + 1, type(error).__name__)
        return not characters
    if not characters:
        return area > 0
    return area >= bounds.get_area() * 0.35


def text_blocks(page, language, ocr_directory, recognize_cloud, local_progress=None):
    try:
        blocks = page.get_text("blocks", flags=TEXT_FLAGS, sort=True)
    except PDF_ERRORS as error:
        LOG.warning("pdf.text_layer_error page=%s type=%s", page.number + 1, type(error).__name__)
        blocks, characters = [], 0
    else:
        characters = sum(readable_characters(block[4]) for block in blocks)
        if not scan_candidate(page, characters):
            return blocks, "text" if characters else "blank", None

    cloud_blocks = recognize_cloud(page, characters)
    if cloud_blocks:
        result = [(*(block.box or (0, page.rect.height / 2, 0, page.rect.height / 2)), block.text, index, 0)
                  for index, block in enumerate(cloud_blocks) if not block.metadata]
        return result, "ocr", cloud_blocks
    tessdata = ocr_directory()
    if tessdata:
        if local_progress:
            local_progress()
        try:
            parsed = page.get_textpage_ocr(flags=TEXT_FLAGS, language=language, dpi=180,
                                           full=not characters, tessdata=tessdata)
            ocr = page.get_text("blocks", textpage=parsed, sort=True)
            if sum(readable_characters(block[4]) for block in ocr) > characters:
                return ocr, "ocr", parsed
        except PDF_ERRORS as error:
            LOG.warning("ocr.local_failure page=%s type=%s", page.number + 1, type(error).__name__)
    return blocks if characters else [], "review", None


def front_matter(page, source):
    if not isinstance(source, list):
        try:
            return front_lines(page, source)
        except PDF_ERRORS as error:
            LOG.warning("pdf.metadata_page_unreadable page=%s %s", page.number + 1, exception_location(error))
            return []
    lines = []
    for block in source:
        box = block.box or (0, page.rect.height * 0.2, page.rect.width, page.rect.height * 0.25)
        values = [" ".join(line.split()) for line in block.text.splitlines() if line.strip()]
        height = max(9, (box[3] - box[1]) / max(1, len(values)))
        for index, value in enumerate(values):
            top = box[1] + index * height
            size = max(30, min(80, height)) if block.title else min(16, height)
            lines.append(FrontLine(value, size, (box[0], top, box[2], top + height)))
    return lines


def load_page_checkpoint(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["state"] not in {"text", "ocr", "blank"}:
            return None
        body = [(text, first, tuple(edge)) for text, first, edge in data["body"]]
        if any(not isinstance(text, str) or not isinstance(first, str) or len(edge) != 2
               or not all(isinstance(part, str) for part in edge) for text, first, edge in body):
            return None
        front = None
        if data["front"] is not None:
            lines, width, height = data["front"]
            front = ([FrontLine(**line) for line in lines], width, height)
        return data["state"], body, front
    except (OSError, ValueError, KeyError, TypeError):
        return None


def save_page_checkpoint(path, state, body, front):
    if front is not None:
        lines, width, height = front
        front = ([asdict(line) for line in lines], width, height)
    try:
        path.parent.mkdir(exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps({"state": state, "body": body, "front": front}, ensure_ascii=False),
                        encoding="utf-8")
        temp.replace(path)
    except OSError as error:
        LOG.warning("pdf.checkpoint_write_failure page=%s type=%s", path.stem, type(error).__name__)


def page_body(blocks, height):
    body = []
    for _, top, _, bottom, raw, _, kind in blocks:
        text = clean_block(raw)
        if kind != 0 or not text:
            continue
        side = "top" if bottom <= 0.08 * height else "bottom" if top >= 0.92 * height else ""
        edge = (side, "".join(text.split()))
        first = next((line.strip() for line in raw.splitlines() if line.strip()), text)
        body.append((text, first, edge))
    return body


def page_records(document, progress, publish_metadata, providers, cache_dir, checkpoints, cancelled):
    bookmarks = defaultdict(list)
    try:
        outline = document.get_toc()
    except PDF_ERRORS as error:
        LOG.warning("pdf.outline_unreadable type=%s", type(error).__name__)
        outline = []
    for level, title, page in outline:
        if 1 <= page <= len(document) and title.strip():
            bookmarks[page].append((level, title.strip()))

    margin_counts = Counter()
    records = []
    unreadable = []
    ocr_count = 0
    front = []
    front_count = min(FRONT_PAGES, len(document))
    language = os.environ.get("BOOK_OCR_LANGUAGE", "chi_sim+eng")
    tessdata = os.environ.get("BOOK_OCR_TESSDATA") or None
    ocr_error = ""
    reported_providers = set()
    page_states = Counter()

    def recognize_cloud(page, native_characters):
        nonlocal ocr_error

        def usable(blocks):
            return sum(readable_characters(block.text) for block in blocks if not block.metadata) > native_characters

        path = cache_dir / f"{page.number + 1}.json"
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, list):
                blocks = [OCRBlock(**block) for block in stored]
                if usable(blocks):
                    LOG.debug("ocr.cache_hit page=%s blocks=%s", page.number + 1, len(blocks))
                    return blocks
        except (OSError, ValueError, TypeError):
            pass
        available = [(stage, provider) for stage, provider in providers if not provider.unavailable]
        problems = [provider.unavailable for _, provider in providers if provider.unavailable]
        if not available:
            if problems:
                ocr_error = " ".join(problems)
            return []
        try:
            image = encode_page(page)
        except OCRError as error:
            ocr_error = str(error)
            LOG.warning("ocr.image_rejected page=%s reason=%s", page.number + 1, ocr_error)
            return []
        except PDF_ERRORS as error:
            ocr_error = "有扫描页无法渲染成图像。请重新导出 PDF 后再试。"
            LOG.warning("ocr.render_failure page=%s type=%s", page.number + 1, exception_location(error))
            return []
        for stage, provider in available:
            progress(stage, page.number, len(document))
            start = monotonic()
            LOG.log(logging.DEBUG if stage in reported_providers else logging.INFO,
                    "ocr.try page=%s stage=%s image_width=%s image_height=%s encoded_bytes=%s",
                    page.number + 1, stage, image[1], image[2], len(image[0]))
            reported_providers.add(stage)
            try:
                with trace_span("ocr.page", page=page.number + 1, provider=stage) as span:
                    log_input("ocr.page", page=page.number + 1, provider=stage, width=image[1], height=image[2],
                              encoded_bytes=len(image[0]), native_chars=native_characters)
                    blocks = provider.recognize(page, image)
                    span.attributes.update(blocks=len(blocks), usable=usable(blocks))
                    log_output(text_chars=sum(len(block.text) for block in blocks if not block.metadata),
                               metadata_blocks=sum(block.metadata for block in blocks))
            except OCRError as error:
                LOG.warning("ocr.failure page=%s stage=%s provider_unavailable=%s reason=%s time_ms=%s",
                            page.number + 1, stage, bool(provider.unavailable), str(error), elapsed_ms(start))
                problems.append(str(error))
                continue
            if not usable(blocks):
                LOG.debug("ocr.no_usable_text page=%s stage=%s blocks=%s time_ms=%s",
                          page.number + 1, stage, len(blocks), elapsed_ms(start))
                problems.append(f"{provider.label}未提取到可用文字。")
                continue
            LOG.debug("ocr.success page=%s stage=%s blocks=%s time_ms=%s",
                      page.number + 1, stage, len(blocks), elapsed_ms(start))
            try:
                cache_dir.mkdir(exist_ok=True)
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps([asdict(block) for block in blocks], ensure_ascii=False), encoding="utf-8")
                temp.replace(path)
            except OSError as error:
                LOG.warning("ocr.cache_write_failure page=%s type=%s", page.number + 1, type(error).__name__)
            return blocks
        ocr_error = " ".join(problems)
        return []

    @cache
    def ocr_directory():
        try:
            folder = Path(pymupdf.get_tessdata(tessdata))
            if all((folder / f"{code}.traineddata").is_file() for code in language.split("+")):
                LOG.debug("ocr.local_config status=ready")
                return str(folder)
        except (*PDF_ERRORS, OSError, TypeError):
            pass
        LOG.debug("ocr.local_config status=unavailable")
        return None

    reused = 0
    total = len(document)
    progress("metadata", 0, total)
    for number in range(1, total + 1):
        if cancelled():
            raise CancelledError()
        checkpoint = checkpoints / f"{number}.json"
        cached = load_page_checkpoint(checkpoint)
        if cached and (number > front_count or cached[2] is not None):
            state, body, front_page = cached
            reused += 1
            LOG.debug("pdf.checkpoint_hit page=%s state=%s", number, state)
        else:
            try:
                page = document[number - 1]
                blocks, state, textpage = text_blocks(
                    page, language, ocr_directory, recognize_cloud,
                    lambda: progress("ocr_local", number - 1, total))
                width, height = page.rect.width, page.rect.height
                front_page = (front_matter(page, textpage), width, height) if number <= front_count else None
                body = page_body(blocks, height)
            except PDF_ERRORS as error:
                LOG.warning("pdf.page_unreadable page=%s type=%s", number, exception_location(error))
                state, body, front_page = "review", [], ([], 1, 1)
                ocr_error = "有页面无法读取。可以重新导出 PDF 后再试。"
            if state != "review":
                save_page_checkpoint(checkpoint, state, body, front_page)
        page_states[state] += 1
        LOG.debug("pdf.page page=%s result=%s blocks=%s", number, state, len(body))
        if number <= front_count:
            front.append(front_page)
            if number == front_count:
                with trace_span("pdf.metadata", pages=front_count):
                    publish_metadata(*detect_metadata(front, document.metadata or {}))
        if state == "review":
            unreadable.append(number)
        if state == "ocr":
            ocr_count += 1
        margin_counts.update({edge for text, _, edge in body if edge[0] and len(text) <= 90 and not CHAPTER.match(text)})
        records.append(body)
        if number <= front_count or number % 5 == 0 or number == total or (not cached and state in {"ocr", "review"}):
            progress("metadata" if number < front_count else "extract", number, total)

    repeat = {edge for edge, count in margin_counts.items() if count >= max(4, ceil(len(document) * 0.5))}
    LOG.info("pdf.extracted pages=%s native=%s ocr=%s blank=%s review=%s reused=%s", total, page_states["text"],
             page_states["ocr"], page_states["blank"], page_states["review"], reused)
    if unreadable:
        LOG.debug("pdf.review_pages pages=%s", unreadable)
    return records, bookmarks, repeat, unreadable, ocr_count, ocr_error


def structure_records(records, bookmarks, repeat, printed_labels, checkpoint):
    sections = []
    result = []

    def set_heading(level, title):
        while sections and sections[-1][0] >= level:
            sections.pop()
        sections.append((level, title))

    checkpoint(0, len(records))
    for page, blocks in enumerate(records, 1):
        remaining = {compact(title): (level, title) for level, title in bookmarks.get(page, [])}
        # A bookmark can identify the page without a matching text block (e.g. stylized headings).
        if len(remaining) == 1 and not any(compact(first) in remaining for _, first, _ in blocks):
            set_heading(*next(iter(remaining.values())))
        for text, first, edge in blocks:
            if repeat is not None and (edge in repeat or (edge[0] == "bottom" and PAGE_MARKER.fullmatch(text))):
                continue
            heading = remaining.get(compact(first))
            if heading is None and len(first) <= 65 and CHAPTER.match(first) and not re.search(r"[。！？!?]$", first):
                part = re.match(r"^(?:第.{1,12}[篇卷部]|序言|前言|后记|附录|Appendix)", first, re.I)
                heading = (1 if part else 2, first)
            if heading:
                set_heading(*heading)
            result.append({"section": tuple(title for _, title in sections) or ("正文",),
                           "heading": bool(heading), "page": page, "printed": printed_labels.get(page), "text": text})
        if page % 10 == 0 or page == len(records):
            checkpoint(page, len(records))
    return result


def extract_book(pdf: Path, folder: Path, cover: Path, options, progress, publish_metadata, cancelled, *, ocr_settings=None):
    def check_cancelled():
        if cancelled():
            raise CancelledError()

    progress("validate", 0, 0)
    try:
        document = pymupdf.open(pdf)
    except PDF_ERRORS as exc:
        raise ImportProblem("PDF 无法打开，请重新导出文件后再上传。") from exc
    with document:
        if document.needs_pass:
            raise ImportProblem("PDF 有密码保护，请先解密后再上传。")
        if not document.is_pdf or not len(document):
            raise ImportProblem("PDF 没有可以读取的页面。")
        if len(document) > MAX_PAGES:
            raise ImportProblem(f"PDF 超过 {MAX_PAGES} 页，请分卷上传。")
        ocr = ocr_settings or resolve_ocr_settings()
        remote = ocr.enabled("primary") or ocr.enabled("backup")
        with (httpx.Client(timeout=httpx.Timeout(22, connect=8), follow_redirects=False) if remote else nullcontext()) as client:
            providers = [(stage, ocr.provider(name, client, cancelled=cancelled))
                         for name, stage in (("primary", "ocr"), ("backup", "ocr_backup")) if ocr.enabled(name)]
            LOG.info("pdf.open pages=%s cloud_stages=%s", len(document), [stage for stage, _ in providers])
            with trace_span("pdf.extract", pages=len(document)) as span:
                records, bookmarks, repeat, unreadable, ocr_count, ocr_error = page_records(
                    document, progress, publish_metadata, providers, cover.parent / "remoteocr-cache",
                    cover.parent / "page-cache-v1", cancelled)
                span.attributes.update(ocr_pages=ocr_count, review_pages=len(unreadable))
        check_cancelled()
        printed_labels = {}
        try:
            if document.get_page_labels():
                printed_labels = {page.number + 1: page.get_label() or None for page in document}
        except PDF_ERRORS as error:
            LOG.warning("pdf.page_labels_unreadable type=%s", type(error).__name__)
        try:
            cover_page = document[0]
            # Scale to a small thumbnail without allocating a full-size page raster.
            scale = min(400 / max(1, cover_page.rect.width), 540 / max(1, cover_page.rect.height), 2.0)
            cover_page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).save(cover)
        except (*PDF_ERRORS, OSError) as error:
            LOG.warning("pdf.cover_failed page=1 %s", exception_location(error))
    total = len(records)

    def step(stage, done, count):
        check_cancelled()
        progress(stage, total, total, done, count)

    paragraphs = structure_records(records, bookmarks, repeat if options.clean_margins else None,
                                   printed_labels, lambda done, count: step("structure", done, count))
    if not paragraphs:
        if unreadable:
            details = ocr_error or "请检查默认 OCR 密钥或本机 OCR 配置，再重试处理。"
            raise ImportProblem(f"没有识别出正文。{details}", review_pages=unreadable)
        raise ImportProblem("PDF 中没有可索引的正文。请检查文件文字层。")
    count, questions = export_artifacts(
        folder, paragraphs, options, total=total, unreadable=unreadable, ocr_count=ocr_count,
        step=step, check_cancelled=check_cancelled,
    )
    return count, questions, unreadable, ocr_count, ocr_error if unreadable else "", total
