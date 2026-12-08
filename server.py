# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""Local HTTP API for Local RAG's own interface (replacing Streamlit, #57).

It exposes what the Streamlit app does - conversations, asking questions,
settings and keys, the index, uploads and S3 Vectors backup - by calling the
same modules. It is meant for this computer only: it listens on 127.0.0.1,
answers only requests addressed to localhost (so a web page can't reach it
through DNS rebinding) and, when started with a token, only requests that
carry it in the ``X-LocalRAG-Token`` header.

Usage (development):
    LOCALRAG_API_TOKEN=secret python server.py --port 8765
"""

import argparse
import contextlib
import io
import os
import secrets
import threading
from types import SimpleNamespace
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import config
import conversations
import providers
from indexer import SUPPORTED_EXTENSIONS, build_index, get_index_status, save_upload

SOURCE_URL = "https://github.com/JanithDisanayake/local_rag"
TOKEN_HEADER = "X-LocalRAG-Token"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
SYNC_COMMANDS = ("setup", "status", "backup", "restore")


# --- Request bodies ----------------------------------------------------------

class SettingsIn(BaseModel):
    chat_provider: str
    chat_model: str = ""
    embedding: str
    credentials: dict[str, str] = {}


class CredentialsIn(BaseModel):
    credentials: dict[str, str]


class RenameIn(BaseModel):
    name: Optional[str] = None


class AskIn(BaseModel):
    question: str = ""
    retry: bool = False


# --- Helpers -----------------------------------------------------------------

def _folder():
    path = os.path.normpath(config.PROJECT_DIR)
    return {"name": os.path.basename(path) or path, "path": path}


def _credential_envs():
    return {c.env for p in providers.PROVIDERS.values() for c in p.credentials}


def _clean_credentials(values):
    """Keep entered values; refuse names that aren't provider credentials."""
    unknown = sorted(set(values) - _credential_envs())
    if unknown:
        raise HTTPException(422, f"Not a provider setting: {', '.join(unknown)}")
    return {env: value.strip() for env, value in values.items() if value and value.strip()}


def _credential_view(credential):
    saved = os.environ.get(credential.env, "")
    return {
        "env": credential.env,
        "label": credential.label,
        "secret": credential.secret,
        "default": credential.default,
        "saved": bool(saved),
        # Secrets never leave the server; plain settings (URLs, region) do.
        "value": None if credential.secret else (saved or credential.default),
    }


def _settings_view(settings):
    return {
        "chat_provider": settings.chat_provider,
        "chat_model": settings.chat_model_or_default,
        "embedding": settings.embedding,
        "offline": providers.is_offline(settings),
        "missing_credentials": [c.env for c in providers.missing_credentials(settings)],
    }


def _provider_error(error):
    """Turn a provider failure into a response the interface can act on."""
    if isinstance(error, providers.ProviderConfigurationError):
        return HTTPException(400, {"kind": "configuration", "message": str(error)})
    if providers.is_rejected_key(error):
        return HTTPException(400, {"kind": "rejected_key", "message": str(error)})
    if isinstance(error, providers.LocalServerError):
        return HTTPException(502, {"kind": "local_server", "message": str(error)})
    return None


def _without_failed_turn(messages):
    """Drop a failed last answer and the question it failed on."""
    if not messages or not messages[-1].get("retry_question"):
        return messages
    question = messages[-1]["retry_question"]
    messages = messages[:-1]
    if messages and messages[-1].get("role") == "user" and messages[-1]["content"] == question:
        messages = messages[:-1]
    return messages


def _vectorstore():
    from vectorstore import get_vectorstore  # loads Chroma and the embeddings

    return get_vectorstore()


def _ask(thread_id, question, history):
    from graph import ask  # imports LangGraph; kept out of server start-up

    return ask(thread_id, question, history=history)


# --- The app -----------------------------------------------------------------

