"""Small searchable round index, with compressed traces loaded only on demand."""
import json
import sqlite3
import zlib
from contextlib import closing
from itertools import groupby
from time import time_ns


def legacy_exchanges(paths):
    """Recover only the already-redacted model body, never request headers or raw log lines."""
    from backend.observability.model_calls import LINE, PREFIXES
    from backend.observability.diagnostics import redact_log_text

    exchanges = {}
    for path in paths:
        try:
            with path.open(encoding="utf8", errors="replace") as stream:
                for line in stream:
                    if "name=model.chat data=" not in line or not (match := LINE.match(line)):
                        continue
                    trace, span, request, message = match.groups()
                    if not message.startswith(PREFIXES[:2]):
                        continue
                    try:
                        fields = json.loads(message.split(" data=", 1)[1])
                        entry = exchanges.setdefault((trace, span, request), {})
                        if message.startswith(PREFIXES[1]):
                            if isinstance(fields.get("reply"), str):
                                name = "partial_reply" if fields.get("span_status") != "ok" else "output"
                                reply = redact_log_text(fields["reply"])
                                entry[name] = {"reply": reply} if name == "output" else reply
                            continue
                        payload = fields["payload"]
                        payload = {k: payload[k] for k in ("model", "stream", "stream_options", "max_tokens",
                                   "max_completion_tokens", "response_format", "chat_template_kwargs",
                                   "reasoning_effort") if k in payload}
                        payload["messages"] = [{"role": m["role"], "content": redact_log_text(m["content"])}
                                               for m in fields["payload"]["messages"]]
                        content = payload["messages"][-1]["content"]
                        context = {"question": content} if fields.get("business") == "model_test" else json.loads(content)
                        entry["input"] = dict(model=fields["model"], provider=fields.get("provider"),
                                              payload=payload, question=context.get("question", ""),
                                              passage_ids=fields.get("passage_ids", []),
                                              evidence_chars=fields.get("evidence_chars"), pdf_pages={})
                        entry["book_title"] = context.get("book_title")
                    except (KeyError, IndexError, ValueError, TypeError, AttributeError):
                        continue
        except OSError:
            continue
    return exchanges


def summary(spans):
    root, *children = spans
    context = root.get("input") or {}
    calls = [s for s in children if s["name"] == "model.chat"]
    tokens = [s["attributes"].get(k) for s in calls for k in ("prompt_tokens", "completion_tokens")]
    models = dict.fromkeys(s["input"]["model"] for s in calls if s.get("input"))
    status = root["status"]
    if status == "ok" and any(s["attributes"].get("partial") or
                              (s["name"] == "roundtable.agent" and s["status"] == "error") for s in children):
        status = "partial"
    return dict(id=root["request_id"], session=root["session"], business=root["business"],
                trace=root["trace_id"], started=root["start_unix_ms"], duration=root["duration_ms"],
                status=status, question=context.get("question", ""), books=" · ".join(context.get("titles", [])),
                models=" · ".join(models), calls=len(calls), tokens=sum(t for t in tokens if t is not None),
                missing=sum(t is None for t in tokens), legacy=bool(root.get("legacy")))


COLUMNS = """id TEXT PRIMARY KEY, session TEXT, business TEXT, trace TEXT, started INTEGER,
             duration INTEGER, status TEXT, question TEXT, books TEXT, models TEXT,
             calls INTEGER, tokens INTEGER, missing INTEGER, legacy INTEGER"""
INSERT = """INSERT OR IGNORE INTO rounds VALUES (:id,:session,:business,:trace,:started,:duration,
             :status,:question,:books,:models,:calls,:tokens,:missing,:legacy)"""


