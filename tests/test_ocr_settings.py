import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from backend.app import app
from backend.books.remoteocr import KIE_URL, RESULT_URL, SUBMIT_URL
from backend.reading.model_settings import ModelSettings


class OCRSettingsTest(unittest.IsolatedAsyncioTestCase):
    async def test_ocr_catalog_and_overrides(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {
            "READER_API_KEY": "fixture-general", "READER_OCR_API_KEY": "fixture-primary",
            "READER_OCR_BACKUP_API_KEY": "", "BOOK_OCR_MODE": "",
        }):
            path = Path(folder) / "settings.sqlite3"
            store = app.state.models = ModelSettings(path)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                library = await client.get("/api/model-settings")
                main, backup = library.json()["ocr"]["services"]
                self.assertEqual([endpoint["url"] for endpoint in main["endpoints"]], [SUBMIT_URL, RESULT_URL])
                self.assertEqual(backup["endpoints"][0]["url"], KIE_URL)
                self.assertEqual([main["key_source"], backup["key_source"]], ["READER_OCR_API_KEY", "primary"])
                self.assertNotIn("fixture-", library.text)

                url = "/api/model-settings/ocr/primary/credential"
                headers = {"X-Book-Settings": "model"}
                payload = {"api_key": "fixture-saved"}
                self.assertEqual((await client.put(url, json=payload)).status_code, 403)
                response = await client.put(url, json=payload, headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn("fixture-", response.text)
                self.assertEqual(response.json()["services"][0]["key_source"], "saved")
                live = ModelSettings(path).ocr_settings()
                self.assertEqual((live.primary.value, live.backup.value), ("fixture-saved", "fixture-saved"))

                with patch.dict(os.environ, {"READER_OCR_BACKUP_API_KEY": "fixture-backup", "BOOK_OCR_MODE": "local"}):
                    self.assertEqual(store.ocr_settings().backup.value, "fixture-backup")
                    local = (await client.get("/api/model-settings")).json()["ocr"]
                    self.assertTrue(local["local_only"])
                    self.assertTrue(all(item["configured"] and not item["enabled"] for item in local["services"]))
                    saved = await client.put("/api/model-settings/ocr/backup/credential",
                                             json={"api_key": "fixture-saved-backup"}, headers=headers)
                    self.assertEqual(saved.status_code, 200)
                    self.assertEqual(store.ocr_settings().backup.value, "fixture-saved-backup")

                bad = await client.put(url, json={"api_key": "fixture-invalid key"}, headers=headers)
                self.assertEqual(bad.status_code, 422)
                self.assertNotIn("fixture-", bad.text)
                restored = await client.put(url, json={"api_key": None}, headers=headers)
                self.assertEqual(restored.json()["services"][0]["key_source"], "READER_OCR_API_KEY")
                self.assertEqual(store.ocr_settings().primary.value, "fixture-primary")

    async def test_saved_endpoints_and_real_ocr_protocol_probe(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"BOOK_OCR_MODE": "", "READER_API_KEY": "fixture-env"}):
            store = app.state.models = ModelSettings(Path(folder) / "settings.sqlite3")
            headers = {"X-Book-Settings": "model"}
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
                base = "/api/model-settings/ocr"
                primary = {"url": "https://ocr.example.test/parse", "result_url": "https://ocr.example.test/result",
                           "enabled": False, "key_mode": "saved", "api_key": "fixture-new-parse"}
                backup = {"url": "https://ocr.example.test/kie", "enabled": True, "key_mode": "saved", "api_key": "fixture-new-kie"}
                rejected = await client.put(f"{base}/primary", headers=headers,
                                            json={**primary, "result_url": "https://other.example.test/result"})
                self.assertEqual(rejected.status_code, 422)
                for name, profile in (("primary", primary), ("backup", backup)):
                    saved = await client.put(f"{base}/{name}", headers=headers, json=profile)
                    self.assertEqual(saved.status_code, 200, saved.text)
                    self.assertNotIn("fixture-", saved.text)
                settings = store.ocr_settings()
                self.assertFalse(settings.enabled("primary"))
                self.assertTrue(settings.enabled("backup"))
                self.assertEqual(settings.public()["services"][0]["endpoints"][0]["url"], primary["url"])

                seen = []

                def respond(request):
                    path = request.url.path
                    seen.append((request.method, path))
                    expected = "fixture-new-kie" if path == "/kie" else "fixture-new-parse"
                    self.assertEqual(request.headers["authorization"], f"Bearer {expected}")
                    if request.method == "POST":
                        self.assertTrue(json.loads(request.content)["image"])
                    if path == "/parse":
                        return httpx.Response(200, json={"code": 10000, "requestId": "fixture-task"})
                    if path == "/result":
                        self.assertEqual(request.url.params["requestId"], "fixture-task")
                        words = [{"pages": [{"page_id": 0, "content": [{"type": "text", "text": "Book OCR 12345"}]}]}]
                    else:
                        words = {"页面完整原文": "Book OCR 12345"}
                    return httpx.Response(200, json={"code": 10000, "flag": 1, "data": {"words_result": words}})

                sync_client = httpx.Client
                with patch("backend.api.models.httpx.Client",
                           side_effect=lambda **kwargs: sync_client(transport=httpx.MockTransport(respond), **kwargs)):
                    for name in ("primary", "backup"):
                        result = await client.post(f"{base}/{name}/test", headers=headers)
                        self.assertEqual(result.status_code, 200, result.text)
                        self.assertIn("12345", result.json()["answer"])
                self.assertEqual(seen, [("POST", "/parse"), ("GET", "/result"), ("POST", "/kie")])
