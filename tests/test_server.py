# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

import config
import conversations
import providers
import server

LOCAL = "http://127.0.0.1"


class ServerTestCase(unittest.TestCase):
    """A server whose data, settings and keys live in a temporary folder."""

    token = None

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.documents = os.path.join(self.root, "Reports")
        os.makedirs(self.documents)
        data = os.path.join(self.root, "data")
        for patcher in (
            patch.multiple(
                config,
                PROJECT_DIR=self.documents,
                CONVERSATIONS_PATH=os.path.join(data, "conversations.json"),
                CONVERSATION_NAMES_PATH=os.path.join(data, "conversation_names.json"),
                CONVERSATION_UPDATED_PATH=os.path.join(data, "conversation_updated.json"),
                SETTINGS_PATH=os.path.join(self.root, "settings.json"),
                USER_ENV_PATH=os.path.join(self.root, ".env"),
            ),
            patch.dict(os.environ, {}, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = TestClient(server.create_app(self.token), base_url=LOCAL)


class AccessTests(ServerTestCase):
    token = "launch-token"

    def test_refuses_requests_without_the_token(self):
        response = self.client.get("/api/conversations")

        self.assertEqual(response.status_code, 401)

    def test_accepts_the_token(self):
        response = self.client.get(
            "/api/conversations", headers={server.TOKEN_HEADER: "launch-token"}
        )

        self.assertEqual(response.status_code, 200)

    def test_refuses_other_host_names(self):
        # A web page that points its own domain at 127.0.0.1 (DNS rebinding)
        # sends its domain in the Host header.
        response = self.client.get(
            "/api/conversations",
            headers={server.TOKEN_HEADER: "launch-token", "host": "evil.example:8765"},
        )

        self.assertEqual(response.status_code, 403)

    def test_accepts_localhost_with_port(self):
        response = self.client.get(
            "/api/conversations",
            headers={server.TOKEN_HEADER: "launch-token", "host": "localhost:8765"},
        )

        self.assertEqual(response.status_code, 200)


class ConversationTests(ServerTestCase):
    def test_create_reuses_an_empty_conversation(self):
        first = self.client.post("/api/conversations").json()["id"]
        second = self.client.post("/api/conversations").json()["id"]

        self.assertEqual(first, second)

    def test_rename_and_clear_name(self):
        thread_id = self.client.post("/api/conversations").json()["id"]

        renamed = self.client.patch(f"/api/conversations/{thread_id}", json={"name": " Q3 "})
        cleared = self.client.patch(f"/api/conversations/{thread_id}", json={"name": ""})

        self.assertEqual(renamed.json()["title"], "Q3")
        self.assertEqual(cleared.json()["title"], conversations.UNTITLED)

    def test_delete(self):
        thread_id = self.client.post("/api/conversations").json()["id"]

        self.assertEqual(self.client.delete(f"/api/conversations/{thread_id}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/conversations/{thread_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/conversations/{thread_id}").status_code, 404)

    def test_list_is_newest_first_and_titled_by_first_question(self):
        conversations.set_messages("old", [{"role": "user", "content": "Older question"}])
        conversations.set_messages("new", [{"role": "user", "content": "x" * 50}])

        listed = self.client.get("/api/conversations").json()["conversations"]

        self.assertEqual([c["id"] for c in listed], ["new", "old"])
        self.assertEqual(listed[0]["title"], "x" * conversations.TITLE_LENGTH)

    def test_reads_history_saved_by_the_streamlit_app(self):
        os.makedirs(os.path.dirname(config.CONVERSATIONS_PATH))
        with open(config.CONVERSATIONS_PATH, "w", encoding="utf-8") as file:
            file.write('{"t1": [{"role": "user", "content": "Hi"}]}')

        response = self.client.get("/api/conversations/t1")

        self.assertEqual(response.json()["messages"], [{"role": "user", "content": "Hi"}])


class AskTests(ServerTestCase):
    def setUp(self):
        super().setUp()
        self.thread_id = self.client.post("/api/conversations").json()["id"]

    def ask(self, **body):
        return self.client.post(f"/api/conversations/{self.thread_id}/ask", json=body)

    def test_saves_question_and_answer(self):
        with patch.object(server, "_ask", return_value=("4.82M", ["q3.pdf"])) as ask:
            reply = self.ask(question="Q3 revenue?").json()

        self.assertEqual(reply, {"role": "assistant", "content": "4.82M", "sources": ["q3.pdf"]})
        self.assertEqual(
            conversations.get_messages(self.thread_id),
            [{"role": "user", "content": "Q3 revenue?"}, reply],
        )
        ask.assert_called_once_with(self.thread_id, "Q3 revenue?", None)

    def test_sends_saved_history_once_after_a_restart(self):
        conversations.set_messages(
            "saved",
            [
                {"role": "user", "content": "Earlier"},
                {"role": "assistant", "content": "Failed", "retry_question": "Earlier"},
            ],
        )
        with patch.object(server, "_ask", return_value=("ok", [])) as ask:
            self.client.post("/api/conversations/saved/ask", json={"question": "Next"})
            self.client.post("/api/conversations/saved/ask", json={"question": "Again"})

        # Failed answers are not sent to the model as history.
        self.assertEqual(ask.call_args_list[0].args[2], [{"role": "user", "content": "Earlier"}])
        self.assertIsNone(ask.call_args_list[1].args[2])

    def test_failure_is_saved_and_retry_replaces_it(self):
        with patch.object(server, "_ask", side_effect=RuntimeError("timed out")):
            failed = self.ask(question="Q3?").json()
        with patch.object(server, "_ask", return_value=("fine", [])) as ask:
            retried = self.ask(retry=True).json()

        self.assertEqual(failed["retry_question"], "Q3?")
        self.assertIn("timed out", failed["content"])
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[1], "Q3?")
        self.assertEqual(
            [m["content"] for m in conversations.get_messages(self.thread_id)],
            ["Q3?", "fine"],
        )
        self.assertEqual(retried["content"], "fine")

    def test_empty_question_is_refused(self):
        self.assertEqual(self.ask(question="  ").status_code, 422)

    def test_unknown_conversation(self):
        response = self.client.post("/api/conversations/nope/ask", json={"question": "Hi"})

        self.assertEqual(response.status_code, 404)


class SettingsTests(ServerTestCase):
    def test_secrets_are_never_returned(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-secret"

        body = self.client.get("/api/settings").json()

        self.assertNotIn("sk-secret", str(body))
        claude = next(p for p in body["providers"] if p["id"] == "anthropic")
        self.assertEqual(
            claude["credentials"][0],
            {"env": "ANTHROPIC_API_KEY", "label": "Anthropic API key", "secret": True,
             "default": "", "saved": True, "value": None},
        )

    def test_save_settings_with_key(self):
        response = self.client.put("/api/settings", json={
            "chat_provider": "anthropic", "chat_model": "claude-sonnet-5-5",
            "embedding": "local", "credentials": {"ANTHROPIC_API_KEY": "sk-new"},
        })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(providers.load_settings().chat_model, "claude-sonnet-5-5")
        self.assertEqual(os.environ["ANTHROPIC_API_KEY"], "sk-new")

    def test_missing_key_is_refused(self):
        response = self.client.put("/api/settings", json={
            "chat_provider": "anthropic", "chat_model": "claude-sonnet-5-5", "embedding": "local",
        })

        self.assertEqual(response.status_code, 422)
        self.assertIn("Anthropic API key", response.json()["detail"])
        self.assertFalse(os.path.exists(config.SETTINGS_PATH))

    def test_only_provider_settings_can_be_written(self):
        response = self.client.put("/api/credentials", json={"credentials": {"PATH": "/tmp"}})

        self.assertEqual(response.status_code, 422)
        self.assertNotIn("PATH", os.environ)

    def test_unknown_provider_models(self):
        self.assertEqual(self.client.get("/api/providers/nope/models").status_code, 404)


class DocumentTests(ServerTestCase):
    def setUp(self):
        super().setUp()
        self.vectorstore = MagicMock()
        self.vectorstore.get.return_value = {
            "ids": ["a.md::0", "a.md::1", "b.pdf::0"],
            "metadatas": [{"source": "a.md"}, {"source": "a.md"}, {"source": "b.pdf"}],
        }
        patcher = patch.object(server, "_vectorstore", return_value=self.vectorstore)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_lists_indexed_files_with_chunk_counts(self):
        body = self.client.get("/api/documents").json()

        self.assertEqual(
            body["documents"], [{"source": "a.md", "chunks": 2}, {"source": "b.pdf", "chunks": 1}]
        )
        self.assertEqual(body["folder"]["name"], "Reports")

    def test_upload_copies_without_overwriting_and_indexes(self):
        with open(os.path.join(self.documents, "notes.md"), "w") as file:
            file.write("existing")

        with patch.object(server, "build_index") as build:
            response = self.client.post(
                "/api/documents", files=[("files", ("notes.md", b"new", "text/markdown"))]
            )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["saved"], ["notes (2).md"])
        build.assert_called_once_with(self.vectorstore)
        with open(os.path.join(self.documents, "notes.md")) as file:
            self.assertEqual(file.read(), "existing")

    def test_upload_refuses_unsupported_types_before_saving_any(self):
        response = self.client.post("/api/documents", files=[
            ("files", ("ok.md", b"x", "text/markdown")),
            ("files", ("tool.exe", b"x", "application/octet-stream")),
        ])

        self.assertEqual(response.status_code, 422)
        self.assertEqual(os.listdir(self.documents), [])

    def test_upload_cannot_escape_the_folder(self):
        with patch.object(server, "build_index"):
            response = self.client.post(
                "/api/documents", files=[("files", ("../../escape.md", b"x", "text/markdown"))]
            )

        self.assertEqual(response.json()["saved"], ["escape.md"])
        self.assertTrue(os.path.exists(os.path.join(self.documents, "escape.md")))

    def test_rejected_key_while_indexing(self):
        error = type("AuthenticationError", (Exception,), {})("bad key")
        with patch.object(server, "build_index", side_effect=error):
            response = self.client.post("/api/index/refresh")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["kind"], "rejected_key")


class SyncTests(ServerTestCase):
    def test_unknown_command(self):
        self.assertEqual(self.client.post("/api/sync/wipe").status_code, 404)

    def test_needs_bucket_settings(self):
        with patch.multiple(config, S3_VECTOR_BUCKET="", S3_VECTOR_INDEX=""):
            response = self.client.post("/api/sync/status")

        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
