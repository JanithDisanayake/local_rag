# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import inspect
import ntpath
import os
import threading
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import config
import providers
from interface import api, conversations
from interface.api import Api, ApiError


class ApiTestCase(unittest.TestCase):
    """An Api whose data, settings and keys live in a temporary folder."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.documents = os.path.join(self.root, "Reports")
        self.elsewhere = os.path.join(self.root, "Downloads")
        os.makedirs(self.documents)
        os.makedirs(self.elsewhere)
        data = os.path.join(self.root, "data")
        for patcher in (
            patch.multiple(
                config,
                PROJECT_DIR=self.documents,
                CONVERSATIONS_PATH=os.path.join(data, "conversations.json"),
                CONVERSATION_NAMES_PATH=os.path.join(data, "conversation_names.json"),
                CONVERSATION_UPDATED_PATH=os.path.join(data, "conversation_updated.json"),
                EXCLUDED_SOURCES_PATH=os.path.join(data, "excluded_sources.json"),
                SETTINGS_PATH=os.path.join(self.root, "settings.json"),
                USER_ENV_PATH=os.path.join(self.root, ".env"),
            ),
            patch.dict(os.environ, {}, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.api = Api()

    def assertApiError(self, kind):
        test = self

        class Check:
            def __enter__(self):
                self.context = test.assertRaises(ApiError)
                self.caught = self.context.__enter__()
                return self.caught

            def __exit__(self, *exc):
                handled = self.context.__exit__(*exc)
                test.assertEqual(self.caught.exception.kind, kind)
                return handled

        return Check()

    def outside_file(self, name, content=b"x"):
        path = os.path.join(self.elsewhere, name)
        with open(path, "wb") as file:
            file.write(content)
        return path


class SurfaceTests(ApiTestCase):
    def test_only_api_methods_are_public(self):
        # The public methods are exactly what an interface may call.
        public = {name for name, _ in inspect.getmembers(self.api) if not name.startswith("_")}

        self.assertEqual(public, {
            "status", "get_settings", "save_settings", "save_credentials", "list_models",
            "list_conversations", "create_conversation", "get_conversation",
            "rename_conversation", "delete_conversation", "ask", "refresh_index",
            "list_documents", "search", "remove_document", "restore_document",
            "add_files", "add_uploads", "open_document", "reveal_document",
            "choose_folder", "sync", "stop",
        })


class NativeActionTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        for name in ("open_path", "reveal_path"):
            patcher = patch.object(api.native, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def document(self, name):
        path = os.path.join(self.documents, name)
        with open(path, "w") as file:
            file.write("x")
        return os.path.realpath(path)

    def test_documents_open_in_their_default_app(self):
        path = self.document("plan.PDF")

        self.assertEqual(self.api.open_document("plan.PDF"), {"action": "opened"})
        self.open_path.assert_called_once_with(path)

    def test_source_code_is_shown_not_opened_because_opening_may_run_it(self):
        path = self.document("setup.js")

        self.assertEqual(self.api.open_document("setup.js"), {"action": "revealed"})
        self.open_path.assert_not_called()
        self.reveal_path.assert_called_once_with(path)

    def test_reveal_shows_the_file(self):
        path = self.document("plan.md")

        self.api.reveal_document("plan.md")

        self.reveal_path.assert_called_once_with(path)

    def test_only_existing_supported_files_inside_the_folder(self):
        self.document("tool.exe")
        outside = self.outside_file("secret.md")
        with self.assertApiError("not_found"):
            self.api.open_document("gone.md")
        with self.assertApiError("not_found"):
            self.api.open_document("tool.exe")
        with self.assertApiError("invalid"):
            self.api.open_document("../Downloads/secret.md")
        if hasattr(os, "symlink") and os.name != "nt":
            os.symlink(outside, os.path.join(self.documents, "link.md"))
            with self.assertApiError("invalid"):
                self.api.open_document("link.md")
        self.open_path.assert_not_called()
        self.reveal_path.assert_not_called()

    def test_choose_folder_needs_the_window(self):
        with self.assertApiError("unavailable"):
            self.api.choose_folder()

    def test_choose_folder_reports_the_folder_and_whether_it_restarts(self):
        for path, restarting in ((self.elsewhere, True), (self.documents, False)):
            result = Api(lambda path=path: path).choose_folder()
            self.assertEqual(result["folder"]["path"], path)
            self.assertEqual(result["restarting"], restarting)

        self.assertEqual(
            Api(lambda: None).choose_folder(), {"folder": None, "restarting": False}
        )

    def test_choose_folder_when_the_window_is_gone(self):
        with self.assertApiError("unavailable"):
            Api(MagicMock(side_effect=ConnectionRefusedError)).choose_folder()


class ConversationTests(ApiTestCase):
    def test_create_reuses_an_empty_conversation(self):
        first = self.api.create_conversation()["id"]
        second = self.api.create_conversation()["id"]

        self.assertEqual(first, second)

    def test_rename_and_clear_name(self):
        thread_id = self.api.create_conversation()["id"]

        renamed = self.api.rename_conversation(thread_id, " Q3 ")
        cleared = self.api.rename_conversation(thread_id, "")

        self.assertEqual(renamed["title"], "Q3")
        self.assertEqual(cleared["title"], conversations.UNTITLED)

    def test_delete(self):
        thread_id = self.api.create_conversation()["id"]

        self.api.delete_conversation(thread_id)

        with self.assertApiError("not_found"):
            self.api.get_conversation(thread_id)
        with self.assertApiError("not_found"):
            self.api.delete_conversation(thread_id)

    def test_list_is_newest_first_and_titled_by_first_question(self):
        conversations.set_messages("old", [{"role": "user", "content": "Older question"}])
        conversations.set_messages("new", [{"role": "user", "content": "x" * 200}])

        listed = self.api.list_conversations()

        self.assertEqual([c["id"] for c in listed], ["new", "old"])
        self.assertEqual(listed[0]["title"], "x" * conversations.TITLE_LENGTH)

    def test_reads_history_saved_by_the_streamlit_app(self):
        os.makedirs(os.path.dirname(config.CONVERSATIONS_PATH))
        with open(config.CONVERSATIONS_PATH, "w", encoding="utf-8") as file:
            file.write('{"t1": [{"role": "user", "content": "Hi"}]}')

        self.assertEqual(
            self.api.get_conversation("t1")["messages"], [{"role": "user", "content": "Hi"}]
        )


PASSAGES = [{"source": "q3.pdf", "chunk_index": 0, "text": "Revenue"}]


def answer_pieces(*pieces, passages=()):
    """What ``graph.answer_with_citations`` returns."""
    return list(passages), (piece for piece in pieces)


def answering(text, passages=()):
    return lambda question, history: answer_pieces(text, passages=passages)


class AskTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.thread_id = self.api.create_conversation()["id"]

    def contents(self):
        return [m["content"] for m in conversations.get_messages(self.thread_id)]

    def test_saves_question_answer_and_passages(self):
        passage = {"source": "q3.pdf", "chunk_index": 2, "text": "Revenue " * 100}
        with patch.object(api, "_answer", side_effect=answering("4.82M [1]", [passage])) as answer:
            reply = self.api.ask(self.thread_id, "Q3 revenue?")

        self.assertEqual(reply["content"], "4.82M [1]")
        self.assertEqual(reply["sources"], ["q3.pdf"])  # what the Streamlit app shows
        self.assertEqual(reply["passages"][0]["chunk_index"], 2)
        self.assertEqual(len(reply["passages"][0]["text"]), api.SNIPPET_LENGTH)
        self.assertEqual(
            conversations.get_messages(self.thread_id),
            [{"role": "user", "content": "Q3 revenue?"}, reply],
        )
        answer.assert_called_once_with("Q3 revenue?", [])

    def test_history_leaves_out_questions_that_got_no_answer(self):
        conversations.set_messages(
            "saved",
            [
                {"role": "user", "content": "Kept"},
                {"role": "assistant", "content": "Yes"},
                {"role": "user", "content": "Earlier"},
                {"role": "assistant", "content": "Failed", "retry_question": "Earlier"},
            ],
        )
        with patch.object(api, "_answer", side_effect=answering("ok")) as answer:
            self.api.ask("saved", "Next")
            self.api.ask("saved", "Again")

        self.assertEqual(
            [[m["content"] for m in call.args[1]] for call in answer.call_args_list],
            [["Kept", "Yes"], ["Kept", "Yes", "Next", "ok"]],
        )

    def test_failure_is_saved_and_asking_again_replaces_it(self):
        with patch.object(api, "_answer", side_effect=RuntimeError("timed out")):
            failed = self.api.ask(self.thread_id, "Q3?")
        with patch.object(api, "_answer", side_effect=answering("fine")) as answer:
            self.api.ask(self.thread_id, replace=True)

        self.assertEqual((failed["retry_question"], failed["error"]), ("Q3?", "error"))
        self.assertIn("timed out", failed["content"])
        answer.assert_called_once_with("Q3?", [])
        self.assertEqual(self.contents(), ["Q3?", "fine"])

    def test_failures_settings_can_fix_say_so(self):
        for error, kind in (
            (providers.ProviderConfigurationError("no key"), "configuration"),
            (providers.LocalServerError("not running"), "local_server"),
        ):
            with patch.object(api, "_answer", side_effect=error):
                self.assertEqual(self.api.ask(self.thread_id, "Q?")["error"], kind)

    def test_edited_question_replaces_only_the_last_turn(self):
        with patch.object(api, "_answer", side_effect=[answer_pieces("a1"), answer_pieces("a2"), answer_pieces("a3")]) as answer:
            self.api.ask(self.thread_id, "First")
            self.api.ask(self.thread_id, "Second")
            self.api.ask(self.thread_id, "Second, edited", replace=True)

        self.assertEqual(self.contents(), ["First", "a1", "Second, edited", "a3"])
        self.assertEqual([m["content"] for m in answer.call_args.args[1]], ["First", "a1"])

    def ask_until(self, pieces, **kwargs):
        """Ask in a thread with a model that waits before its last piece."""
        waiting, go_on, closed, replies = (
            threading.Event(), threading.Event(), threading.Event(), []
        )

        def model():
            try:
                yield from pieces[:-1]
                waiting.set()
                go_on.wait(5)
                yield pieces[-1]
                self.fail("The model was read after Stop")
            finally:
                closed.set()

        def ask():
            with patch.object(api, "_answer", return_value=(PASSAGES, model())):
                replies.append(self.api.ask(self.thread_id, "Q?", **kwargs))

        thread = threading.Thread(target=ask)
        thread.start()
        self.assertTrue(waiting.wait(5))

        def finish():
            go_on.set()
            thread.join(5)
            self.assertTrue(closed.is_set())
            return replies[0]

        return finish

    def test_reports_passages_then_pieces(self):
        seen = []
        with patch.object(api, "_answer", return_value=answer_pieces("", "One ", "", "two ", passages=PASSAGES)):
            reply = self.api.ask(
                self.thread_id, "Q?",
                on_passages=lambda passages: seen.append([p["source"] for p in passages]),
                on_token=seen.append,
            )

        self.assertEqual(seen, [["q3.pdf"], "One ", "two "])
        self.assertEqual(reply["content"], "One two")

    def test_stop_keeps_the_part_that_arrived_and_ends_the_request(self):
        finish = self.ask_until(["So ", "far", " too late"])

        stopped = self.api.stop(self.thread_id)

        self.assertEqual(finish(), stopped)
        self.assertEqual((stopped["content"], stopped["stopped"]), ("So far", True))
        self.assertEqual(stopped["sources"], ["q3.pdf"])
        self.assertEqual(self.contents(), ["Q?", "So far"])
        # It is an answer, so the next question can refer to it.
        with patch.object(api, "_answer", side_effect=answering("ok")) as answer:
            self.api.ask(self.thread_id, "Go on")
        self.assertEqual([m["content"] for m in answer.call_args.args[1]], ["Q?", "So far"])

    def test_stop_before_the_first_word_saves_only_the_question(self):
        finish = self.ask_until(["", "too late"])
        with self.assertApiError("unavailable"):
            self.api.ask(self.thread_id, "Another at the same time")

        stopped = self.api.stop(self.thread_id)

        self.assertEqual((stopped["error"], stopped["retry_question"]), ("stopped", "Q?"))
        self.assertEqual(finish(), stopped)
        self.assertEqual(self.contents(), ["Q?", "Stopped."])

    def test_stop_for_an_earlier_question_leaves_this_one_alone(self):
        finish = self.ask_until(["Here", "."], turn_id="second")

        self.assertIsNone(self.api.stop(self.thread_id, "first"))
        self.assertEqual(self.api.stop(self.thread_id, "second")["content"], "Here")
        finish()

    def test_a_refusal_drops_the_text_before_it(self):
        def model():
            yield "Half an ans"
            raise providers.ModelDeclined

        with patch.object(api, "_answer", return_value=(PASSAGES, model())):
            reply = self.api.ask(self.thread_id, "Q?")

        self.assertEqual(
            reply,
            {"role": "assistant", "content": "The model declined to answer this question.", "sources": []},
        )

    def test_stop_without_a_running_question(self):
        self.assertIsNone(self.api.stop(self.thread_id))

    def test_nothing_to_ask_again_in_an_empty_conversation(self):
        with self.assertApiError("invalid"):
            self.api.ask(self.thread_id, replace=True)

    def test_empty_question_is_refused(self):
        with self.assertApiError("invalid"):
            self.api.ask(self.thread_id, "  ")

    def test_unknown_conversation(self):
        with self.assertApiError("not_found"):
            self.api.ask("nope", "Hi")


class SettingsTests(ApiTestCase):
    def test_secrets_are_never_returned(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-secret"

        body = self.api.get_settings()

        self.assertNotIn("sk-secret", str(body))
        claude = next(p for p in body["providers"] if p["id"] == "anthropic")
        self.assertEqual(
            claude["credentials"][0],
            {"env": "ANTHROPIC_API_KEY", "label": "Anthropic API key", "secret": True,
             "default": "", "saved": True, "value": None},
        )

    def test_save_settings_with_key(self):
        self.api.save_settings(
            "anthropic", "claude-sonnet-5-5", "local", {"ANTHROPIC_API_KEY": "sk-new"}
        )

        self.assertEqual(providers.load_settings().chat_model, "claude-sonnet-5-5")
        self.assertEqual(os.environ["ANTHROPIC_API_KEY"], "sk-new")

    def test_missing_key_is_refused(self):
        with self.assertApiError("invalid") as caught:
            self.api.save_settings("anthropic", "claude-sonnet-5-5", "local")

        self.assertIn("Anthropic API key", str(caught.exception))
        self.assertFalse(os.path.exists(config.SETTINGS_PATH))

    def test_only_provider_settings_can_be_written(self):
        with self.assertApiError("invalid"):
            self.api.save_credentials({"PATH": "/tmp"})

        self.assertNotIn("PATH", os.environ)

    def test_unknown_provider_models(self):
        with self.assertApiError("not_found"):
            self.api.list_models("nope")


class DocumentTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.vectorstore = MagicMock()
        self.vectorstore.get.return_value = {
            "ids": ["a.md::0", "a.md::1", "b.pdf::0"],
            "metadatas": [{"source": "a.md"}, {"source": "a.md"}, {"source": "b.pdf"}],
        }
        patcher = patch.object(api, "_vectorstore", return_value=self.vectorstore)
        patcher.start()
        self.addCleanup(patcher.stop)

    def indexed(self, source, ids):
        """Make the store hold ``ids`` for ``source`` (and the file exist)."""
        with open(os.path.join(self.documents, source), "w") as file:
            file.write("text")
        listing = self.vectorstore.get.return_value

        def get(where=None, include=None):
            if where:
                return {"ids": ids if where == {"source": source} else []}
            return listing

        self.vectorstore.get.side_effect = get

    def test_lists_indexed_files_with_chunk_counts(self):
        body = self.api.list_documents()

        self.assertEqual(
            body["documents"], [{"source": "a.md", "chunks": 2}, {"source": "b.pdf", "chunks": 1}]
        )
        self.assertEqual(body["folder"]["name"], "Reports")

    def test_add_files_copies_without_overwriting_and_indexes(self):
        with open(os.path.join(self.documents, "notes.md"), "w") as file:
            file.write("existing")

        with patch.object(api, "build_index") as build:
            result = self.api.add_files([self.outside_file("notes.md", b"new")])

        self.assertEqual(result["saved"], ["notes (2).md"])
        build.assert_called_once_with(self.vectorstore)
        with open(os.path.join(self.documents, "notes.md")) as file:
            self.assertEqual(file.read(), "existing")
        with open(os.path.join(self.documents, "notes (2).md")) as file:
            self.assertEqual(file.read(), "new")

    def test_add_files_refuses_bad_files_before_copying_any(self):
        paths = [
            self.outside_file("ok.md"),
            self.outside_file("tool.exe"),
            os.path.join(self.elsewhere, "missing.md"),
            self.elsewhere,
        ]

        with self.assertApiError("invalid") as caught:
            self.api.add_files(paths)

        self.assertIn("tool.exe", str(caught.exception))
        self.assertIn("missing.md", str(caught.exception))
        self.assertEqual(os.listdir(self.documents), [])

    def test_add_uploads_saves_contents_inside_the_folder(self):
        with patch.object(api, "build_index"):
            result = self.api.add_uploads([("../../escape.md", b"x"), ("notes.md", b"y")])

        self.assertEqual(result["saved"], ["escape.md", "notes.md"])
        self.assertEqual(sorted(os.listdir(self.documents)), ["escape.md", "notes.md"])

    def test_add_uploads_refuses_unsupported_types_before_saving_any(self):
        with self.assertApiError("invalid"):
            self.api.add_uploads([("ok.md", b"x"), ("tool.exe", b"x")])

        self.assertEqual(os.listdir(self.documents), [])

    def test_add_files_needs_a_file(self):
        with self.assertApiError("invalid"):
            self.api.add_files([])

    def test_search_returns_passages_closest_first(self):
        found = MagicMock(page_content="Revenue 4.82M", metadata={"source": "q3.pdf", "chunk_index": 2})
        self.vectorstore.similarity_search_with_score.return_value = [(found, 0.12)]

        body = self.api.search(" revenue ", k=500)

        self.vectorstore.similarity_search_with_score.assert_called_once_with(
            "revenue", k=api.MAX_SEARCH_RESULTS
        )
        self.assertEqual(body["results"], [
            {"source": "q3.pdf", "chunk_index": 2, "text": "Revenue 4.82M", "distance": 0.12}
        ])

    def test_search_needs_a_query_and_a_number(self):
        with self.assertApiError("invalid"):
            self.api.search("  ")
        with self.assertApiError("invalid"):
            self.api.search("revenue", k="many")

    def test_remove_drops_chunks_and_keeps_the_file(self):
        self.indexed("a.md", ["a.md::0", "a.md::1"])

        result = self.api.remove_document("a.md")

        self.assertEqual(result, {"removed": "a.md", "chunks": 2})
        self.vectorstore.delete.assert_called_once_with(ids=["a.md::0", "a.md::1"])
        self.assertTrue(os.path.exists(os.path.join(self.documents, "a.md")))
        self.assertEqual(self.api.list_documents()["removed"], ["a.md"])

    def test_remove_unknown_file(self):
        self.indexed("a.md", [])

        with self.assertApiError("not_found"):
            self.api.remove_document("nope.md")

    def test_windows_paths_outside_the_folder_are_refused(self):
        windows = SimpleNamespace(path=ntpath, sep="\\")
        with patch.object(api, "os", windows):
            for source in ("/etc/hosts", "\\notes.md", "C:notes.md", "C:\\notes.md",
                           "\\\\server\\share\\notes.md", "..\\notes.md", "a/../../b.md"):
                with self.subTest(source=source), self.assertApiError("invalid"):
                    api._source(source)
            self.assertEqual(api._source("notes/plan.md"), "notes\\plan.md")

    def test_remove_refuses_paths_outside_the_folder(self):
        for source in ("", "../secret.md", "/etc/hosts", "notes/../../x.md"):
            with self.subTest(source=source), self.assertApiError("invalid"):
                self.api.remove_document(source)

    def test_restore_indexes_the_file_again(self):
        self.indexed("a.md", ["a.md::0"])
        self.api.remove_document("a.md")

        with patch.object(api, "build_index") as build:
            result = self.api.restore_document("a.md")

        self.assertEqual(result["restored"], "a.md")
        build.assert_called_once_with(self.vectorstore)
        self.assertEqual(self.api.list_documents()["removed"], [])

    def test_restore_only_removed_files(self):
        with self.assertApiError("not_found"):
            self.api.restore_document("a.md")

    def test_rejected_key_while_indexing(self):
        error = type("AuthenticationError", (Exception,), {})("bad key")
        with patch.object(api, "build_index", side_effect=error):
            with self.assertApiError("rejected_key"):
                self.api.refresh_index()

    def test_other_indexing_errors_are_not_hidden(self):
        with patch.object(api, "build_index", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.api.refresh_index()


class SyncTests(ApiTestCase):
    def test_unknown_command(self):
        with self.assertApiError("not_found"):
            self.api.sync("wipe")

    def test_needs_bucket_settings(self):
        with patch.multiple(config, S3_VECTOR_BUCKET="", S3_VECTOR_INDEX=""):
            with self.assertApiError("configuration"):
                self.api.sync("status")


class ApiErrorTests(unittest.TestCase):
    def test_to_dict(self):
        self.assertEqual(
            api.InvalidInput("Ask a question.").to_dict(),
            {"kind": "invalid", "name": "InvalidInput", "message": "Ask a question."},
        )

    def test_each_kind_has_its_own_class_name(self):
        # The page only sees the class name, so names must be distinct.
        classes = ApiError.__subclasses__()
        self.assertEqual(len({c.kind for c in classes}), len(classes))
        self.assertEqual(len({c.__name__ for c in classes}), len(classes))


if __name__ == "__main__":
    unittest.main()
