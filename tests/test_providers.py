# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import config
import providers


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.multiple(
            config,
            SETTINGS_PATH=os.path.join(self.directory.name, "settings.json"),
            USER_ENV_PATH=os.path.join(self.directory.name, ".env"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_defaults_to_roar_ai(self):
        settings = providers.load_settings()

        self.assertEqual(settings.chat_provider, "roar")
        self.assertEqual(settings.embedding, "roar:text-embedding-3-small")

    def test_settings_round_trip(self):
        providers.save_settings(
            providers.Settings("anthropic", "claude-sonnet-5-5", providers.LOCAL_EMBEDDING)
        )
        settings = providers.load_settings()

        self.assertEqual(
            (settings.chat_provider, settings.chat_model, settings.embedding),
            ("anthropic", "claude-sonnet-5-5", "local"),
        )

    def test_claude_defaults_to_local_embeddings(self):
        self.assertEqual(providers.default_embedding_for("anthropic"), "local")

    def test_missing_credentials_cover_chat_and_embedding_providers(self):
        settings = providers.Settings("anthropic", "claude-opus-5-5", "openai:text-embedding-3-small")
        with patch.dict(os.environ, {}, clear=True):
            missing = {c.env for c in providers.missing_credentials(settings)}

        self.assertEqual(missing, {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"})

    def test_local_embeddings_need_no_key(self):
        settings = providers.Settings("anthropic", "claude-opus-5-5", "local")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}, clear=True):
            self.assertEqual(providers.missing_credentials(settings), [])

    def test_save_credentials_writes_private_user_file(self):
        with patch.dict(os.environ, {}, clear=True):
            providers.save_credentials({"ROAR_API_KEY": "secret", "ROAR_BASE_URL": "https://x"})
            self.assertEqual(os.environ["ROAR_API_KEY"], "secret")

        with open(config.USER_ENV_PATH, encoding="utf-8") as file:
            content = file.read()
        self.assertIn("ROAR_API_KEY=secret", content)
        self.assertIn("ROAR_BASE_URL=https://x", content)
        if os.name == "posix":
            self.assertEqual(os.stat(config.USER_ENV_PATH).st_mode & 0o777, 0o600)

    def test_local_chat_needs_no_key_and_defaults_to_local_embeddings(self):
        self.assertEqual(providers.default_embedding_for("local"), "local")
        settings = providers.Settings("local", "llama3.2", "local")
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(providers.missing_credentials(settings), [])

    def test_offline_only_when_chat_and_embeddings_are_local(self):
        self.assertTrue(providers.is_offline(providers.Settings("local", "m", "local")))
        self.assertFalse(
            providers.is_offline(providers.Settings("local", "m", "openai:text-embedding-3-small"))
        )
        self.assertFalse(providers.is_offline(providers.Settings("anthropic", "m", "local")))

    def test_local_settings_round_trip(self):
        providers.save_settings(providers.Settings("local", "llama3.2", "local"))
        settings = providers.load_settings()

        self.assertEqual((settings.chat_provider, settings.chat_model), ("local", "llama3.2"))


class CollectionTests(unittest.TestCase):
    def test_bedrock_titan_keeps_existing_collection(self):
        self.assertEqual(
            providers.collection_name(f"bedrock:{config.EMBED_MODEL_ID}"),
            config.COLLECTION_NAME,
        )

    def test_each_embedding_model_gets_its_own_collection(self):
        names = {providers.collection_name(value) for value in providers.embedding_choices()}

        self.assertEqual(len(names), len(providers.embedding_choices()))


class ChatTests(unittest.TestCase):
    def test_roar_streams_through_openai_compatible_api(self):
        client = MagicMock()
        client.chat.completions.create.return_value = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))])
            for part in ("Hello", " there")
        ]
        settings = providers.Settings("roar", "claude-opus-5-5", "local")
        with patch.object(providers, "_openai_compatible", return_value=client):
            answer = providers.ask_model(settings, "system", [("user", "hi")])

        self.assertEqual(answer, "Hello there")
        kwargs = client.chat.completions.create.call_args.kwargs
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["messages"][0], {"role": "system", "content": "system"})

    def _local_settings(self):
        return providers.Settings("local", "llama3.2", "local")

    def test_local_uses_default_ollama_address_without_a_key(self):
        providers._openai_client.cache_clear()
        with patch.dict(os.environ, {}, clear=True):
            client = providers._openai_compatible("local")

        self.assertEqual(str(client.base_url).rstrip("/"), "http://localhost:11434/v1")

    def test_local_server_address_can_be_changed(self):
        providers._openai_client.cache_clear()
        with patch.dict(os.environ, {"LOCAL_LLM_BASE_URL": "http://localhost:1234/v1"}, clear=True):
            client = providers._openai_compatible("local")

        self.assertEqual(str(client.base_url).rstrip("/"), "http://localhost:1234/v1")

    def test_local_chat_streams_through_openai_compatible_api(self):
        client = MagicMock()
        client.chat.completions.create.return_value = [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Offline"))])
        ]
        with patch.object(providers, "_openai_compatible", return_value=client):
            answer = providers.ask_model(self._local_settings(), "system", [("user", "hi")])

        self.assertEqual(answer, "Offline")
        self.assertEqual(client.chat.completions.create.call_args.kwargs["model"], "llama3.2")

    def test_local_answers_are_length_capped(self):
        client = MagicMock()
        client.chat.completions.create.return_value = []
        with patch.object(providers, "_openai_compatible", return_value=client):
            providers.ask_model(self._local_settings(), "system", [("user", "hi")])

        self.assertEqual(
            client.chat.completions.create.call_args.kwargs["max_tokens"],
            providers.LOCAL_MAX_ANSWER_TOKENS,
        )

    def test_online_answers_are_not_length_capped(self):
        client = MagicMock()
        client.chat.completions.create.return_value = []
        settings = providers.Settings("roar", "claude-opus-5-5", "local")
        with patch.object(providers, "_openai_compatible", return_value=client):
            providers.ask_model(settings, "system", [("user", "hi")])

        self.assertNotIn("max_tokens", client.chat.completions.create.call_args.kwargs)

    def test_cut_off_local_answer_says_so(self):
        client = MagicMock()
        client.chat.completions.create.return_value = [
            SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content="again and again"), finish_reason=None)]),
            SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content=None), finish_reason="length")]),
        ]
        with patch.object(providers, "_openai_compatible", return_value=client):
            answer = providers.ask_model(self._local_settings(), "system", [("user", "hi")])

        self.assertTrue(answer.startswith("again and again"))
        self.assertIn("cut off", answer)

    def test_local_server_not_running_gives_clear_error(self):
        import httpx
        import openai

        client = MagicMock(base_url="http://localhost:11434/v1/")
        client.chat.completions.create.side_effect = openai.APIConnectionError(
            request=httpx.Request("POST", "http://localhost:11434/v1/chat/completions")
        )
        with patch.object(providers, "_openai_compatible", return_value=client):
            with self.assertRaisesRegex(providers.LocalServerError, "Start Ollama or LM Studio"):
                providers.ask_model(self._local_settings(), "system", [("user", "hi")])

    def test_missing_local_model_suggests_downloading_it(self):
        import httpx
        import openai

        request = httpx.Request("POST", "http://localhost:11434/v1/chat/completions")
        client = MagicMock(base_url="http://localhost:11434/v1/")
        client.chat.completions.create.side_effect = openai.NotFoundError(
            "model not found", response=httpx.Response(404, request=request), body=None
        )
        with patch.object(providers, "_openai_compatible", return_value=client):
            with self.assertRaisesRegex(providers.LocalServerError, "ollama pull llama3.2"):
                providers.ask_model(self._local_settings(), "system", [("user", "hi")])

    def test_local_model_list_skips_embedding_models(self):
        client = MagicMock()
        client.models.list.return_value = [
            SimpleNamespace(id="llama3.2:latest"), SimpleNamespace(id="nomic-embed-text:latest"),
        ]
        with patch.object(providers, "_openai_compatible", return_value=client):
            self.assertEqual(providers.list_chat_models("local"), ["llama3.2:latest"])

    def test_online_connection_errors_are_not_relabelled(self):
        import httpx
        import openai

        client = MagicMock()
        client.chat.completions.create.side_effect = openai.APIConnectionError(
            request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        )
        settings = providers.Settings("openai", "gpt", "local")
        with patch.object(providers, "_openai_compatible", return_value=client):
            with self.assertRaises(openai.APIConnectionError):
                providers.ask_model(settings, "system", [("user", "hi")])

    def _claude_client(self, stop_reason="end_turn"):
        def start(kind):
            return SimpleNamespace(
                type="content_block_start", content_block=SimpleNamespace(type=kind)
            )

        def delta(kind, **fields):
            return SimpleNamespace(
                type="content_block_delta", delta=SimpleNamespace(type=kind, **fields)
            )

        stream = MagicMock()
        events = stream.__enter__.return_value
        events.__iter__.return_value = iter([
            start("thinking"), delta("thinking_delta", thinking="Hm"),
            start("text"), delta("text_delta", text="Ans"), delta("text_delta", text="wer"),
            # The SDK also sends its own summary of each delta; it must not count twice.
            SimpleNamespace(type="text", text="wer", snapshot="Answer"),
            start("fallback"), start("text"), delta("text_delta", text="More"),
        ])
        events.get_final_message.return_value = SimpleNamespace(stop_reason=stop_reason)
        client = MagicMock()
        client.beta.messages.stream.return_value = stream
        client.messages.stream.return_value = stream
        return client

    def test_claude_opus_uses_refusal_fallbacks(self):
        client = self._claude_client()
        settings = providers.Settings("anthropic", "claude-opus-5-5", "local")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), patch.object(
            providers, "_anthropic_client", return_value=client
        ):
            answer = providers.ask_model(settings, "system", [("user", "hi")])

        self.assertEqual(answer, "Answer\nMore")
        kwargs = client.beta.messages.stream.call_args.kwargs
        self.assertEqual(kwargs["fallbacks"], "default")
        self.assertEqual(kwargs["betas"], ["server-side-fallback-2026-07-01"])

    def test_claude_haiku_streams_without_fallbacks(self):
        client = self._claude_client()
        settings = providers.Settings("anthropic", "claude-haiku-5-5", "local")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), patch.object(
            providers, "_anthropic_client", return_value=client
        ):
            providers.ask_model(settings, "system", [("user", "hi")])

        client.beta.messages.stream.assert_not_called()
        client.messages.stream.assert_called_once()

    def test_claude_refusal_returns_a_message(self):
        client = self._claude_client(stop_reason="refusal")
        settings = providers.Settings("anthropic", "claude-opus-5-5", "local")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), patch.object(
            providers, "_anthropic_client", return_value=client
        ):
            answer = providers.ask_model(settings, "system", [("user", "hi")])

        self.assertEqual(answer, "The model declined to answer this question.")

    def test_claude_request_ends_when_the_reader_stops_while_it_is_thinking(self):
        client = self._claude_client()
        settings = providers.Settings("anthropic", "claude-haiku-5-5", "local")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), patch.object(
            providers, "_anthropic_client", return_value=client
        ):
            pieces = providers.stream_model(settings, "system", [("user", "hi")])
            self.assertEqual(next(pieces), "")
            pieces.close()

        client.messages.stream.return_value.__exit__.assert_called_once()

    def test_openai_compatible_request_ends_when_the_reader_stops(self):
        client, stream = MagicMock(), MagicMock()
        client.chat.completions.create.return_value = stream
        stream.__iter__.return_value = iter([
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))])
            for part in (None, "Hello", " there")
        ])
        with patch.object(providers, "_openai_compatible", return_value=client):
            pieces = providers.stream_model(self._local_settings(), "system", [("user", "hi")])
            self.assertEqual([next(pieces), next(pieces)], ["", "Hello"])
            stream.close.assert_not_called()
            pieces.close()

        stream.close.assert_called_once()

    def _bedrock(self, llm):
        for patcher in (
            patch.dict(os.environ, {"AWS_REGION": "r", "AWS_BEARER_TOKEN_BEDROCK": "k"}),
            patch.object(providers, "_bedrock_chat", return_value=llm),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        return providers.Settings("bedrock", "some-model", "local")

    def test_bedrock_streams_only_the_text(self):
        llm = MagicMock()
        llm.stream.return_value = iter([
            SimpleNamespace(content=content) for content in (
                [{"type": "reasoning_content", "index": 0}],
                [{"type": "text", "text": "Hel", "index": 1}],
                [{"type": "text", "text": "lo", "index": 1}],
                [],
                [{"type": "text", "text": "Bye", "index": 2}],
            )
        ])
        settings = self._bedrock(llm)

        pieces = list(providers.stream_model(settings, "system", [("user", "hi")]))

        self.assertEqual(pieces, ["", "Hel", "lo", "", "\nBye"])

    def test_bedrock_without_the_streaming_permission_gets_the_whole_answer(self):
        class Denied(Exception):
            response = {"Error": {"Code": "AccessDeniedException"}}

        llm = MagicMock()
        llm.stream.return_value.__iter__.side_effect = Denied()  # the request is sent on first read
        llm.invoke.return_value = SimpleNamespace(content="Whole answer")
        settings = self._bedrock(llm)

        self.assertEqual(
            list(providers.stream_model(settings, "system", [("user", "hi")])), ["Whole answer"]
        )

    def test_missing_key_raises_configuration_error(self):
        settings = providers.Settings("openai", "some-model", "local")
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(providers.ProviderConfigurationError):
                providers.ask_model(settings, "system", [("user", "hi")])


class EmbeddingTests(unittest.TestCase):
    def test_openai_compatible_embeddings_batch_and_keep_order(self):
        client = MagicMock()

        def create(model, input):
            return SimpleNamespace(data=[
                SimpleNamespace(index=i, embedding=[float(len(text))])
                for i, text in reversed(list(enumerate(input)))
            ])

        client.embeddings.create.side_effect = create
        embeddings = providers.OpenAICompatibleEmbeddings("roar", "text-embedding-3-small")
        embeddings.batch_size = 2
        with patch.object(providers, "_openai_compatible", return_value=client):
            vectors = embeddings.embed_documents(["a", "bb", "ccc"])

        self.assertEqual(vectors, [[1.0], [2.0], [3.0]])
        self.assertEqual(client.embeddings.create.call_count, 2)

    def test_rejected_key_detection(self):
        class AuthenticationError(Exception):
            pass

        self.assertTrue(providers.is_rejected_key(AuthenticationError()))
        self.assertFalse(providers.is_rejected_key(ValueError()))


if __name__ == "__main__":
    unittest.main()
