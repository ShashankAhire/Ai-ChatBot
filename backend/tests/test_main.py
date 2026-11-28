import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import main
from main import MAX_HISTORY_CHARS, MAX_HISTORY_MESSAGES, ChatMessage, build_messages


class BuildMessagesTests(unittest.TestCase):
    def test_adds_system_prompt_and_keeps_the_most_recent_turns(self) -> None:
        # Older turns should be dropped when the message-count limit is reached.
        history = [
            ChatMessage(role="user", content=f"Question {number}")
            for number in range(MAX_HISTORY_MESSAGES + 2)
        ]

        messages = build_messages(history)

        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(len(messages), MAX_HISTORY_MESSAGES + 1)
        self.assertEqual(messages[1]["content"], "Question 2")
        self.assertEqual(messages[-1]["content"], f"Question {MAX_HISTORY_MESSAGES + 1}")

    def test_keeps_history_under_the_character_limit(self) -> None:
        # Keep the newest complete messages that fit the character budget.
        history = [
            ChatMessage(role="user", content="a" * 1000),
            ChatMessage(role="assistant", content="b" * 1000),
            ChatMessage(role="user", content="c" * 1000),
        ]

        messages = build_messages(history)

        self.assertEqual(
            sum(len(message["content"]) for message in messages[1:]),
            MAX_HISTORY_CHARS,
        )
        self.assertEqual(messages[1]["content"], "b" * 1000)


class ChatEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(main.app)

    def test_health_reports_configured_bot_and_model(self) -> None:
        # The browser uses these values to show the deployment's active settings.
        response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["model"], main.MODEL_NAME)
        self.assertEqual(response.json()["bot_name"], main.BOT_NAME)

    @patch("main.client.chat.completions.create")
    def test_returns_reply_from_the_openai_compatible_model(
        self, create_completion: MagicMock
    ) -> None:
        # Mock Ollama so this endpoint test runs without a model server.
        create_completion.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=" Try this."))]
        )

        response = self.client.post(
            "/api/chat",
            json={"messages": [{"role": "user", "content": "Explain variables."}]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"reply": "Try this."})
        create_completion.assert_called_once()

    def test_rejects_whitespace_only_messages(self) -> None:
        # A message must contain text, not only spaces or line breaks.
        response = self.client.post(
            "/api/chat",
            json={"messages": [{"role": "user", "content": " \n  "}]},
        )

        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
