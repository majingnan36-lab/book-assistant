import os
from dataclasses import dataclass, field, replace

import httpx

from backend.books.remoteocr import KIE_URL, RESULT_URL, SUBMIT_URL, OCRError, RemoteOCR, BackupOCR


OCR_SERVICES = {
    "primary": {
        "label": "Primary OCR", "role": "主识别",
        "purpose": "解析扫描页正文与版面，提交后主动查询结果。",
        "endpoints": [
            {"label": "提交解析", "method": "POST", "url": SUBMIT_URL},
            {"label": "查询结果", "method": "GET", "url": RESULT_URL},
        ],
    },
    "backup": {
        "label": "Backup OCR", "role": "备用识别",
        "purpose": "主接口不可用或未识别出正文时，提取页面原文和明确标注的书目信息。",
        "endpoints": [{"label": "提取关键信息", "method": "POST", "url": KIE_URL}],
    },
}


@dataclass(frozen=True)
class OCRCredential:
    value: str = field(repr=False, default="")
    source: str | None = None


def default_connection(name):
    endpoints = OCR_SERVICES[name]["endpoints"]
    return {"url": endpoints[0]["url"], "result_url": endpoints[1]["url"] if len(endpoints) > 1 else None,
            "enabled": True, "key_mode": "auto"}


def endpoint_origin(value):
    url = httpx.URL(value)
    return url.scheme, url.netloc


@dataclass(frozen=True)
class OCRSettings:
    primary: OCRCredential
    backup: OCRCredential
    local_only: bool
    connections: dict
    saved: frozenset

    def credential(self, name):
        return self.primary if name == "primary" else self.backup

    def enabled(self, name):
        connection = self.connections[name]
        return (connection["url"] not in (SUBMIT_URL, KIE_URL) and connection.get("result_url") != RESULT_URL
                and not self.local_only and connection["enabled"] and bool(self.credential(name).value))

    def provider(self, name, client, *, cancelled=None, poll_timeout=75):
        connection = self.connections[name]
        if connection["url"] in (SUBMIT_URL, KIE_URL) or connection.get("result_url") == RESULT_URL:
            raise OCRError("请先配置 OCR 服务地址。")
        key = self.credential(name).value
        if name == "primary":
            return RemoteOCR(client, key, cancelled=cancelled, poll_timeout=poll_timeout,
                           url=connection["url"], result_url=connection["result_url"])
        return BackupOCR(client, key, cancelled=cancelled, url=connection["url"])

    def public(self):
        return {
            "local_only": self.local_only,
            "services": [
                {"id": name, "provider": "远程服务", **OCR_SERVICES[name],
                 "connection": self.connections[name],
                 "endpoints": [
                     {**endpoint, "url": self.connections[name]["url" if endpoint["method"] == "POST" else "result_url"]}
                     for endpoint in OCR_SERVICES[name]["endpoints"]
                 ],
                 "key_source": credential.source, "has_saved_key": name in self.saved,
                 "configured": bool(credential.value), "enabled": self.enabled(name)}
                for name, credential in (("primary", self.primary), ("backup", self.backup))
            ],
        }


def resolve_ocr_settings(saved=None, connections=None):
    saved = saved or {}
    connections = connections or {name: default_connection(name) for name in OCR_SERVICES}

    def resolve(name, *variables):
        mode = connections[name]["key_mode"]
        if mode == "saved" or (mode == "auto" and name in saved):
            return OCRCredential(saved[name], "saved") if name in saved else OCRCredential()
        if mode == "primary":
            return OCRCredential()
        for variable in variables:
            if key := os.environ.get(variable, "").strip():
                return OCRCredential(key, variable)
        return OCRCredential()

    primary = resolve("primary", "READER_OCR_API_KEY")
    backup = resolve("backup", "READER_OCR_BACKUP_API_KEY")
    if (not backup.value and primary.value and connections["backup"]["key_mode"] in {"auto", "primary"}
            and endpoint_origin(connections["primary"]["url"]) == endpoint_origin(connections["backup"]["url"])):
        backup = replace(primary, source="primary")
    return OCRSettings(primary, backup, os.environ.get("BOOK_OCR_MODE", "").strip().lower() == "local",
                       connections, frozenset(saved))
