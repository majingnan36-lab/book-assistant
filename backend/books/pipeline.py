import json
import re
from collections import defaultdict
from itertools import groupby
from typing import Literal

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ProcessingOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: Literal["semantic", "page", "paragraph"] = "semantic"
    min_chars: int = Field(default=280, ge=80, le=1500)
    max_chars: int = Field(default=650, ge=160, le=2500)
    clean_margins: bool = True
    cards: bool = True

    @model_validator(mode="after")
    def ordered_lengths(self):
        if self.strategy == "semantic" and self.min_chars > self.max_chars:
            raise ValueError("最短长度不能大于目标上限")
        return self


ARTIFACTS = {
    "text": ("structured.md", "结构化全文.md", "text/markdown"),
    "chunks": ("chunks.jsonl", "语义切片.jsonl", "application/x-ndjson"),
    "chunk_excel": ("chunks.xlsx", "语义切片.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "cards": ("cards.md", "知识卡片.md", "text/markdown"),
    "card_excel": ("cards.xlsx", "知识卡片.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "report": ("report.md", "加工质检报告.md", "text/markdown"),
}

STRATEGY_LABELS = {"semantic": "按章节和段落聚合", "page": "按 PDF 页切分", "paragraph": "逐段切分"}
SENTENCE_END = re.compile(r"[。！？；]|[.!?;](?=\s|$)")
CASE_START = re.compile(r"^(?:例如|比如|举例来说|案例[：:]|For example\b|For instance\b)", re.I)


def compact(text):
    return re.sub(r"\s+", "", text)


def split_page_block(text, size):
    while len(text) > size:
        window = text[:size]
        offset = max((item.end() for item in SENTENCE_END.finditer(window) if item.end() >= size // 2), default=0)
        if not offset:
            space = window.rfind(" ", size // 2)
            offset = space if space > 0 else size
        yield text[:offset].strip()
        text = text[offset:].strip()
    if text:
        yield text


class SliceStrategy:
    """Default to whole paragraphs and a shared context within each section."""

    def group_key(self, row):
        return row["section"]

    def parts(self, text, options):
        return (text,)

    def starts_group(self, new_case):
        return False

    def split_before(self, length, part_size, options):
        return False


class SemanticSlices(SliceStrategy):
    def starts_group(self, new_case):
        return new_case

    def split_before(self, length, part_size, options):
        # A short group may exceed the target to keep a paragraph intact.
        return (length + 2 + part_size > options.max_chars
                and (length >= options.min_chars or part_size >= options.max_chars))


class PageSlices(SliceStrategy):
    def group_key(self, row):
        return row["section"], row["page"]

    def parts(self, text, options):
        return split_page_block(text, options.max_chars)

    def split_before(self, length, part_size, options):
        return length + 2 + part_size > options.max_chars


class ParagraphSlices(SliceStrategy):
    def starts_group(self, new_case):
        return True


STRATEGIES = {"semantic": SemanticSlices, "page": PageSlices, "paragraph": ParagraphSlices}


def append_chunk(chunks, pending, kind):
    if not pending:
        return
    section = pending[0][0]["section"]
    chunks.append({
        "chunk_id": f"C{len(chunks) + 1:05}", "type": kind,
        "section_title": section[-1], "chap_path": " > ".join(section), "subsection": section[-1],
        "pdf_page_span": [pending[0][0]["page"], pending[-1][0]["page"]],
        "printed_page_span": [pending[0][0]["printed"], pending[-1][0]["printed"]],
        "text": "\n\n".join(part for _, part in pending),
    })
    pending.clear()


def add_context(chunks, start, number):
    end = len(chunks)
    for index in range(start, end):
        chunk = chunks[index]
        context = [chunk["chap_path"]]
        if index > start:
            context.append("上文 " + chunks[index - 1]["text"][-60:])
        if index + 1 < end:
            context.append("下文 " + chunks[index + 1]["text"][:60])
        chunk["alt_id"] = f"S{number:04}-P{index - start + 1:02}"
        chunk["section_context"] = "\n".join(context)


def build_slices(paragraphs, options, checkpoint):
    strategy = STRATEGIES[options.strategy]()
    chunks = []
    processed = 0
    checkpoint(processed, len(paragraphs))
    groups = groupby(paragraphs, key=strategy.group_key)
    for number, (_, group) in enumerate(groups, 1):
        first = len(chunks)
        pending = []
        length = 0
        kind = "论述"
        for row in group:
            new_case = bool(CASE_START.match(row["text"]))
            if pending and (row["heading"] or row["page"] > pending[-1][0]["page"] + 1
                            or strategy.starts_group(new_case)):
                append_chunk(chunks, pending, kind)
                length = 0
            if not pending and (new_case or row["heading"]):
                kind = "案例" if new_case else "论述"
            for part in strategy.parts(row["text"], options):
                if pending and strategy.split_before(length, len(part), options):
                    append_chunk(chunks, pending, kind)
                    length = 0
                length += len(part) + (2 if pending else 0)
                pending.append((row, part))
            processed += 1
            if processed % 25 == 0 or processed == len(paragraphs):
                checkpoint(processed, len(paragraphs))
        append_chunk(chunks, pending, kind)
        add_context(chunks, first, number)
    return chunks


def write_jsonl(path, rows, cancelled):
    with path.open("w", encoding="utf-8") as output:
        for row in rows:
            cancelled()
            output.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_sheet(path, name, headings, widths, rows):
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(name)
    sheet.freeze_panes = "B2"
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    header = []
    for title in headings:
        cell = WriteOnlyCell(sheet, title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="315D4A")
        header.append(cell)
    try:
        sheet.append(header)
        for row in rows:
            cells = [WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value)
                     for value in row]
            for cell in cells:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
            sheet.append(cells)
        workbook.save(path)
    finally:
        if not sheet.closed:
            sheet.close()
        workbook.close()


def write_chunk_excel(path, chunks):
    def rows():
        for chunk in chunks:
            text = chunk["text"]
            # One PDF block can exceed Excel's cell limit; continue it in the next row.
            for offset in range(0, len(text), 16000):
                yield [chunk["chunk_id"], chunk["chap_path"], chunk["type"], *chunk["pdf_page_span"],
                       *chunk["printed_page_span"], offset // 16000 + 1, text[offset:offset + 16000],
                       chunk["section_context"]]
    write_sheet(path, "语义切片",
                ["切片编号", "章节", "类型", "PDF 起页", "PDF 止页", "起页标签", "止页标签", "单元格分段", "原文", "上下文"],
                [13, 29, 10, 11, 11, 11, 11, 13, 64, 53], rows())


def prepare_cards(chunks, folder, checkpoint):
    sections = defaultdict(list)
    for chunk in chunks:
        sections[chunk["chap_path"]].append(chunk)
    groups = list(sections.items())
    if len(groups) > 60:
        groups = [groups[index * (len(groups) - 1) // 59] for index in range(60)]
    if len(groups) == 1:
        title, entries = groups[0]
        count = min(5, (len(entries) + 2) // 3)
        groups = [(f"{title}（PDF 第 {group[0]['pdf_page_span'][0]}–{group[-1]['pdf_page_span'][1]} 页）", group)
                  for i in range(count)
                  if (group := entries[i * len(entries) // count:(i + 1) * len(entries) // count])]
    markdown = ["# 知识卡片", "", "按章节生成的原文导读卡片。每条摘录都可回查 PDF。"]
    cards = []
    references = []
    checkpoint(0, len(groups))
    for position, (title, group) in enumerate(groups, 1):
        picks = [group[index] for index in sorted({0, len(group) // 2, len(group) - 1})]
        card_id = f"K{position:03}"
        question = f"「{title}」主要讲了什么？"
        cards.append({"id": card_id, "title": title, "questions": [question],
                      "chunks": [item["chunk_id"] for item in picks]})
        markdown.extend(["", f"## {card_id} · {title}", "", question])
        for item in picks:
            first, last = item["pdf_page_span"]
            quote = " ".join(item["text"][:160].split())
            pages = str(first) if first == last else f"{first}–{last}"
            markdown.extend(["", f"- {item['chunk_id']}（PDF {pages} 页）", f"  > {quote}"])
            references.append([card_id, title, question, item["chunk_id"], first, last, quote])
        checkpoint(position, len(groups))
    (folder / "card-index.json").write_text(json.dumps(cards, ensure_ascii=False), encoding="utf-8")
    (folder / "cards.md").write_text("\n".join(markdown) + "\n", encoding="utf-8")
    write_sheet(folder / "cards.xlsx", "知识卡片", ["卡片编号", "导读主题", "触发问题", "切片编号", "PDF 起页",
                "PDF 止页", "原文摘录"], [13, 29, 39, 13, 11, 11, 64], references)
    return len(cards)
