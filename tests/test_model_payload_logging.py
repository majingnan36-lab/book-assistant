import json
import unittest

import httpx

from backend.reading.model_client import ModelStreamError, stream_completion
from backend.reading.model_settings import ModelProfile, PRESETS


class ModelPayloadLoggingTest(unittest.IsolatedAsyncioTestCase):
    async def test_request_and_response_log_full_content_and_redact_key(self):
        key = 'fixture-"key-with-quotes'
        profile = ModelProfile(id="fixture", provider="default_chat", api_key=key, **PRESETS["default_chat"])
        long_text = "需保留的段落" * 100
        context = {"question": "本轮问题", "history": [{"content": "上一轮内容"}],
                   "passages": [{"text": long_text + "\n" + key}]}
        reply = long_text + "\n模型返回内容 " + key
        delta = json.dumps({"choices": [{"delta": {"content": reply}}]}, ensure_ascii=False)
        posted = []

        def handle(request):
            posted.append(json.loads(request.content))
            return httpx.Response(200, text=f"data: {delta}\n\n" + ("data: [DONE]\n\n" if len(posted) == 1 else ""))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with self.assertLogs("book_assistant.io", level="INFO") as captured:
                async for _ in stream_completion(client, profile, "系统提示词", context, [], attempt=1):
                    pass
                with self.assertRaises(ModelStreamError):
                    async for _ in stream_completion(client, profile, "系统提示词", context, [], attempt=2):
                        pass

        self.assertEqual(json.loads(posted[0]["messages"][1]["content"]), context)
        requests = [json.loads(line.split(" data=", 1)[1]) for line in captured.output if "io.request " in line]
        responses = [json.loads(line.split(" data=", 1)[1]) for line in captured.output if "io.response " in line]
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]["payload"]["messages"][0]["content"], "系统提示词")
        user_message = json.loads(requests[0]["payload"]["messages"][1]["content"])
        self.assertEqual(user_message["history"], context["history"])
        self.assertEqual(user_message["passages"][0]["text"], long_text + "\n[已隐藏]")
        self.assertEqual([row["reply"] for row in responses], [reply.replace(key, "[已隐藏]")] * 2)
        self.assertEqual(responses[1]["reason"], "incomplete_model_stream")
        self.assertNotIn("fixture-", "\n".join(captured.output))
