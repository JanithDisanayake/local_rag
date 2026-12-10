# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""What Local RAG's own interface can ask Python to do (replacing Streamlit, #57).

``Api`` covers everything the Streamlit app does - conversations, asking
questions, settings and keys, the index, searching, adding and removing
documents, and S3 Vectors backup - by calling the same modules.

It knows nothing about HTTP. ``interface/server.py`` puts it behind a local
web server (the chosen design, see docs/decisions/0001-interface-local-server.md),
and the same class could be handed to pywebview as ``js_api`` instead (the
other design, kept on the ``archive/option-a-js-bridge`` branch). Tests call
it directly.

Methods return plain dicts and lists (JSON-ready) and raise an ``ApiError``
subclass the caller can act on. Helpers and state are private, so the public
methods are exactly what an interface may call.
"""

import contextlib
import io
import os
import threading
from types import SimpleNamespace

import config
import providers
from interface import conversations, native
from indexer import (
    ODF_EXTENSIONS,
    SUPPORTED_EXTENSIONS,
    build_index,
    get_index_status,
    load_excluded,
    save_excluded,
    save_upload,
)

SOURCE_URL = "https://github.com/JanithDisanayake/local_rag"
SYNC_COMMANDS = ("setup", "status", "backup", "restore")
MAX_SEARCH_RESULTS = 50
SNIPPET_LENGTH = 400  # of each passage, saved with the answer

# Opened in their default app. Other indexed types are source code, which the
# default app may run instead of show (.py, .js, .sh), so those are only
# shown in their folder.
OPENABLE_EXTENSIONS = ODF_EXTENSIONS + (
    ".pdf", ".docx", ".xlsx", ".pptx", ".rtf", ".csv", ".tsv", ".html", ".htm",
    ".txt", ".md", ".markdown", ".rst", ".log", ".json", ".xml", ".yaml", ".yml",
)


class ApiError(Exception):
    """A failure the interface shows to the person.

    ``kind`` says what went wrong; the server turns it into an HTTP status and
    a ``{"kind", "name", "message"}`` body. Each kind is also its own class,
    because a pywebview bridge would pass the page only the class name.
    """

    kind = "error"

    def to_dict(self):
        return {"kind": self.kind, "name": type(self).__name__, "message": str(self)}


class InvalidInput(ApiError):
    kind = "invalid"


class NotFound(ApiError):
    kind = "not_found"


class NeedsConfiguration(ApiError):
    """A key, model or setting is missing."""
    kind = "configuration"


class RejectedKey(ApiError):
    kind = "rejected_key"


class LocalServerDown(ApiError):
    """Ollama or LM Studio isn't answering."""
    kind = "local_server"


class Unavailable(ApiError):
    """This way of running the app can't do it."""
    kind = "unavailable"


# --- Helpers -----------------------------------------------------------------

def _folder(path=None):
    path = os.path.normpath(path or config.PROJECT_DIR)
    return {"name": os.path.basename(path) or path, "path": path}


def _credential_envs():
    return {c.env for p in providers.PROVIDERS.values() for c in p.credentials}


def _clean_credentials(values):
    """Keep entered values; refuse names that aren't provider credentials."""
    values = values or {}
    unknown = sorted(set(values) - _credential_envs())
    if unknown:
        raise InvalidInput(f"Not a provider setting: {', '.join(unknown)}")
    return {env: value.strip() for env, value in values.items() if value and value.strip()}