def create_app(token=None):
    """Build the API. Without a token, only the localhost check applies."""
    app = FastAPI(title="Local RAG", docs_url=None, redoc_url=None, openapi_url=None)
    store_lock = threading.Lock()   # one writer at a time for the JSON files
    hydrated = set()                # threads whose history LangGraph already holds

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        host = (request.headers.get("host") or "").lower()
        hostname = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        if hostname not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Local RAG only answers on localhost."}, 403)
        if token and not secrets.compare_digest(
            request.headers.get(TOKEN_HEADER, ""), token
        ):
            return JSONResponse({"detail": "Missing or wrong token."}, 401)
        return await call_next(request)

    # --- Status, settings and keys ---------------------------------------

    @app.get("/api/status")
    def status():
        settings = providers.load_settings()
        index, index_error = None, None
        try:
            index = get_index_status(_vectorstore())
        except Exception as error:  # no key yet, or the embeddings can't load
            index_error = str(error)
        return {
            "folder": _folder(),
            "settings": _settings_view(settings),
            "index": index,
            "index_error": index_error,
            "license": "AGPL-3.0-or-later",
            "source_url": SOURCE_URL,
        }

    @app.get("/api/settings")
    def get_settings():
        return {
            **_settings_view(providers.load_settings()),
            "providers": [
                {
                    "id": p.id,
                    "label": p.label,
                    "help": p.help,
                    "default_chat_model": p.default_chat_model,
                    "credentials": [_credential_view(c) for c in p.credentials],
                }
                for p in providers.PROVIDERS.values()
            ],
            "embeddings": [
                {"id": value, "label": label}
                for value, label in providers.embedding_choices().items()
            ],
        }

    @app.put("/api/settings")
    def put_settings(body: SettingsIn):
        if body.chat_provider not in providers.PROVIDERS:
            raise HTTPException(422, f"Unknown chat provider: {body.chat_provider}")
        if body.embedding not in providers.embedding_choices():
            raise HTTPException(422, f"Unknown embeddings: {body.embedding}")
        candidate = providers.Settings(body.chat_provider, body.chat_model.strip(), body.embedding)
        if not candidate.chat_model_or_default:
            raise HTTPException(422, "Choose a chat model.")
        entered = _clean_credentials(body.credentials)
        missing = [
            c.label for c in providers.missing_credentials(candidate) if c.env not in entered
        ]
        if missing:
            raise HTTPException(422, "Enter: " + ", ".join(missing))
        if entered:
            providers.save_credentials(entered)
        providers.save_settings(candidate)
        return _settings_view(candidate)

    @app.put("/api/credentials")
    def put_credentials(body: CredentialsIn):
        entered = _clean_credentials(body.credentials)
        if entered:
            providers.save_credentials(entered)
        return {"saved": sorted(entered)}

    @app.get("/api/providers/{provider_id}/models")
    def models(provider_id: str):
        if provider_id not in providers.PROVIDERS:
            raise HTTPException(404, f"Unknown provider: {provider_id}")
        return {"models": providers.list_chat_models(provider_id)}

    # --- Conversations ----------------------------------------------------

    def _conversation_or_404(thread_id):
        messages = conversations.get_messages(thread_id)
        if messages is None:
            raise HTTPException(404, "No such conversation.")
        return messages

    @app.get("/api/conversations")
    def list_conversations():
        return {"conversations": conversations.summaries()}

    @app.post("/api/conversations", status_code=201)
    def create_conversation():
        with store_lock:
            thread_id = conversations.create()
        hydrated.add(thread_id)
        return {"id": thread_id}

    @app.get("/api/conversations/{thread_id}")
    def get_conversation(thread_id: str):
        messages = _conversation_or_404(thread_id)
        summary = next(s for s in conversations.summaries() if s["id"] == thread_id)
        return {**summary, "messages": messages}

    @app.patch("/api/conversations/{thread_id}")
    def rename_conversation(thread_id: str, body: RenameIn):
        _conversation_or_404(thread_id)
        with store_lock:
            conversations.rename(thread_id, body.name)
        return get_conversation(thread_id)

    @app.delete("/api/conversations/{thread_id}", status_code=204)
    def delete_conversation(thread_id: str):
        with store_lock:
            if not conversations.delete(thread_id):
                raise HTTPException(404, "No such conversation.")
        hydrated.discard(thread_id)

    @app.post("/api/conversations/{thread_id}/ask")
    def ask_question(thread_id: str, body: AskIn):
        """Answer a question in a conversation and save both turns.

        With ``retry``, a failed last answer and its question are dropped and
        the question asked again. Returns the saved answer; a failed one carries
        ``retry_question``, as in the Streamlit app.
        """
        messages = _conversation_or_404(thread_id)
        question = body.question.strip()
        if body.retry and messages and messages[-1].get("retry_question"):
            question = question or messages[-1]["retry_question"]
            messages = _without_failed_turn(messages)
        if not question:
            raise HTTPException(422, "Ask a question.")

        history = None
        if thread_id not in hydrated:
            history = [m for m in messages if not m.get("retry_question")]
        try:
            answer, sources = _ask(thread_id, question, history)
            reply = {"role": "assistant", "content": answer, "sources": sources}
            hydrated.add(thread_id)
        except Exception as error:
            text = f"I couldn't answer that: {error}"
            if providers.is_rejected_key(error):
                text += " - check the API key in Settings."
            reply = {
                "role": "assistant", "content": text, "sources": [],
                "retry_question": question,
            }

        with store_lock:
            latest = conversations.get_messages(thread_id)
            if latest is None:  # deleted while the answer was on its way
                raise HTTPException(404, "No such conversation.")
            if body.retry:
                latest = _without_failed_turn(latest)
            conversations.set_messages(
                thread_id, [*latest, {"role": "user", "content": question}, reply]
            )
        return reply

    # --- Index and documents ---------------------------------------------

    @app.post("/api/index/refresh")
    def refresh_index():
        try:
            vectorstore = _vectorstore()
            build_index(vectorstore)
            return get_index_status(vectorstore)
        except Exception as error:
            mapped = _provider_error(error)
            if mapped:
                raise mapped
            raise

    @app.get("/api/documents")
    def list_documents():
        try:
            data = _vectorstore().get(include=["metadatas"])
        except Exception as error:
            mapped = _provider_error(error)
            if mapped:
                raise mapped
            raise
        chunks = {}
        for metadata in data.get("metadatas", []):
            if metadata and metadata.get("source"):
                chunks[metadata["source"]] = chunks.get(metadata["source"], 0) + 1
        return {
            "folder": _folder(),
            "documents": [
                {"source": source, "chunks": count} for source, count in sorted(chunks.items())
            ],
            "supported_extensions": list(SUPPORTED_EXTENSIONS),
        }

    @app.post("/api/documents", status_code=201)
    def upload_documents(files: list[UploadFile] = File(...), index: bool = True):
        """Copy files into the folder (never overwriting), then index them."""
        names = [os.path.basename(upload.filename or "") for upload in files]
        unsupported = [
            name for name in names
            if os.path.splitext(name)[1].lower() not in SUPPORTED_EXTENSIONS
        ]
        if unsupported:
            raise HTTPException(422, "Unsupported file type: " + ", ".join(unsupported))
        saved = []
        for upload, name in zip(files, names):
            saved.append(os.path.basename(save_upload(name, upload.file.read())))
        status = refresh_index() if index else None
        return {"saved": saved, "index": status}

    # --- S3 Vectors backup ------------------------------------------------

    @app.post("/api/sync/{command}")
    def sync(command: str):
        if command not in SYNC_COMMANDS:
            raise HTTPException(404, f"Unknown command: {command}")
        if not config.S3_VECTOR_BUCKET or not config.S3_VECTOR_INDEX:
            raise HTTPException(
                400, "Set S3_VECTOR_BUCKET and S3_VECTOR_INDEX in .env first."
            )
        import s3vectors_sync

        args = SimpleNamespace(
            bucket=config.S3_VECTOR_BUCKET,
            index=config.S3_VECTOR_INDEX,
            chroma_path=config.CHROMA_DIR,
            collection=providers.collection_name(providers.load_settings().embedding),
            region=config.AWS_REGION,
            full=False,
        )
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                getattr(s3vectors_sync, f"cmd_{command}")(args)
        except (Exception, SystemExit) as error:
            return {"ok": False, "output": output.getvalue(), "error": str(error)}
        return {"ok": True, "output": output.getvalue(), "error": None}

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    import uvicorn

    token = os.environ.get("LOCALRAG_API_TOKEN") or None
    uvicorn.run(create_app(token), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
