"""Groq provider tests with a mocked HTTP layer (no network, no key needed)."""
import io
import json
import unittest
import urllib.error
from unittest import mock

from rfp_agents import config, llm


def _resp(payload):
    r = mock.MagicMock()
    r.read.return_value = json.dumps(payload).encode()
    r.__enter__.return_value = r
    return r


OK = {"choices": [{"message": {"content": '{"title": "x", "left": []}'}}]}


class GroqTests(unittest.TestCase):
    def setUp(self):
        self.llm = llm.GroqLLM("lead", "groq-test")

    def test_request_shape_and_parse(self):
        with mock.patch.object(config, "GROQ_API_KEY", "k"), \
             mock.patch("urllib.request.urlopen", return_value=_resp(OK)) as u:
            self.assertEqual(self.llm.json("sys", "user"), {"title": "x", "left": []})
            req = u.call_args[0][0]
            body = json.loads(req.data)
            self.assertTrue(req.full_url.endswith("/chat/completions"))
            self.assertEqual(body["model"], "groq-test")
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertEqual(req.get_header("Authorization"), "Bearer k")
            self.assertNotIn("Python-urllib", req.get_header("User-agent"))

    def test_retries_on_rate_limit(self):
        err = urllib.error.HTTPError("u", 429, "rate", {"retry-after": "1"}, io.BytesIO(b"slow"))
        with mock.patch.object(config, "GROQ_API_KEY", "k"), mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen", side_effect=[err, _resp(OK)]):
            self.assertIn("title", self.llm.chat("s", "u"))

    def test_missing_key(self):
        with mock.patch.object(config, "GROQ_API_KEY", ""):
            with self.assertRaises(llm.LLMError):
                self.llm.chat("s", "u")

    def test_provider_selection(self):
        with mock.patch.object(config, "PROVIDER", "groq"), mock.patch.object(config, "GROQ_MODEL", "g"):
            self.assertIsInstance(llm.get_llm("research"), llm.GroqLLM)
            self.assertEqual(config.model_for("research"), "g")


if __name__ == "__main__":
    unittest.main()
