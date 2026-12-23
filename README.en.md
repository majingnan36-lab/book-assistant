# Book Assistant

[简体中文](README.md) · **English**

Book Assistant is a locally hosted reading app built with FastAPI and Vue. Upload a PDF, ask a question and open the cited page to check the answer. You can also bring several books into a roundtable to see where their authors agree and where their advice differs.

[Quick start](#quick-start-on-windows) · [Project timeline](#project-timeline)

## Video walkthrough

How does *Rich Dad Poor Dad* distinguish assets from liabilities? Follow a PDF from upload to a cited answer, check the original page, then bring *How to Win Friends and Influence People* into a discussion about reviewing household spending together.

[![Watch the Book Assistant walkthrough](docs/media/walkthrough.jpg)](docs/media/book-walkthrough.mp4)

**[▶ Watch the full walkthrough](docs/media/book-walkthrough.mp4)** · 06:14 · Mandarin narration and Chinese captions

| Time | What you’ll see |
| --- | --- |
| 00:27 | Upload a PDF, adjust chunking, review the results and publish to the shelf |
| 02:07 | Explore the reading guide, ask a question and check the cited page |
| 02:56 | Inspect retrieved passages and see how quotes are verified |
| 03:34 | Compare two books’ responses and review the moderator’s summary |
| 04:16 | Review sessions, model requests, token usage and latency |
| 05:32 | Configure models and OCR, then test the connections |

## What you can do

| Task | How it works |
| --- | --- |
| Build a library | Extract text or run OCR on scans. Adjust chunking, track progress, retry missed pages and check quality before publishing to your shelf. |
| Read with evidence | Explore a chapter, ask follow-up questions and jump from a citation to the original PDF page. |
| Put ideas into practice | Start with a reading guide, discuss a personal experience or rehearse a scenario and review your choices. |
| Compare books | Each book responds with its own evidence. A moderator summarizes common ground, disagreements and when each recommendation applies. |
| Configure models | Choose the default model, an OpenAI-compatible service or a local model. Test connections and set up fallback models and OCR. |
| Inspect a response | Search past turns, check which passages reached the model and review latency, token usage and failures. |

The interface is in Chinese. This guide includes the labels you'll see on screen. Depending on your settings, external services may receive book passages or scanned pages.

## Quick start on Windows

Install Git and Python 3.11 or later. The repository includes a built frontend. Run these commands in PowerShell.

```powershell
git clone https://github.com/OpenMindForge/book-assistant.git
cd book-assistant
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py --no-key-prompt
```

Open the address printed in your terminal, usually [http://127.0.0.1:8765](http://127.0.0.1:8765). The server tries another port if necessary. Use `--port 8875` to select a fixed port. Press **Ctrl+C** to stop it.

You can process text-based PDFs and browse source pages without a chat model. Bring your own PDF. The books shown in the video are not bundled.

## Set up a model

1. Open **模型配置** (Model Settings). Choose the default model, OpenAI, DeepSeek, Alibaba Cloud Model Studio, Ollama or a custom OpenAI-compatible provider. The endpoint must support streaming `/chat/completions`.
2. Enter the base URL, model ID and any required API key. For local Ollama, use `http://127.0.0.1:11434/v1` and a model ID from `ollama list`.
3. Save and run **连通性测试** (Connection Test). Check the reply and latency, then select **设为当前模型** (Use as Default).

Advanced settings control output limits, JSON mode and streaming usage reports. For local Qwen3, consider enabling JSON output and setting `$env:OLLAMA_CONTEXT_LENGTH = '8192'` before starting `ollama serve`.

The app retries transient failures up to three times before trying configured alternatives. Configuration errors can trigger an immediate switch. Content moderation rejections stop the attempt. The selected fallback applies to the current run.

## Read your first book

1. **添加书籍** (Add Book). Drop in a PDF up to 500 MB and 2,000 pages. Duplicate uploads reuse the existing book. Uploading leaves it in **待上架** (Pending).
2. **设置加工** (Processing Settings). Group paragraphs by section, split by PDF page or preserve each paragraph. Adjust length targets, remove repeated margins or generate reading cards. Section grouping can exceed the target to keep a paragraph intact.
3. **开始加工** (Start Processing). Follow extraction, OCR, section detection, chunking, card generation, validation and indexing. You can leave the page and return later. Started jobs resume after a restart.
4. **加工详情** (Processing Details). Review the quality report. Download structured text, JSONL or Excel passages, and Markdown or Excel reading cards.
5. **上架** (Publish to Shelf). This enables local reading and Q&A. Unlisting a book pauses access from reading and roundtable views while preserving its files and index.

Try asking *“How does the author distinguish assets from liabilities?”* Open a page link to read the surrounding passage. Citation checks compare quoted text with retrieved passages while ignoring whitespace. They cannot guarantee that the interpretation is correct. PDF page positions may differ from printed page numbers.

**阅读导览** (Reading Guide) offers topics and practice scenarios. You can also discuss an experience or ask directly about the book. When evidence is insufficient, the assistant may give a general response without attributing it to the author.

## Compare books

Open **书籍圆桌** (Book Roundtable), choose two or more published books and ask one question. Each participant retrieves evidence from its own book. Participants with verified contributions can respond to one another. The moderator then summarizes agreements, differences and possible next steps. Follow up to continue the discussion.

## Scanned PDFs

Remote OCR URLs are placeholders. Supply compatible endpoints and separate OCR credentials. Configure Primary OCR and the Backup OCR fallback under **模型配置 → 多模态理解模型**. Test each service with a sample image. For missed pages, open **待补录**, inspect the PDF and choose **开始补录**. Image-only pages may contain no text. Previously indexed passages remain available until a replacement index passes validation.

| Environment variable | Purpose |
| --- | --- |
| `BOOK_DATA_DIR` | Override the local data directory |
| `READER_API_KEY`, `READER_MODEL` | Default OpenAI API key and model (gpt-4o-mini) |
| `READER_OCR_API_KEY`, `READER_OCR_BACKUP_API_KEY` | Primary and fallback OCR credentials |
| `BOOK_OCR_MODE=local` | Restrict OCR to local processing |
| `BOOK_OCR_TESSDATA`, `BOOK_OCR_LANGUAGE` | Tesseract data directory and languages, defaulting to `chi_sim+eng` |

## Inspect requests and protect your data

- **会话总览** (Conversation Overview) groups follow-ups and shows request traces, retrieved passages, model replies and citation checks. Starting a new chat or reloading the reader starts a new session.
- **模型调用观测** (Model Metrics) filters calls by date, model and source. Retries and repair attempts count separately. Token totals depend on provider reports. Metrics refresh every five minutes, with daily reconciliation at midnight Beijing time.
- Search `logs/backend.log` by request ID or trace ID. Use `--log-level debug` for more detail. Run `python run.py --collect-model-stats` to refresh historical statistics manually.

**Privacy:** Cloud chat providers receive questions, recent context and selected passages. Cloud OCR providers receive individual page images. For local processing, use a local chat model, disable cloud fallbacks and set `BOOK_OCR_MODE=local`.

The default `data/` folder holds PDFs, extracted text, indexes and SQLite databases. Windows protects saved API keys with DPAPI. Session archives are compressed but unencrypted and do not expire automatically. INFO logs include redacted request bodies and replies, which can still contain personal information and book excerpts. Keep the service, logs and backups private.

## Development

The backend lives in `backend/`, with API routes, book processing, reading workflows and observability in separate packages. See the [backend handover guide](docs/backend.md) (Chinese). To rebuild the frontend, use Node.js 22.12 or later in the 22.x series.

```powershell
cd frontend
npm ci
npm run build
cd ..
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Use `npm run watch` in `frontend/` while editing Vue components. Refresh the page served by FastAPI to see the changes.

## Project timeline

The in-app update history covers December 5–12, 2026. Git history starts on December 13. Expand a date to see each change in order.

<details>
<summary><strong>2026-12-05 · Designing answers with page references</strong> (1 change)</summary>

- The first design used *How to Win Friends and Influence People* to map out a local workflow from PDF extraction and chunking to retrieval and answers with page references.

</details>

<details>
<summary><strong>2026-12-06 · The first bookshelf, PDF uploads and OCR</strong> (6 changes)</summary>

- The first prototype streamed answers from the default model and linked citations to the source PDF.
- The team documented extraction, chunking, quality checks, Q&A integration and startup in a reusable workflow.
- The bookshelf accepted PDFs up to 500 MB, imported them automatically and let readers edit the title and author detected from the opening pages.
- Scanned pages gained remote OCR with a fallback service. Citations kept the original PDF page numbers.
- The test library expanded to include 《学习观》 and *Selected Works of Mao Tse-tung*.
- Answers began explaining arguments, examples and applications. Progress messages showed retrieval, model wait time and generation.

</details>

<details>
<summary><strong>2026-12-07 · Guided reading, follow-ups and practice</strong> (6 changes)</summary>

- Guided reading, personal conversations and practice scenarios added follow-up questions, suggested actions and reflection.
- Processing began reusing extracted pages. Readers could retry missed scans and check the original PDF while using available passages.
- Follow-up questions and mode switching became more reliable. When retrieval fell short, answers labeled general guidance separately.
- Markdown formatting and KaTeX math rendering became available in the reader.
- A scanned edition of *The Warren Buffett Way* joined the test library, prompting a review of chapter coverage for whole-book questions.
- Backend logs began tracking uploads, processing, retrieval, model calls and failures.

</details>

<details>
<summary><strong>2026-12-10 · Roundtables, traces and model metrics</strong> (5 changes)</summary>

- Traces and spans connected retrieval, model calls and citation checks in a call tree with timings, inputs and outputs.
- Roundtables let each book retrieve its own evidence, cite pages and respond to other books before a moderator summarized the discussion.
- Roundtables gained repair attempts for invalid responses and citations. Error messages distinguished missing evidence, timeouts, rate limits and moderation while preserving completed turns.
- A model dashboard added filters for date, model and source, plus success rates, latency, time to first content and token usage. Records followed Beijing time.
- The frontend split into dedicated pages and the backend separated book management, reading and observability.

</details>

<details>
<summary><strong>2026-12-11 · Processing controls, publishing and monitoring</strong> (20 changes)</summary>

- A settings page added model selection, key storage and test prompts for the default model, OpenAI-compatible services and local Ollama/Qwen models.
- Bookshelf cards, progress indicators, navigation and mobile reading layouts received a visual update.
- Books gained pending, published and unpublished states. Unpublishing preserved files and processing results. *The Almanack of Naval Ravikant* joined the test library.
- Model calls gained retries, automatic fallback and copyable JSON for successful and failed attempts.
- Call statistics began refreshing every five minutes, with daily archives and adjustable page sizes.
- Upload and processing became separate steps. Readers could keep the defaults or change chunking, cleanup and knowledge card settings while tracking progress by stage.
- After quality checks and indexing, readers could download the text, passages, cards and report, then publish manually. The team verified the full workflow and citations with 《价值心法》.
- Reading themes began following readers across pages, and shortcuts gained bookmark animations.
- Roundtable seats gained arrival and speaking animations. Discussions with more than six books switched to a theater layout.
- Settings grouped models by capability and added editable primary and fallback OCR connections with built-in tests.
- The moderator began summarizing all verified contributions and replies in batches, covering agreement, disagreement, conditions and next steps.
- Trace diagrams gained more space, a consistent background and an animated execution timeline.
- The navigation bar stayed visible while scrolling. Practice, personal reflection and trace actions moved into one row.
- Backend logs linked requests and responses by span, masked API keys and preserved partial output from interrupted streams.
- A separate dialog displayed OCR progress, missing pages, PDF links and retry controls without stretching bookshelf cards.
- The bookshelf gained a project timeline with feature filters and a choice of chronological order.
- A reminder encouraged readers to check for image-only pages before retrying OCR.
- Line charts connected metric samples and initially marked gaps with dashed lines.
- Charts then began plotting empty intervals as zero, with an explanation when selected.
- Call details gained a timing track for headers, first content and completion, alongside status, usage and trace IDs.

</details>

<details>
<summary><strong>2026-12-12 · Conversation history, chapter retrieval and navigation</strong> (10 changes)</summary>

- Call details adopted the reading theme and added a proportional input/output token bar alongside raw counts.
- The backend separated single-book Q&A, roundtable calls, chunking and export checks. Shared transaction handling, regression tests and a handover guide followed.
- Readers could inspect each attempt’s redacted request, system prompt, passages, reply and citation checks, then open the cited PDF page.
- Chapter summaries began sampling body text across subsections and giving less weight to front matter and isolated headings.
- A searchable conversation overview brought together single-book questions, roundtables and test prompts, including evidence, summaries and traces.
- New records persisted locally across restarts. Older turns with incomplete traces appeared as historical summaries.
- The overview added five-second refreshes, source and status filters, usage totals and an hourly view of the last 24 hours.
- The bookshelf placed conversations first in an animated navigation group that moved to its own row on narrow screens.
- Roundtable and model dashboard shortcuts moved into a consistent right-aligned group.
- Navigation highlights began following the pointer, with visible keyboard focus and no permanently highlighted shortcut.

</details>

### 2026-12-13 · GitHub repository and bilingual documentation

- The initial repository included the application, web interface, documentation and tests.
- Chinese and English guides added a six-minute walkthrough with English subtitles and chapter timestamps.
- Both guides added a feature overview and a chronological history of the project.
- Embedded the full walkthrough in both READMEs and kept the original MP4 available for download.
