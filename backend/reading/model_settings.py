import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator
from typing_extensions import Annotated

from backend.books.ocr_settings import OCR_SERVICES, default_connection, endpoint_origin, resolve_ocr_settings
from backend.reading.model_secrets import protect, reveal


DEFAULT_ID = "default_chat"
READER_BASE = "https://api.openai.com/v1"
READER_MODEL = "gpt-4o-mini"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
PRESETS = {
    "default_chat": {"label": "默认模型", "base_url": READER_BASE, "model": READER_MODEL,
             "token_field": "max_completion_tokens", "include_usage": True, "json_mode": True, "token_limit": 10000},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "",
               "token_field": "max_completion_tokens", "include_usage": True, "json_mode": False, "token_limit": 8192},
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "",
                 "token_field": "max_tokens", "include_usage": True, "json_mode": False, "token_limit": 8192},
    "qwen": {"label": "阿里云百炼", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "",
             "token_field": "max_tokens", "include_usage": True, "json_mode": False, "token_limit": 8192},
    "ollama": {"label": "Ollama", "base_url": "http://127.0.0.1:11434/v1", "model": "",
               "token_field": "max_tokens", "include_usage": False, "json_mode": False, "token_limit": 8192},
    "compatible": {"label": "自定义兼容接口", "base_url": "", "model": "",
                   "token_field": "max_tokens", "include_usage": False, "json_mode": False, "token_limit": 8192},
}

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def validate_api_key(value):
    if value and any(not 33 <= ord(char) <= 126 for char in value.get_secret_value().strip()):
        raise ValueError("密钥包含不支持的字符")
    return value


class OCRCredentialInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr | None = Field(max_length=4096)

    @field_validator("api_key")
    @classmethod
    def check_api_key(cls, value):
        if value is not None and not value.get_secret_value().strip():
            raise ValueError("请输入 API 密钥")
        return validate_api_key(value)


class OCRConnectionInput(OCRCredentialInput):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    result_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)] | None = None
    enabled: bool
    key_mode: Literal["auto", "environment", "saved", "primary"]

    @field_validator("url", "result_url")
    @classmethod
    def check_url(cls, value):
        if value is None:
            return None
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError("请输入有效的 OCR 接口地址。") from None
        if (not url.host or url.userinfo or url.query or url.fragment or "\\" in value
                or (url.scheme != "https" and not (url.scheme == "http" and url.host in LOCAL_HOSTS))):
            raise ValueError("请填写 HTTPS 地址。本机接口可用 HTTP，地址中请勿包含账号、查询参数或片段。")
        return str(url)


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["default_chat", "openai", "deepseek", "qwen", "ollama", "compatible"]
    label: ShortText
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    model: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:/@-]{0,159}$")]
    token_field: Literal["max_tokens", "max_completion_tokens", "default"]
    token_limit: int = Field(ge=256, le=131072)
    include_usage: bool
    json_mode: bool
    api_key: SecretStr | None = Field(default=None, max_length=4096)

    @field_validator("base_url")
    @classmethod
    def check_base_url(cls, value):
        try:
            url = httpx.URL(value)
        except httpx.InvalidURL:
            raise ValueError("请输入有效的接口地址") from None
        localhost = url.host in LOCAL_HOSTS
        if (not url.host or url.userinfo or url.query or url.fragment or "\\" in value
                or url.scheme not in {"https", "http"} or (url.scheme == "http" and not localhost)):
            raise ValueError("使用 HTTPS 接口地址。本机服务允许 HTTP，地址中不要包含账号、查询参数或片段。")
        return str(url).rstrip("/").removesuffix("/chat/completions").rstrip("/")

    @field_validator("api_key")
    @classmethod
    def check_api_key(cls, value):
        return validate_api_key(value)


