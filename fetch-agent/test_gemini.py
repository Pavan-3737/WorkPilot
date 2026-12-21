"""Offline tests for Gemini selection and OpenAI-compatible requests."""

from __future__ import annotations

import json
import os
import unittest
import urllib.error
from unittest.mock import patch

import llm_client


class GeminiClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = patch.dict(
            os.environ,
            {
                "LLM_PROVIDER": "gemini",
                "GEMINI_API_KEY": "test-gemini-key",
                "GEMINI_MODEL_ID": "gemini-test-model",
                "NEBIUS_API_KEY": "test-nebius-key",
                "NEBIUS_MODEL_ID": "nebius-test-model",
                "OPENAI_API_KEY": "test-openai-key",
                "OPENAI_MODEL": "gpt-test-model",
            },
            clear=True,
        )
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()

    @staticmethod
    def _response(payload: dict):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        return Response()

    def test_gemini_success_uses_compatible_endpoint(self) -> None:
        mock_response = self._response(
            {
                "model": "gemini-test-model",
                "choices": [{"message": {"content": '{"service":"plumbing"}'}}],
            }
        )
        with patch("llm_client.urllib.request.urlopen", return_value=mock_response) as urlopen:
            result = llm_client.complete_sync("leaking sink")

        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        self.assertEqual(request.get_header("Authorization"), "Bearer test-gemini-key")
        sent = json.loads(request.data.decode("utf-8"))
        self.assertEqual(sent["model"], "gemini-test-model")
        self.assertEqual(sent["messages"][-1], {"role": "user", "content": "leaking sink"})
        self.assertEqual(sent["reasoning_effort"], "low")
        self.assertEqual(sent["max_tokens"], 120)
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["text"], '{"service":"plumbing"}')

    def test_missing_gemini_key_does_not_fall_back_or_make_request(self) -> None:
        os.environ["GEMINI_API_KEY"] = ""
        with patch("llm_client.urllib.request.urlopen") as urlopen:
            result = llm_client.complete_sync("leaking sink")

        urlopen.assert_not_called()
        self.assertEqual(result["provider"], "gemini")
        self.assertIn("GEMINI_API_KEY is missing", result["text"])
        self.assertIn("No other provider was used", result["text"])

    def test_api_error_is_reported_without_provider_fallback(self) -> None:
        error = urllib.error.HTTPError(
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            503,
            "unavailable",
            hdrs=None,
            fp=None,
        )
        with patch("llm_client.urllib.request.urlopen", side_effect=error) as urlopen:
            with self.assertRaisesRegex(RuntimeError, r"LLM HTTP 503 \(gemini\)"):
                llm_client.complete_sync("leaking sink")

        self.assertEqual(urlopen.call_count, 1)

    def test_explicit_gemini_selection_wins_over_other_configured_keys(self) -> None:
        config = llm_client.resolve_llm_config()
        self.assertEqual(config["provider"], "gemini")
        self.assertEqual(config["api_key"], "test-gemini-key")
        self.assertEqual(config["model_id"], "gemini-test-model")


if __name__ == "__main__":
    unittest.main(verbosity=2)
