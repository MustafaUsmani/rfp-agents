"""Gemini provider tests with a mocked HTTP layer (no network, no key needed)."""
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


OK = {"candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}, {"text": '{"title": "x", "left": []}'}]}}]}


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.llm = llm.GeminiLLM("strategy", "gemini-test")

    def test_parses_json_and_skips_thought_parts(self):
        with mock.patch.object(config, "GEMINI_API_KEY", "k"), \
             mock.patch("urllib.request.urlopen", return_value=_resp(OK)) as u:
            self.assertEqual(self.llm.json("sys", "user"), {"title": "x", "left": []})
            req = u.call_args[0][0]
            self.assertIn("/models/gemini-test:generateContent", req.full_url)
            self.assertEqual(json.loads(req.data)["systemInstruction"]["parts"][0]["text"], "sys")

    def test_retries_on_rate_limit(self):
        err = urllib.error.HTTPError("u", 429, "rate", {}, io.BytesIO(b"slow down"))
        with mock.patch.object(config, "GEMINI_API_KEY", "k"), mock.patch("time.sleep"), \
             mock.patch("urllib.request.urlopen", side_effect=[err, _resp(OK)]):
            self.assertEqual(self.llm.chat("s", "u"), '{"title": "x", "left": []}')

    def test_daily_quota_fails_fast(self):
        body = b'{"error":{"code":429,"details":[{"violations":[{"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}}'
        err = urllib.error.HTTPError("u", 429, "quota", {}, io.BytesIO(body))
        with mock.patch.object(config, "GEMINI_API_KEY", "k"), mock.patch("time.sleep") as sleep,              mock.patch("urllib.request.urlopen", side_effect=[err]):
            with self.assertRaises(llm.LLMError):
                self.llm.chat("s", "u")
            sleep.assert_not_called()

    def test_missing_key_is_a_clear_error(self):
        with mock.patch.object(config, "GEMINI_API_KEY", ""):
            with self.assertRaises(llm.LLMError):
                self.llm.chat("s", "u")

    def test_provider_selects_gemini_model(self):
        with mock.patch.object(config, "PROVIDER", "gemini"), mock.patch.object(config, "GEMINI_MODEL", "g-model"):
            self.assertEqual(config.model_for("lead"), "g-model")
            self.assertIsInstance(llm.get_llm("lead"), llm.GeminiLLM)


if __name__ == "__main__":
    unittest.main()
