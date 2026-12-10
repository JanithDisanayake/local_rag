# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""The AI services Local RAG can use, and the one place that talks to them.

Two independent choices, both saved per user (settings.json in the user's
config folder). The provider is picked under the folder button at the top
right of the app, and the model next to the chat box:

* Chat: who writes the answers - Roar AI, Claude (Anthropic), ChatGPT
  (OpenAI), AWS Bedrock, or a model on this computer (Ollama, LM Studio or
  any other local OpenAI-compatible server), which works with no internet.
* Embeddings: who turns text into vectors for search. Anthropic has no
  embeddings API, so Claude users pick another one, including a local model
  that runs on this computer and needs no key.

Every embedding model gets its own Chroma collection, because vectors from
different models can't be compared: switching embeddings builds a new index
instead of mixing them.
"""

import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

from langchain_core.embeddings import Embeddings

import config


class ProviderConfigurationError(RuntimeError):
    """A provider is used without the key (or other setting) it needs."""


class LocalServerError(RuntimeError):
    """The local model server isn't running, or lacks the chosen model."""


@dataclass(frozen=True)
class Credential:
    env: str
    label: str
    secret: bool = True
    default: str = ""


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    credentials: tuple
    default_chat_model: str
    chat_models: tuple = ()          # shown when the live model list is unavailable
    embedding_models: tuple = ()
    help: str = ""


PROVIDERS = {
    "roar": Provider(
        id="roar",
        label="Roar AI",
        credentials=(
            Credential("ROAR_API_KEY", "Roar AI API key"),
            Credential("ROAR_BASE_URL", "Roar AI base URL", secret=False),
        ),
        default_chat_model="claude-opus-5-5",
        chat_models=(
            "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5",
            "gpt-6.1-sol", "gemini-3.8-flash", "deepseek-v4.1-flash",
            "qwen3.8-27b-lk", "llama-3.3-70b",
        ),
        embedding_models=("text-embedding-3-small", "text-embedding-3-large"),
        help="OpenAI-compatible: use the API key and base URL from your Roar AI account.",
    ),
    "anthropic": Provider(
        id="anthropic",
        label="Claude (Anthropic)",
        credentials=(Credential("ANTHROPIC_API_KEY", "Anthropic API key"),),
        default_chat_model="claude-opus-5-5",
        chat_models=(
            "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2",
        ),
        help="Anthropic has no embeddings API, so pick another embeddings option.",
    ),
    "openai": Provider(
        id="openai",
        label="ChatGPT (OpenAI)",
        credentials=(Credential("OPENAI_API_KEY", "OpenAI API key"),),
        default_chat_model="",
        embedding_models=("text-embedding-3-small", "text-embedding-3-large"),
        help="Models are listed from your OpenAI account once the key is saved.",
    ),
    "bedrock": Provider(
        id="bedrock",
        label="AWS Bedrock",
        credentials=(
            Credential("AWS_BEARER_TOKEN_BEDROCK", "Bedrock API key"),
            Credential("AWS_REGION", "AWS region", secret=False, default="us-east-1"),
        ),
        default_chat_model=config.CHAT_MODEL_ID,
        chat_models=(config.CHAT_MODEL_ID,),
        embedding_models=(config.EMBED_MODEL_ID,),
        help="Use the model or inference profile IDs enabled in your Bedrock console.",
    ),
    "local": Provider(
        id="local",
        label="On this computer (Ollama, LM Studio)",
        credentials=(
            Credential(
                "LOCAL_LLM_BASE_URL", "Local server address", secret=False,
                default="http://localhost:11434/v1",
            ),
        ),
        default_chat_model="",
        help=(
            "Works with no internet and no key. Start Ollama or LM Studio and "
            "download a model there, then pick it here. Ollama's address is "
            "http://localhost:11434/v1, LM Studio's is http://localhost:1234/v1."
        ),
    ),
}

LOCAL_CHAT = "local"
LOCAL_MAX_ANSWER_TOKENS = 2048   # about 1,500 words; stops runaway local answers

LOCAL_EMBEDDING = "local"
LOCAL_EMBEDDING_LABEL = "On this computer (free, private, no key)"

# Claude models that accept server-side refusal fallbacks (see _ask_claude).
_CLAUDE_FALLBACK_MODELS = {
    "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5",
    "claude-fable-5-1", "claude-fable-5-2",
}


# --- Settings ----------------------------------------------------------------

