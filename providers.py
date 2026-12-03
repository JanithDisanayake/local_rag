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


def _read_settings_file():
    try:
        with open(config.SETTINGS_PATH, "r", encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_settings_file(data):
    os.makedirs(os.path.dirname(config.SETTINGS_PATH), exist_ok=True)
    with open(config.SETTINGS_PATH, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)


def load_settings():
    data = _read_settings_file()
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
    data = _read_settings_file()   # keeps other keys, such as indexing_confirmed
    data.update(
        chat_provider=settings.chat_provider,
        chat_model=settings.chat_model,
        embedding=settings.embedding,
    )
    _write_settings_file(data)


# The first index of a folder is only built after the person has seen which
# service reads the documents (see app.py). Remembered per folder and
# embedding model, since a new embedding model may send text somewhere else.
_INDEXING_CONFIRMED = "indexing_confirmed"


def _folder_key(folder):
    return os.path.realpath(folder)


def indexing_confirmed(folder, embedding):
    confirmed = _read_settings_file().get(_INDEXING_CONFIRMED, {})
    if not isinstance(confirmed, dict):
        return False
    return embedding in confirmed.get(_folder_key(folder), [])


def confirm_indexing(folder, embedding):
    data = _read_settings_file()
    confirmed = data.get(_INDEXING_CONFIRMED)
    if not isinstance(confirmed, dict):
        confirmed = {}
    embeddings = confirmed.setdefault(_folder_key(folder), [])
    if embedding not in embeddings:
        embeddings.append(embedding)
    data[_INDEXING_CONFIRMED] = confirmed
    _write_settings_file(data)


def indexing_destination(embedding):
    """Who reads the documents while indexing, as shown to the person."""
    if embedding == LOCAL_EMBEDDING:
        return None
    return embedding_choices().get(embedding, embedding)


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

def ask_model(settings, system, messages):
    """Send one chat turn. ``messages`` is a list of ``(role, text)`` pairs."""
    provider_id = settings.chat_provider
    model = settings.chat_model_or_default
    if not model:
        raise ProviderConfigurationError("Choose a chat model from the picker under the chat box.")
    if provider_id == "anthropic":
        return _ask_claude(model, system, messages)
    if provider_id in ("roar", "openai", LOCAL_CHAT):
        return _ask_openai_compatible(provider_id, model, system, messages)
    return _ask_bedrock(model, system, messages)


def _ask_claude(model, system, messages):
    client = _anthropic_client(_credential("ANTHROPIC_API_KEY"))
    request = {
        "model": model,
        "max_tokens": 16000,
        "system": system,
        "messages": [{"role": role, "content": text} for role, text in messages],
    }
    # Streaming keeps long answers clear of HTTP timeouts. On models that
    # support it, a refused request is re-run on a fallback model server-side.
    if model in _CLAUDE_FALLBACK_MODELS:
        stream = client.beta.messages.stream(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **request
        )
    else:
        stream = client.messages.stream(**request)
    with stream as events:
        response = events.get_final_message()
    if response.stop_reason == "refusal":
        return "The model declined to answer this question."
    return "\n".join(block.text for block in response.content if block.type == "text").strip()


def _ask_openai_compatible(provider_id, model, system, messages):
    import openai

    client = _openai_compatible(provider_id)
    request = {}
    if provider_id == LOCAL_CHAT:
        # Small local models sometimes repeat themselves without end, and a
        # local server answers one request at a time, so a runaway answer
        # would block every later question. Cap the answer length.
        request["max_tokens"] = LOCAL_MAX_ANSWER_TOKENS
    finish_reason = None
    try:
        # Streamed: Roar AI stops non-streamed requests after about two minutes.
        stream = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system}]
            + [{"role": role, "content": text} for role, text in messages],
            stream=True,
            **request,
        )
        parts = []
        for chunk in stream:
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            if choice.delta and choice.delta.content:
                parts.append(choice.delta.content)
            finish_reason = getattr(choice, "finish_reason", None) or finish_reason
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
    answer = "".join(parts).strip()
    if provider_id == LOCAL_CHAT and finish_reason == "length":
        answer += (
            "\n\n_(The answer was cut off because it got too long. Small local "
            "models sometimes repeat themselves; a larger model usually helps.)_"
        )
    return answer


@lru_cache(maxsize=4)
def _bedrock_chat(model, region, token):
    from langchain_aws import ChatBedrockConverse

    return ChatBedrockConverse(model_id=model, region_name=region, max_tokens=1024)


def _ask_bedrock(model, system, messages):
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    llm = _bedrock_chat(model, _credential("AWS_REGION"), _credential("AWS_BEARER_TOKEN_BEDROCK"))
    history = [SystemMessage(content=system)] + [
        (AIMessage if role == "assistant" else HumanMessage)(content=text)
        for role, text in messages
    ]
    content = llm.invoke(history).content
    if isinstance(content, str):
        return content
    return "\n".join(
        block.get("text", "") for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ).strip()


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
