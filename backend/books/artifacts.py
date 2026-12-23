"""Produce and verify the files for one import before the shelf publishes its index."""
from backend.books.errors import ImportProblem
from backend.books.pipeline import STRATEGY_LABELS, build_slices, compact, prepare_cards, write_chunk_excel, write_jsonl
from backend.observability.diagnostics import trace_span


def write_text(folder, paragraphs, check_cancelled):
    with (folder / "structured.md").open("w", encoding="utf-8") as output:
        output.write("# 结构化全文\n")
        previous = ()
        for row in paragraphs:
            check_cancelled()
            if row["section"] != previous:
                previous = row["section"]
                output.write(f"\n## {' > '.join(previous)}\n")
            page_label = f"PDF 第 {row['page']} 页"
            if row["printed"] is not None:
                page_label += f"，页标签 {row['printed']}"
            output.write(f"\n{row['text']}〔{page_label}〕\n")


def verify_chunks(paragraphs, chunks, total, step):
    step("quality", 0, 2)
    source = "".join(compact(row["text"]) for row in paragraphs)
    if source != "".join(compact(chunk["text"]) for chunk in chunks):
        raise ImportProblem("切片与结构化正文的字符不一致，无法建立索引。请重试或调整切片设置。")
    step("quality", 1, 2)
    if any(not 1 <= a <= b <= total for a, b in (chunk["pdf_page_span"] for chunk in chunks)):
        raise ImportProblem("切片页码超出原书范围，无法建立索引。")
    step("quality", 2, 2)
    return len(source)


def suggested_questions(chunks):
    headings = list(dict.fromkeys(c["section_title"] for c in chunks if c["section_title"] != "正文"))
    if headings:
        questions = [f"书里「{name[:42]}」讲了什么？" for name in headings[:3]]
    else:
        pages = list(dict.fromkeys(c["pdf_page_span"][0] for c in chunks))
        questions = [f"PDF 第 {page} 页主要讲了什么？" for page in pages[:3]]
    return questions


def export_artifacts(folder, paragraphs, options, *, total, unreadable, ocr_count, step, check_cancelled):
    write_text(folder, paragraphs, check_cancelled)
    with trace_span("pdf.slice", pages=total, strategy=options.strategy) as span:
        chunks = build_slices(paragraphs, options, lambda done, count: step("chunk", done, count))
        span.attributes["passages"] = len(chunks)
        write_jsonl(folder / "chunks.jsonl", chunks, check_cancelled)
        write_chunk_excel(folder / "chunks.xlsx", chunks)
    card_count = 0
    if options.cards:
        card_count = prepare_cards(chunks, folder, lambda done, count: step("cards", done, count))
    characters = verify_chunks(paragraphs, chunks, total, step)
    limits = f"\n- 目标长度 {options.min_chars}–{options.max_chars} 字。" if options.strategy == "semantic" else (
        f"\n- 单片长度上限 {options.max_chars} 字。" if options.strategy == "page" else "")
    (folder / "report.md").write_text(
        f"# 加工质检报告\n\n- 切片方式：{STRATEGY_LABELS[options.strategy]}。{limits}\n"
        f"- PDF {total} 页，OCR 识别成功 {ocr_count} 页，待补录 {len(unreadable)} 页。\n"
        f"- 正文 {len(paragraphs)} 个段落，{len(chunks)} 条切片，{card_count} 张导读卡片。\n"
        f"- 去空白后逐字比较通过，共 {characters} 个字符。所有切片均在 PDF 页码范围内。\n"
        "- 字符核对以提取结果为基准。扫描识别和自动识别的章节标题支持回翻原 PDF 复核。\n"
        + (f"- 待补录的 PDF 页：{', '.join(map(str, unreadable))}。\n" if unreadable else ""), encoding="utf-8")
    return len(chunks), suggested_questions(chunks)