@dataclass
class Settings:
    chat_provider: str = "roar"
    chat_model: str = ""
    embedding: str = "roar:text-embedding-3-small"   # "<provider>:<model>" or "local"
    extra: dict = field(default_factory=dict)

    @property
    def chat_model_or_default(self):
        return self.chat_model or PROVIDERS[self.chat_provider].default_chat_model


def embedding_choices():
    """All embedding options as ``{value: label}``, local first."""
    choices = {LOCAL_EMBEDDING: LOCAL_EMBEDDING_LABEL}
    for provider in PROVIDERS.values():
        for model in provider.embedding_models:
            choices[f"{provider.id}:{model}"] = f"{provider.label} · {model}"
    return choices


def default_embedding_for(provider_id):
    provider = PROVIDERS[provider_id]
    if provider.embedding_models:
        return f"{provider.id}:{provider.embedding_models[0]}"
    return LOCAL_EMBEDDING


def load_settings():
    try:
        with open(config.SETTINGS_PATH, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError):
        data = {}
    settings = Settings(
        chat_provider=data.get("chat_provider", "roar"),
        chat_model=data.get("chat_model", ""),
        embedding=data.get("embedding", ""),
    )
    if settings.chat_provider not in PROVIDERS:
        settings.chat_provider = "roar"
    if settings.embedding not in embedding_choices():
        settings.embedding = default_embedding_for(settings.chat_provider)
    return settings


def save_settings(settings):
    os.makedirs(os.path.dirname(config.SETTINGS_PATH), exist_ok=True)
    data = {
        "chat_provider": settings.chat_provider,
        "chat_model": settings.chat_model,
        "embedding": settings.embedding,
    }
    with open(config.SETTINGS_PATH, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)


def save_credentials(values):
    """Store keys in the per-user .env (readable only by this user)."""
    from dotenv import set_key

    os.makedirs(os.path.dirname(config.USER_ENV_PATH), exist_ok=True)
    if not os.path.exists(config.USER_ENV_PATH):
        open(config.USER_ENV_PATH, "a", encoding="utf-8").close()
    try:
        os.chmod(config.USER_ENV_PATH, 0o600)
    except OSError:
        pass  # Windows ignores POSIX modes; the file is in the user's profile
    for env, value in values.items():
        set_key(config.USER_ENV_PATH, env, value, quote_mode="never")
        os.environ[env] = value


def providers_in_use(settings):
    """Provider ids whose credentials the current settings need."""
    used = [settings.chat_provider]
    if settings.embedding != LOCAL_EMBEDDING:
        embedding_provider = settings.embedding.split(":", 1)[0]
        if embedding_provider not in used:
            used.append(embedding_provider)
    return used


def missing_credentials(settings):
    """Credentials the current settings need but don't have."""
    missing = []
    for provider_id in providers_in_use(settings):
        for credential in PROVIDERS[provider_id].credentials:
            if not os.environ.get(credential.env) and not credential.default:
                missing.append(credential)
    return missing


def _credential(env):
    provider_credentials = (c for p in PROVIDERS.values() for c in p.credentials)
    default = next((c.default for c in provider_credentials if c.env == env), "")
    value = os.environ.get(env) or default
    if not value:
        raise ProviderConfigurationError(
            f"{env} is not set. Open the folder button at the top right to add it."
        )
    return value


def is_offline(settings):
    """True when both chat and embeddings run on this computer."""
    return settings.chat_provider == LOCAL_CHAT and settings.embedding == LOCAL_EMBEDDING


def is_rejected_key(error):
    """True when a provider refused our credentials (vs. any other failure)."""
    if type(error).__name__ in {"AuthenticationError", "PermissionDeniedError"}:
        return True
    code = getattr(error, "response", {})
    code = code.get("Error", {}).get("Code", "") if isinstance(code, dict) else ""
    return code in {
        "AccessDeniedException", "UnrecognizedClientException",
        "ExpiredTokenException", "InvalidSignatureException",
    }


# --- Clients -----------------------------------------------------------------

@lru_cache(maxsize=8)
def _openai_client(api_key, base_url):
    from openai import OpenAI

    return OpenAI(api_key=api_key, base_url=base_url or None)


@lru_cache(maxsize=4)
def _anthropic_client(api_key):
    import anthropic

    return anthropic.Anthropic(api_key=api_key)


def _openai_compatible(provider_id):
    if provider_id == "roar":
        return _openai_client(_credential("ROAR_API_KEY"), _credential("ROAR_BASE_URL"))
    if provider_id == LOCAL_CHAT:
        # Local servers ignore the key, but the OpenAI client requires one.
        return _openai_client("local", _credential("LOCAL_LLM_BASE_URL"))
    return _openai_client(_credential("OPENAI_API_KEY"), None)