@dataclass(frozen=True)
class ModelProfile:
    id: str
    provider: str
    label: str
    base_url: str
    model: str
    token_field: str
    token_limit: int
    include_usage: bool
    json_mode: bool
    api_key: str = field(repr=False, default="")
    uses_environment_key: bool = False
    tested_at: str | None = None
    revision: str | None = None

    @property
    def local(self):
        return httpx.URL(self.base_url).host in LOCAL_HOSTS

    @property
    def local_qwen3(self):
        family = self.model.split(":", 1)[0].rsplit("/", 1)[-1].lower()
        return self.local and self.provider == "ollama" and family == "qwen3"

    @property
    def configured(self):
        return bool(self.api_key) or self.local

    @property
    def endpoint(self):
        return f"{self.base_url}/chat/completions"

    def public(self):
        return {key: value for key, value in vars(self).items() if key not in {"api_key", "revision"}} | {
            "configured": self.configured, "has_key": bool(self.api_key),
        }


class ModelSettings:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            path.touch(mode=0o600, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY, config TEXT NOT NULL, secret BLOB,
                    revision TEXT NOT NULL, tested_at TEXT
                );
                CREATE TABLE IF NOT EXISTS selection (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1), profile_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS default_verification (
                    model TEXT PRIMARY KEY, tested_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ocr_credentials (
                    service TEXT PRIMARY KEY, secret BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS ocr_connections (
                    service TEXT PRIMARY KEY, config TEXT NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _profile(row):
        if row:
            settings = json.loads(row["config"])
            profile_id, revision, tested_at = row["id"], row["revision"], row["tested_at"]
            key = reveal(row["secret"]) if row["secret"] else ""
        else:
            settings = {"provider": "default_chat", **PRESETS["default_chat"], "model": os.getenv("READER_MODEL", "").strip() or READER_MODEL}
            profile_id, revision, tested_at, key = DEFAULT_ID, None, None, ""
        inherited = False
        if not key and settings["provider"] == "default_chat" and settings["base_url"] == READER_BASE:
            key = os.getenv("READER_API_KEY", "").strip()
            inherited = bool(key)
        return ModelProfile(profile_id, **settings, api_key=key, uses_environment_key=inherited,
                            tested_at=tested_at, revision=revision)

    @staticmethod
    def _get(db, profile_id):
        row = db.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
        if row is None and profile_id != DEFAULT_ID:
            raise LookupError(profile_id)
        profile = ModelSettings._profile(row)
        if row is None:
            test = db.execute("SELECT tested_at FROM default_verification WHERE model = ?", (profile.model,)).fetchone()
            if test:
                profile = replace(profile, tested_at=test["tested_at"])
        return profile

    def get(self, profile_id):
        with self.connect() as db:
            return self._get(db, profile_id)

    @staticmethod
    def _selected(db):
        row = db.execute("SELECT profile_id FROM selection WHERE singleton = 1").fetchone()
        return row["profile_id"] if row else DEFAULT_ID

    def active(self):
        with self.connect() as db:
            return self._get(db, self._selected(db))

    def _profiles(self, db):
        rows = db.execute("SELECT * FROM profiles ORDER BY rowid").fetchall()
        profiles = {row["id"]: self._profile(row) for row in rows}
        default = profiles.pop(DEFAULT_ID, None) or self._get(db, DEFAULT_ID)
        return [default, *profiles.values()]

    def listing(self):
        with self.connect() as db:
            return {"active_id": self._selected(db), "profiles": [p.public() for p in self._profiles(db)]}

    def ocr_settings(self):
        with self.connect() as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT service, secret FROM ocr_credentials").fetchall()
            connections = self._ocr_connections(db)
        return resolve_ocr_settings({row["service"]: reveal(row["secret"]) for row in rows}, connections)

    @staticmethod
    def _ocr_connections(db):
        values = {name: default_connection(name) for name in OCR_SERVICES}
        values.update((row["service"], json.loads(row["config"])) for row in db.execute("SELECT * FROM ocr_connections"))
        return values

    def save_ocr_connection(self, service, profile):
        config = profile.model_dump(exclude={"api_key"})
        if service == "primary" and (not profile.result_url or profile.key_mode == "primary"):
            raise ValueError("请填写主接口的查询地址，并为它选择独立的密钥来源。")
        if service == "backup" and profile.result_url:
            raise ValueError("备用 OCR 只需要一个请求地址。")
        if profile.result_url and endpoint_origin(profile.url) != endpoint_origin(profile.result_url):
            raise ValueError("提交地址和结果查询地址必须位于同一服务。")
        custom = endpoint_origin(profile.url) != endpoint_origin(default_connection(service)["url"])
        if custom and profile.key_mode != "saved":
            raise ValueError("自定义服务地址需要使用单独保存的 OCR 密钥。")
        if profile.api_key is not None and profile.key_mode != "saved":
            raise ValueError("请选择「使用本页保存的密钥」后再输入密钥。")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = self._ocr_connections(db)[service]
            same_service = endpoint_origin(previous["url"]) == endpoint_origin(profile.url)
            has_key = same_service and db.execute("SELECT 1 FROM ocr_credentials WHERE service = ?", (service,)).fetchone()
            if profile.key_mode == "saved" and not has_key and profile.api_key is None:
                raise ValueError("请填写此服务的 OCR API 密钥。")
            if profile.api_key is not None:
                secret = protect(profile.api_key.get_secret_value().strip())
                db.execute("INSERT OR REPLACE INTO ocr_credentials VALUES (?, ?)", (service, secret))
            elif not same_service:
                db.execute("DELETE FROM ocr_credentials WHERE service = ?", (service,))
            db.execute("INSERT OR REPLACE INTO ocr_connections VALUES (?, ?)", (service, json.dumps(config)))

    def save_ocr_credential(self, service, api_key):
        if service not in OCR_SERVICES:
            raise LookupError(service)
        with self.connect() as db:
            if api_key is None:
                db.execute("DELETE FROM ocr_credentials WHERE service = ?", (service,))
            else:
                secret = protect(api_key.get_secret_value().strip())
                db.execute("INSERT OR REPLACE INTO ocr_credentials VALUES (?, ?)", (service, secret))

    def candidates(self):
        with self.connect() as db:
            active_id = self._selected(db)
            profiles = self._profiles(db)
        ordered = sorted(profiles, key=lambda profile: (profile.id != active_id, profile.tested_at is None))
        candidates = {}
        for profile in ordered:
            if profile.configured:
                candidates.setdefault((profile.endpoint, profile.model, profile.api_key), profile)
        return list(candidates.values())

    def save(self, input_profile, profile_id=None):
        settings = input_profile.model_dump(exclude={"api_key"})
        profile_id = profile_id or uuid4().hex
        supplied = input_profile.api_key.get_secret_value().strip() if input_profile.api_key else ""
        if profile_id == DEFAULT_ID and settings["provider"] != "default_chat":
            raise ValueError("内置默认模型配置的服务商固定，可另建其他服务商的配置。")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone()
            old = self._profile(row) if row or profile_id == DEFAULT_ID else None
            same_endpoint = old and old.base_url == settings["base_url"] and old.provider == settings["provider"]
            secret = protect(supplied) if supplied else row["secret"] if row and same_endpoint else None
            revision = uuid4().hex
            db.execute("""
                INSERT INTO profiles (id, config, secret, revision) VALUES (?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET config=excluded.config, secret=excluded.secret,
                    revision=excluded.revision, tested_at=NULL
            """, (profile_id, json.dumps(settings, ensure_ascii=False), secret, revision))
            return self._get(db, profile_id)

    def select(self, profile_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            profile = self._get(db, profile_id)
            if not profile.configured:
                raise ValueError("请先填写并保存 API 密钥。")
            db.execute("INSERT OR REPLACE INTO selection VALUES (1, ?)", (profile_id,))
            return profile

    def mark_tested(self, profile):
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.connect() as db:
            if profile.revision is None:
                changed = db.execute("""
                    INSERT OR REPLACE INTO default_verification (model, tested_at)
                    SELECT ?, ? WHERE NOT EXISTS (SELECT 1 FROM profiles WHERE id = ?)
                """, (profile.model, stamp, profile.id))
            else:
                changed = db.execute("UPDATE profiles SET tested_at = ? WHERE id = ? AND revision = ?",
                                     (stamp, profile.id, profile.revision))
            return stamp if changed.rowcount else None