def _credential_view(credential):
    saved = os.environ.get(credential.env, "")
    return {
        "env": credential.env,
        "label": credential.label,
        "secret": credential.secret,
        "default": credential.default,
        "saved": bool(saved),
        # Secrets never go to the page; plain settings (URLs, region) do.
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
    """A provider failure as an ApiError, or None if it is something else."""
    if isinstance(error, ApiError):
        return error
    if isinstance(error, providers.ProviderConfigurationError):
        return NeedsConfiguration(str(error))
    if providers.is_rejected_key(error):
        return RejectedKey(str(error))
    if isinstance(error, providers.LocalServerError):
        return LocalServerDown(str(error))
    return None


@contextlib.contextmanager
def _provider_errors():
    try:
        yield
    except Exception as error:
        mapped = _provider_error(error)
        if mapped is None or mapped is error:
            raise
        raise mapped from error


def _without_last_turn(messages):
    """Drop the last question and whatever answered it."""
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return messages[:index]
    return messages


def _answered(messages):
    """The history to send to the model: without questions that got no answer."""
    history = []
    for message in messages:
        if message.get("retry_question"):
            history = _without_last_turn(history)
        else:
            history.append(message)
    return history


def _last_question(messages):
    return next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")


def _answer_message(turn):
    return {
        "role": "assistant",
        "content": turn["text"].strip(),
        "sources": sorted({p["source"] for p in turn["passages"]}),
        "passages": turn["passages"],
    }


def _source(source):
    """A file's path relative to the folder, as the index stores it."""
    source = os.path.normpath((source or "").strip())
    # On Windows, isabs() is False for "\\notes.md" and "C:notes.md", and both
    # would lead outside the folder.
    rooted = os.path.splitdrive(source)[0] or source.startswith(os.sep)
    if not source or source == "." or rooted or source.split(os.sep)[0] == "..":
        raise InvalidInput("Give a file inside the folder.")
    return source


def _existing_file(source):
    """The real path of an indexed-type file that is inside the folder."""
    source = _source(source)
    root = os.path.realpath(config.PROJECT_DIR)
    path = os.path.realpath(os.path.join(root, source))
    if not path.startswith(os.path.join(root, "")):  # a link that leads outside
        raise InvalidInput("Give a file inside the folder.")
    if not os.path.isfile(path) or not path.lower().endswith(SUPPORTED_EXTENSIONS):
        raise NotFound(f"{source} isn't in the folder any more.")
    return path


def _vectorstore():
    from vectorstore import get_vectorstore  # loads Chroma and the embeddings

    return get_vectorstore()


def _answer(question, history):
    from graph import answer_with_citations  # imports LangGraph; kept out of start-up

    return answer_with_citations(question, history)


# --- The API -----------------------------------------------------------------

class Api:
    def __init__(self, choose_folder=None):
        """``choose_folder()`` shows the native picker and returns a path or None."""
        self._choose_folder = choose_folder
        # The server (or a bridge) calls methods from several threads at once.
        self._store_lock = threading.Lock()  # one writer at a time for the JSON files
        self._running = {}                   # conversation id -> the turn being answered

    # --- Status, settings and keys ---------------------------------------

    def status(self):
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

    def get_settings(self):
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

    def save_settings(self, chat_provider, chat_model, embedding, credentials=None):
        if chat_provider not in providers.PROVIDERS:
            raise InvalidInput(f"Unknown chat provider: {chat_provider}")
        if embedding not in providers.embedding_choices():
            raise InvalidInput(f"Unknown embeddings: {embedding}")
        candidate = providers.Settings(chat_provider, (chat_model or "").strip(), embedding)
        if not candidate.chat_model_or_default:
            raise InvalidInput("Choose a chat model.")
        entered = _clean_credentials(credentials)
        missing = [
            c.label for c in providers.missing_credentials(candidate) if c.env not in entered
        ]
        if missing:
            raise InvalidInput("Enter: " + ", ".join(missing))
        if entered:
            providers.save_credentials(entered)
        providers.save_settings(candidate)
        return _settings_view(candidate)

    def save_credentials(self, credentials):
        entered = _clean_credentials(credentials)
        if entered:
            providers.save_credentials(entered)
        return {"saved": sorted(entered)}

    def list_models(self, provider_id):
        if provider_id not in providers.PROVIDERS:
            raise NotFound(f"Unknown provider: {provider_id}")
        return providers.list_chat_models(provider_id)

    # --- Conversations ----------------------------------------------------

    def _messages_or_error(self, thread_id):
        messages = conversations.get_messages(thread_id)
        if messages is None:
            raise NotFound("No such conversation.")
        return messages

    def list_conversations(self):
        return conversations.summaries()

    def create_conversation(self):
        with self._store_lock:
            thread_id = conversations.create()
        return {"id": thread_id}

    def get_conversation(self, thread_id):
        messages = self._messages_or_error(thread_id)
        summary = next(s for s in conversations.summaries() if s["id"] == thread_id)
        return {**summary, "messages": messages}

    def rename_conversation(self, thread_id, name=None):
        self._messages_or_error(thread_id)
        with self._store_lock:
            conversations.rename(thread_id, name)
        return self.get_conversation(thread_id)

    def delete_conversation(self, thread_id):
        with self._store_lock:
            if not conversations.delete(thread_id):
                raise NotFound("No such conversation.")
        return {"deleted": thread_id}

    def ask(self, thread_id, question="", replace=False, turn_id=None,
            on_passages=None, on_token=None):
        """Answer a question in a conversation and save both turns.

        With ``replace``, the last question and its answer make way for this
        one: an edited question, or with no ``question`` the same one again.

        ``on_passages(passages)`` is called when the search is done and
        ``on_token(text)`` for each piece of the answer. ``turn_id`` is a name
        for this question that ``stop`` can use.

        Returns the saved answer. Its ``[1]``, ``[2]`` marks are numbers in
        ``passages``. One that was cut short has ``stopped``. One that failed
        has ``error`` (an ApiError kind) and ``retry_question``, which the
        Streamlit app reads.
        """
        messages = self._messages_or_error(thread_id)
        question = (question or "").strip()
        if replace:
            question = question or _last_question(messages)
            messages = _without_last_turn(messages)
        if not question:
            raise InvalidInput("Ask a question.")

        turn = {
            "id": turn_id, "question": question, "replace": replace,
            "passages": [], "text": "", "stopped": None,
        }
        with self._store_lock:
            if thread_id in self._running:
                raise Unavailable("This conversation is still waiting for an answer.")
            self._running[thread_id] = turn
        try:
            reply = self._reply(turn, _answered(messages), on_passages, on_token)
            with self._store_lock:
                return turn["stopped"] or self._save_turn(thread_id, turn, reply)
        finally:
            with self._store_lock:
                if self._running.get(thread_id) is turn:
                    del self._running[thread_id]

    def stop(self, thread_id, turn_id=None):
        """End the answer being written and save what there is of it.

        With ``turn_id``, only if that is still the question being answered.
        Returns what was saved, or None if there was nothing to stop. The
        request to the provider ends with the next thing the provider sends.
        """
        with self._store_lock:
            turn = self._running.get(thread_id)
            if turn is None or turn_id not in (None, turn["id"]):
                return None
            del self._running[thread_id]
            if turn["text"].strip():
                turn["stopped"] = {**_answer_message(turn), "stopped": True}
            else:
                turn["stopped"] = {
                    "role": "assistant", "content": "Stopped.", "sources": [],
                    "error": "stopped", "retry_question": turn["question"],
                }
            return self._save_turn(thread_id, turn, turn["stopped"])

    def _reply(self, turn, history, on_passages, on_token):
        """The answer to save, or None if it was stopped (``stop`` saved it)."""
        try:
            passages, pieces = _answer(turn["question"], history)
            with contextlib.closing(pieces):  # ends the request when stopped
                with self._store_lock:
                    if turn["stopped"]:
                        return None
                    turn["passages"] = [
                        {**p, "text": p["text"][:SNIPPET_LENGTH]} for p in passages
                    ]
                if on_passages:
                    on_passages(turn["passages"])
                for piece in pieces:
                    with self._store_lock:
                        if turn["stopped"]:
                            return None
                        turn["text"] += piece
                    if piece and on_token:
                        on_token(piece)
            return _answer_message(turn)
        except providers.ModelDeclined as declined:
            return {"role": "assistant", "content": str(declined), "sources": []}
        except Exception as error:
            text = f"I couldn't answer that: {error}"
            if providers.is_rejected_key(error):
                text += " - check the API key in Settings."
            mapped = _provider_error(error)
            return {
                "role": "assistant", "content": text, "sources": [],
                "error": mapped.kind if mapped else "error",
                "retry_question": turn["question"],
            }

    def _save_turn(self, thread_id, turn, reply):
        """Add a question and its reply. Call with the store lock held."""
        messages = conversations.get_messages(thread_id)
        if messages is None:  # deleted while the answer was on its way
            raise NotFound("No such conversation.")
        if turn["replace"]:
            messages = _without_last_turn(messages)
        conversations.set_messages(
            thread_id, [*messages, {"role": "user", "content": turn["question"]}, reply]
        )
        return reply

    # --- Index and documents ---------------------------------------------

    def refresh_index(self):
        with _provider_errors():
            vectorstore = _vectorstore()
            build_index(vectorstore)
            return get_index_status(vectorstore)

    def list_documents(self):
        with _provider_errors():
            data = _vectorstore().get(include=["metadatas"])
        chunks = {}
        for metadata in data.get("metadatas", []):
            if metadata and metadata.get("source"):
                chunks[metadata["source"]] = chunks.get(metadata["source"], 0) + 1
        return {
            "folder": _folder(),
            "documents": [
                {"source": source, "chunks": count} for source, count in sorted(chunks.items())
            ],
            "removed": sorted(load_excluded()),
            "supported_extensions": list(SUPPORTED_EXTENSIONS),
        }

    def search(self, query, k=None):
        """Passages that match ``query``, closest first, without asking the model.

        ``distance`` is the store's own measure: smaller is closer.
        """
        query = (query or "").strip()
        if not query:
            raise InvalidInput("Type something to search for.")
        try:
            k = int(k) if k else config.TOP_K
        except (TypeError, ValueError):
            raise InvalidInput("The number of results must be a number.") from None
        k = max(1, min(k, MAX_SEARCH_RESULTS))
        with _provider_errors():
            found = _vectorstore().similarity_search_with_score(query, k=k)
        return {
            "query": query,
            "results": [
                {
                    "source": document.metadata.get("source"),
                    "chunk_index": document.metadata.get("chunk_index"),
                    "text": document.page_content,
                    "distance": float(distance),
                }
                for document, distance in found
            ],
        }

    def remove_document(self, source):
        """Take a file out of the index and stop indexing it.

        The file stays in the folder; ``restore_document`` brings it back.
        """
        source = _source(source)
        with _provider_errors():
            vectorstore = _vectorstore()
            ids = vectorstore.get(where={"source": source}).get("ids", [])
        indexed = bool(ids)
        if not indexed and not os.path.isfile(os.path.join(config.PROJECT_DIR, source)):
            raise NotFound(f"{source} is not in this folder.")
        with self._store_lock:
            excluded = load_excluded()
            excluded.add(source)
            save_excluded(excluded)
        if ids:
            vectorstore.delete(ids=ids)
        return {"removed": source, "chunks": len(ids)}

    def restore_document(self, source, index=True):
        """Index a removed file again."""
        source = _source(source)
        with self._store_lock:
            excluded = load_excluded()
            if source not in excluded:
                raise NotFound(f"{source} was not removed.")
            excluded.discard(source)
            save_excluded(excluded)
        status = self.refresh_index() if index else None
        return {"restored": source, "index": status}

    def add_files(self, paths, index=True):
        """Copy files into the folder (never overwriting), then index them.

        ``paths`` come from the native file picker or files dropped on the
        window. Nothing is copied unless every file can be.
        """
        if not paths:
            raise InvalidInput("Choose at least one file.")
        problems = []
        for path in paths:
            name = os.path.basename(path)
            if not os.path.isfile(path):
                problems.append(f"{name} (not a file)")
            elif os.path.splitext(name)[1].lower() not in SUPPORTED_EXTENSIONS:
                problems.append(f"{name} (unsupported type)")
        if problems:
            raise InvalidInput("Can't add: " + ", ".join(problems))
        uploads = []
        for path in paths:
            with open(path, "rb") as file:
                uploads.append((os.path.basename(path), file.read()))
        return self.add_uploads(uploads, index=index)

    def add_uploads(self, uploads, index=True):
        """Save ``(name, content)`` pairs into the folder, then index them.

        For files sent by a browser, which has their contents but not their
        paths. Names keep only their last part, so nothing lands outside the
        folder; nothing is saved unless every file is a supported type.
        """
        if not uploads:
            raise InvalidInput("Choose at least one file.")
        names = [os.path.basename(name or "") for name, _ in uploads]
        unsupported = [
            name or "(no name)" for name in names
            if os.path.splitext(name)[1].lower() not in SUPPORTED_EXTENSIONS
        ]
        if unsupported:
            raise InvalidInput("Unsupported file type: " + ", ".join(unsupported))
        saved = [
            os.path.basename(save_upload(name, content))
            for name, (_, content) in zip(names, uploads)
        ]
        status = self.refresh_index() if index else None
        return {"saved": saved, "index": status}

    # --- The computer's own apps -------------------------------------------

    def open_document(self, source):
        """Open a file in its default app; source code is shown in its folder."""
        path = _existing_file(source)
        if path.lower().endswith(OPENABLE_EXTENSIONS):
            native.open_path(path)
            return {"action": "opened"}
        native.reveal_path(path)
        return {"action": "revealed"}

    def reveal_document(self, source):
        """Show a file in Finder, Explorer or the file manager."""
        native.reveal_path(_existing_file(source))
        return {"action": "revealed"}

    def choose_folder(self):
        """Show the native folder picker and switch to the folder chosen.

        ``restarting`` means the server is about to restart on that folder, at
        the same address.
        """
        if self._choose_folder is None:
            raise Unavailable(
                "Choosing a folder needs the app window. Without it, start Local RAG "
                "with --folder PATH."
            )
        try:
            path = self._choose_folder()
        except (OSError, EOFError) as error:
            raise Unavailable("The app window isn't answering.") from error
        if not path:
            return {"folder": None, "restarting": False}
        return {
            "folder": _folder(path),
            "restarting": os.path.normpath(path) != os.path.normpath(config.PROJECT_DIR),
        }

    # --- S3 Vectors backup ------------------------------------------------

    def sync(self, command):
        if command not in SYNC_COMMANDS:
            raise NotFound(f"Unknown command: {command}")
        if not config.S3_VECTOR_BUCKET or not config.S3_VECTOR_INDEX:
            raise NeedsConfiguration("Set S3_VECTOR_BUCKET and S3_VECTOR_INDEX in .env first.")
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