def list_chat_models(provider_id):
    """Chat model ids from the provider's own model list, or the built-in list."""
    provider = PROVIDERS[provider_id]
    try:
        if provider_id in ("roar", "openai", LOCAL_CHAT):
            ids = [model.id for model in _openai_compatible(provider_id).models.list()]
            skip = re.compile(r"embed|image|tts|whisper|dall-e|moderation|audio|realtime|^jev$")
            ids = sorted(i for i in ids if not skip.search(i))
        elif provider_id == "anthropic":
            ids = [model.id for model in _anthropic_client(_credential("ANTHROPIC_API_KEY")).models.list()]
        else:
            ids = []
    except Exception:  # no key yet, offline, or the endpoint has no model list
        ids = []
    merged = list(dict.fromkeys([*provider.chat_models, *ids]))
    if provider.default_chat_model and provider.default_chat_model not in merged:
        merged.insert(0, provider.default_chat_model)
    return merged


# --- Chat ----------------------------------------------------------------------

class ModelDeclined(Exception):
    """The model refused to answer. Text it sent before that must not be kept."""

    def __init__(self):
        super().__init__("The model declined to answer this question.")


def ask_model(settings, system, messages):
    """Send one chat turn. ``messages`` is a list of ``(role, text)`` pairs."""
    if settings.chat_provider == "bedrock" and settings.chat_model_or_default:
        return _ask_bedrock(settings.chat_model_or_default, system, messages)
    try:
        return "".join(stream_model(settings, system, messages)).strip()
    except ModelDeclined as declined:
        return str(declined)


def stream_model(settings, system, messages):
    """Like ``ask_model``, but yields the answer in pieces as they arrive.

    A piece can be empty: the model is busy, for example thinking. Closing the
    generator then, or after any other piece, ends the request to the provider.
    """
    provider_id = settings.chat_provider
    model = settings.chat_model_or_default
    if not model:
        raise ProviderConfigurationError("Choose a chat model from the picker under the chat box.")
    if provider_id == "anthropic":
        yield from _stream_claude(model, system, messages)
    elif provider_id in ("roar", "openai", LOCAL_CHAT):
        yield from _stream_openai_compatible(provider_id, model, system, messages)
    else:
        yield from _stream_bedrock(model, system, messages)


def _stream_claude(model, system, messages):
    client = _anthropic_client(_credential("ANTHROPIC_API_KEY"))
    request = {
        "model": model,
        "max_tokens": 16000,
        "system": system,
        "messages": [{"role": role, "content": text} for role, text in messages],
    }
    # On models that support it, a refused request is re-run on a fallback model
    # server-side. It goes on in the same stream; text sent before stays valid.
    if model in _CLAUDE_FALLBACK_MODELS:
        stream = client.beta.messages.stream(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **request
        )
    else:
        stream = client.messages.stream(**request)
    started = False
    with stream as events:
        for event in events:
            piece = ""
            if event.type == "content_block_start" and event.content_block.type == "text":
                piece = "\n" if started else ""
                started = True
            elif event.type == "content_block_delta" and event.delta.type == "text_delta":
                piece = event.delta.text
            yield piece
        if events.get_final_message().stop_reason == "refusal":
            raise ModelDeclined


def _stream_openai_compatible(provider_id, model, system, messages):
    import openai

    client = _openai_compatible(provider_id)
    request = {}
    if provider_id == LOCAL_CHAT:
        # Small local models sometimes repeat themselves without end, and a
        # local server answers one request at a time, so a runaway answer
        # would block every later question. Cap the answer length.
        request["max_tokens"] = LOCAL_MAX_ANSWER_TOKENS
    finish_reason = None
    stream = None
    try:
        # Roar AI stops requests that aren't streamed after about two minutes.
        stream = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system}]
            + [{"role": role, "content": text} for role, text in messages],
            stream=True,
            **request,
        )
        for chunk in stream:
            choice = chunk.choices[0] if chunk.choices else None
            finish_reason = getattr(choice, "finish_reason", None) or finish_reason
            yield (choice.delta.content if choice and choice.delta else None) or ""
    except openai.APIConnectionError as error:
        if provider_id != LOCAL_CHAT:
            raise
        raise LocalServerError(
            f"Couldn't reach the local model server at {client.base_url}. "
            "Start Ollama or LM Studio, or check the address under the folder button at the top right."
        ) from error
    except openai.NotFoundError as error:
        if provider_id != LOCAL_CHAT:
            raise
        raise LocalServerError(
            f"The local server doesn't have the model '{model}'. Download it "
            f"first (for Ollama: ollama pull {model}), or pick another model."
        ) from error
    finally:
        if hasattr(stream, "close"):
            stream.close()
    if provider_id == LOCAL_CHAT and finish_reason == "length":
        yield (
            "\n\n_(The answer was cut off because it got too long. Small local "
            "models sometimes repeat themselves; a larger model usually helps.)_"
        )