class SessionArchive:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(f"""
                CREATE TABLE IF NOT EXISTS rounds ({COLUMNS});
                CREATE INDEX IF NOT EXISTS rounds_started ON rounds(started DESC);
                CREATE INDEX IF NOT EXISTS rounds_session ON rounds(session,started);
                CREATE TABLE IF NOT EXISTS traces (id TEXT PRIMARY KEY, data BLOB NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=4)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _write(db, record):
        item = summary(record["spans"])
        if db.execute(INSERT, item).rowcount:
            data = zlib.compress(json.dumps(record, ensure_ascii=False).encode(), level=3)
            db.execute("INSERT INTO traces VALUES (?,?)", (item["id"], data))

    def save(self, record):
        with closing(self.connect()) as db, db:
            self._write(db, record)

    def snapshot(self, request_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT data FROM traces WHERE id=?", (request_id,)).fetchone()
            return json.loads(zlib.decompress(row[0])) if row else None

    def import_metrics(self, stats, paths=()):
        """Old metrics have no session key or question. Group only by actual request and trace."""
        with closing(stats.connect()) as source, closing(self.connect()) as db, db:
            if db.execute("PRAGMA user_version").fetchone()[0]:
                return
            exchanges = legacy_exchanges(paths)
            rows = source.execute("""SELECT trace_id, json_extract(payload,'$.request_id'), payload
                                     FROM model_calls ORDER BY 1, 2, started_ms""")
            for (trace, request), batch in groupby(rows, lambda r: r[:2]):
                calls = [json.loads(row[2]) for row in batch]
                key = request if request and request != "-" else "legacy-" + trace
                start = calls[0]["started_ms"]
                end = max(c["started_ms"] + (c.get("duration_ms") or 0) for c in calls)
                root = dict(request_id=key, trace_id=trace, span_id="legacy", parent_span_id=None, legacy=True,
                            session=key, business=calls[0]["business"], kind="server", name="legacy.request",
                            start_unix_ms=start, end_unix_ms=end, duration_ms=end-start, status="unknown", attributes={})
                spans = [root]
                titles = {}
                question = ""
                for c in calls:
                    duration = c.get("duration_ms")
                    spans.append(dict(trace_id=trace, span_id=c["span_id"], parent_span_id="legacy",
                                      kind="client", name="model.chat", status=c["status"], attributes=c,
                                      input={"model": c["model"]}, start_unix_ms=c["started_ms"],
                                      duration_ms=duration, end_unix_ms=c["started_ms"] + (duration or 0)))
                    extra = exchanges.get((trace, c["span_id"], request), {})
                    for field in ("input", "output", "partial_reply"):
                        if field in extra:
                            spans[-1][field] = extra[field]
                    question = question or spans[-1]["input"].get("question", "")
                    if extra.get("book_title"):
                        titles[extra["book_title"]] = None
                root["input"] = {"question": question, "titles": list(titles)}
                self._write(db, dict(request_id=key, trace_id=trace, root_span_id="legacy", status="unknown",
                                     server_time_ms=end, spans=spans))
            db.execute("PRAGMA user_version=1")

    def browse(self, live, *, business="", status="", q="", page=1, session=""):
        with closing(self.connect()) as db:
            db.execute(f"CREATE TEMP TABLE recent ({COLUMNS})")
            db.executemany(INSERT.replace("INTO rounds", "INTO recent"), live)
            db.execute("""CREATE TEMP VIEW all_rounds AS SELECT * FROM recent UNION ALL
                          SELECT * FROM rounds WHERE id NOT IN (SELECT id FROM recent)""")
            if session:
                rows = db.execute("SELECT id, question FROM all_rounds WHERE session=? ORDER BY started,id", (session,))
                return {"turns": [dict(row) for row in rows]}
            where = " WHERE 1=1"
            args = []
            for key, value in (("business", business), ("status", status)):
                if value:
                    where += f" AND {key}=?"
                    args.append(value)
            if q.strip():
                where += " AND instr(lower(question||' '||books||' '||models||' '||id||' '||trace),lower(?))"
                args.append(q.strip())
            counts = db.execute("""SELECT count(*) total, count(DISTINCT session) sessions,
                                   coalesce(sum(calls),0) calls, coalesce(sum(tokens),0) tokens,
                                   coalesce(sum(missing),0) missing, count(*) FILTER(WHERE status='running') running
                                   FROM all_rounds""" + where, args).fetchone()
            size = 15
            now = time_ns() // 1_000_000
            start = (now // 3600000 - 23) * 3600000
            hourly = [0] * 24
            for hour, count in db.execute("SELECT started/3600000,count(*) FROM all_rounds" + where +
                                          " AND started BETWEEN ? AND ? GROUP BY 1", (*args, start, now)):
                hourly[hour - start // 3600000] = count
            rows = db.execute("SELECT * FROM all_rounds" + where + " ORDER BY started DESC,id DESC LIMIT ? OFFSET ?",
                              (*args, size, (page-1)*size))
            return {**dict(counts), "items": [dict(row) for row in rows], "page_size": size,
                    "hourly": hourly, "server_time_ms": now}