@lru_cache(maxsize=4)
def _bedrock_chat(model, region, token):
    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(model_id=model, region_name=region, max_tokens=1024)


def _bedrock_request(model, system, messages):
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    llm = _bedrock_chat(model, _credential("AWS_REGION"), _credential("AWS_BEARER_TOKEN_BEDROCK"))
    history = [SystemMessage(content=system)] + [
        (AIMessage if role == "assistant" else HumanMessage)(content=text)
        for role, text in messages
    ]
    return llm, history


def _text_blocks(content):
    """``(block index, text)`` pairs; the content is a string or a list of blocks."""
    if isinstance(content, str):
        return [(0, content)]
    return [
        (block.get("index", position), block.get("text", ""))
        for position, block in enumerate(content)
        if isinstance(block, dict) and block.get("type") == "text"
    ]


def _ask_bedrock(model, system, messages):
    llm, history = _bedrock_request(model, system, messages)
    return "\n".join(text for _, text in _text_blocks(llm.invoke(history).content)).strip()


def _stream_bedrock(model, system, messages):
    llm, history = _bedrock_request(model, system, messages)
    current = None
    chunks = llm.stream(history)
    try:
        for chunk in chunks:
            piece = ""
            for index, text in _text_blocks(chunk.content):
                if text:
                    piece += ("\n" if current not in (None, index) else "") + text
                    current = index
            yield piece
    except Exception as error:
        # AWS has a separate permission for streaming. Without it, ask for the
        # whole answer, which says so if the key itself is the problem.
        if current is not None or not is_rejected_key(error):
            raise
        yield _ask_bedrock(model, system, messages)
    finally:
        if hasattr(chunks, "close"):
            chunks.close()


# --- Embeddings ------------------------------------------------------------------

class OpenAICompatibleEmbeddings(Embeddings):
    """Embeddings from OpenAI or Roar AI (same API, different endpoint)."""

    batch_size = 100

    def __init__(self, provider_id, model):
        self.provider_id = provider_id
        self.model = model

    def embed_documents(self, texts):
        client = _openai_compatible(self.provider_id)
        vectors = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start:start + self.batch_size]
            response = client.embeddings.create(model=self.model, input=batch)
            vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
        return vectors

    def embed_query(self, text):
        return self.embed_documents([text])[0]


class LocalEmbeddings(Embeddings):
    """A small sentence-embedding model (all-MiniLM-L6-v2) run on this computer.

    Chroma downloads it once (about 80 MB) the first time it is used.
    """

    def __init__(self):
        self._function = None

    def _embed(self, texts):
        if self._function is None:
            from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

            self._function = DefaultEmbeddingFunction()
        return [list(map(float, vector)) for vector in self._function(texts)]

    def embed_documents(self, texts):
        return self._embed(texts)

    def embed_query(self, text):
        return self._embed([text])[0]


class BedrockEmbeddingsWithCheck(Embeddings):
    def __init__(self, model):
        self.model = model

    def _client(self):
        from langchain_aws import BedrockEmbeddings

        _credential("AWS_BEARER_TOKEN_BEDROCK")
        return BedrockEmbeddings(model_id=self.model, region_name=_credential("AWS_REGION"))

    def embed_documents(self, texts):
        return self._client().embed_documents(texts)

    def embed_query(self, text):
        return self._client().embed_query(text)


@lru_cache(maxsize=8)
def make_embeddings(embedding):
    if embedding == LOCAL_EMBEDDING:
        return LocalEmbeddings()
    provider_id, model = embedding.split(":", 1)
    if provider_id in ("roar", "openai"):
        return OpenAICompatibleEmbeddings(provider_id, model)
    if provider_id == "bedrock":
        return BedrockEmbeddingsWithCheck(model)
    raise ProviderConfigurationError(f"Unknown embeddings option: {embedding}")


def collection_name(embedding):
    """Chroma collection for an embedding model.

    Bedrock Titan keeps the original name so existing indexes keep working.
    """
    if embedding == f"bedrock:{config.EMBED_MODEL_ID}":
        return config.COLLECTION_NAME
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", embedding).strip("-").lower()
    return f"{config.COLLECTION_NAME}__{slug}"[:63]
