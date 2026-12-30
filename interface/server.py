# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""Local web server for Local RAG's own interface (replacing Streamlit, #57).

It works the way the Streamlit app did: a server on 127.0.0.1 that the
desktop window loads, and that a browser on this computer can open too. The
routes under ``/api`` call ``interface.api.Api``; everything else serves the
interface's built files from ``web/dist``.

Only this computer can use it:

* It listens on 127.0.0.1 and answers only requests addressed to localhost,
  so a web page can't reach it through DNS rebinding.
* When started with a token, ``/api`` needs it, in the ``X-LocalRAG-Token``
  header or the ``localrag_token_PORT`` cookie. Opening any page with
  ``?token=...`` sets that cookie (HttpOnly, SameSite=Strict) and reloads the
  page without it, so the address the app shows can be pasted into a browser.
  Browsers share cookies between ports, so the name has the port in it: two
  folders open at once don't replace each other's token.
* It refuses requests that a page from another address sends, including other
  ports on this computer, which SameSite lets through.

The desktop app starts it through ``launcher.py`` (``LOCALRAG_UI=web``).

Usage (development):
    LOCALRAG_API_TOKEN=secret python -m interface.server --port 8765
    # then open http://127.0.0.1:8765/?token=secret
"""

import argparse
import asyncio
import json
import mimetypes
import os
import secrets
import threading
import uuid
from typing import Optional
from urllib.parse import urlencode

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse,
)
from pydantic import BaseModel

from interface import launcher_link
from interface.api import Api, ApiError

TOKEN_HEADER = "X-LocalRAG-Token"
TOKEN_COOKIE = "localrag_token"  # plus the port, see cookie_name
TOKEN_QUERY = "token"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "dist")

EVENT_STREAM = "text/event-stream"
DISCONNECT_CHECK_SECONDS = 1  # while waiting for the model, is the page still there?

STATUS_FOR_KIND = {
    "invalid": 422,
    "not_found": 404,
    "configuration": 400,
    "rejected_key": 400,
    "local_server": 502,
    "unavailable": 409,
}

# Python asks the Windows registry, where other programs may have changed these;
# a browser won't run a script that arrives as text/plain.
for _type, _extension in (
    ("text/javascript", ".js"), ("text/css", ".css"),
    ("image/svg+xml", ".svg"), ("font/woff2", ".woff2"),
):
    mimetypes.add_type(_type, _extension)

PLACEHOLDER_PAGE = """<!doctype html>
<meta charset="utf-8">
<title>Local RAG</title>
<p>The Local RAG server is running, but the interface hasn't been built yet
(no <code>web/dist</code>). The API is under <code>/api</code>.</p>
"""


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
    replace: bool = False


# --- Helpers -----------------------------------------------------------------

def _hostname(request):
    host = (request.headers.get("host") or "").lower()
    return host if host.endswith("]") else host.rsplit(":", 1)[0]


def cookie_name(request):
    return f"{TOKEN_COOKIE}_{request.url.port or 80}"


def _from_another_page(request):
    origin = request.headers.get("origin")
    return origin is not None and origin.lower() != (
        f"{request.url.scheme}://{request.headers.get('host', '')}".lower()
    )


def _same(given, token):
    return bool(given) and secrets.compare_digest(given.encode(), token.encode())


def _without_token(request):
    query = [(k, v) for k, v in request.query_params.multi_items() if k != TOKEN_QUERY]
    return request.url.path + ("?" + urlencode(query) if query else "")


def _web_file(web_dir, path):
    """The built file for ``path``, or index.html so the page's own routes work."""
    if not web_dir or not os.path.isdir(web_dir):
        return None
    root = os.path.realpath(web_dir)
    candidate = os.path.realpath(os.path.join(root, path))
    if candidate.startswith(root + os.sep) and os.path.isfile(candidate):
        return candidate
    index = os.path.join(root, "index.html")
    return index if os.path.isfile(index) else None


async def _answer_events(api, thread_id, body, request):
    """Server-sent events for one question: ``sources`` (the passages, after the
    search), ``token`` for each piece of the answer, then ``done`` with the
    saved answer or ``error``. If the page goes away, the answer is stopped.
    """
    loop = asyncio.get_running_loop()
    events = asyncio.Queue()
    turn_id = uuid.uuid4().hex

    def send(event, data):
        try:
            loop.call_soon_threadsafe(events.put_nowait, (event, data))
        except RuntimeError:  # the server is shutting down
            pass

    def work():
        try:
            send("done", api.ask(
                thread_id, body.question, body.replace, turn_id,
                on_passages=lambda passages: send("sources", passages),
                on_token=lambda text: send("token", text),
            ))
        except ApiError as error:
            send("error", error.to_dict())
        except Exception as error:
            send("error", {"kind": "error", "message": str(error)})

    threading.Thread(target=work, name="answer", daemon=True).start()
    event = None
    try:
        while event not in ("done", "error"):
            try:
                event, data = await asyncio.wait_for(events.get(), DISCONNECT_CHECK_SECONDS)
            except asyncio.TimeoutError:
                if await request.is_disconnected():
                    return
                continue
            yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
    finally:
        if event not in ("done", "error"):
            # In a thread: it waits for a lock, and nothing can be awaited here
            # when the page going away is what ended this.
            threading.Thread(target=api.stop, args=(thread_id, turn_id), daemon=True).start()


# --- The app -----------------------------------------------------------------

def create_app(token=None, web_dir=WEB_DIR, api=None):
    """Build the server. Without a token, only the localhost check applies."""
    api = api or Api()
    app = FastAPI(title="Local RAG", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        if _hostname(request) not in LOCAL_HOSTS:
            return JSONResponse({"detail": "Local RAG only answers on localhost."}, 403)
        if _from_another_page(request):
            return JSONResponse({"detail": "Local RAG only answers its own page."}, 403)
        if not token:
            return await call_next(request)

        given = request.query_params.get(TOKEN_QUERY)
        if given is not None and request.method == "GET":
            if not _same(given, token):
                return JSONResponse({"detail": "Wrong token."}, 401)
            response = RedirectResponse(_without_token(request), 303)
            response.set_cookie(
                cookie_name(request), token, httponly=True, samesite="strict", path="/"
            )
            return response

        path = request.url.path
        if path.startswith("/api/") and path != "/api/health":
            sent = request.headers.get(TOKEN_HEADER) or request.cookies.get(cookie_name(request))
            if not _same(sent, token):
                return JSONResponse({"detail": "Missing or wrong token."}, 401)
        return await call_next(request)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError):
        return JSONResponse(error.to_dict(), STATUS_FOR_KIND.get(error.kind, 500))

    # --- Health, status, settings and keys --------------------------------

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/status")
    def status():
        return api.status()

    @app.get("/api/settings")
    def get_settings():
        return api.get_settings()

    @app.put("/api/settings")
    def save_settings(body: SettingsIn):
        return api.save_settings(
            body.chat_provider, body.chat_model, body.embedding, body.credentials
        )

    @app.put("/api/credentials")
    def save_credentials(body: CredentialsIn):
        return api.save_credentials(body.credentials)

    @app.get("/api/providers/{provider_id}/models")
    def list_models(provider_id: str):
        return api.list_models(provider_id)

    # --- Conversations ----------------------------------------------------

    @app.get("/api/conversations")
    def list_conversations():
        return api.list_conversations()

    @app.post("/api/conversations")
    def create_conversation():
        return api.create_conversation()

    @app.get("/api/conversations/{thread_id}")
    def get_conversation(thread_id: str):
        return api.get_conversation(thread_id)

    @app.patch("/api/conversations/{thread_id}")
    def rename_conversation(thread_id: str, body: RenameIn):
        return api.rename_conversation(thread_id, body.name)

    @app.delete("/api/conversations/{thread_id}")
    def delete_conversation(thread_id: str):
        return api.delete_conversation(thread_id)

    @app.post("/api/conversations/{thread_id}/ask")
    def ask(thread_id: str, body: AskIn, request: Request):
        if EVENT_STREAM not in request.headers.get("accept", ""):
            return api.ask(thread_id, body.question, body.replace)
        return StreamingResponse(
            _answer_events(api, thread_id, body, request),
            media_type=EVENT_STREAM,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/conversations/{thread_id}/stop")
    def stop(thread_id: str):
        return api.stop(thread_id)

    # --- Index, documents and search -------------------------------------

    @app.post("/api/index/refresh")
    def refresh_index():
        return api.refresh_index()

    @app.get("/api/documents")
    def list_documents():
        return api.list_documents()

    @app.post("/api/documents")
    def add_documents(files: list[UploadFile] = File(...), index: bool = True):
        uploads = [(file.filename, file.file.read()) for file in files]
        return api.add_uploads(uploads, index=index)

    @app.delete("/api/documents/{source:path}")
    def remove_document(source: str):
        return api.remove_document(source)

    @app.post("/api/documents/{source:path}/restore")
    def restore_document(source: str, index: bool = True):
        return api.restore_document(source, index=index)

    @app.post("/api/documents/{source:path}/open")
    def open_document(source: str):
        return api.open_document(source)

    @app.post("/api/documents/{source:path}/reveal")
    def reveal_document(source: str):
        return api.reveal_document(source)

    @app.post("/api/folder/choose")
    def choose_folder():
        return api.choose_folder()

    @app.get("/api/search")
    def search(q: str = "", k: Optional[int] = None):
        return api.search(q, k)

    # --- S3 Vectors backup ------------------------------------------------

    @app.post("/api/sync/{command}")
    def sync(command: str):
        return api.sync(command)

    # --- The interface itself ----------------------------------------------

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown_api(rest: str):
        return JSONResponse({"detail": "Not found."}, 404)

    @app.get("/{path:path}")
    def page(path: str):
        file = _web_file(web_dir, path)
        return FileResponse(file) if file else HTMLResponse(PLACEHOLDER_PAGE)

    return app


def run(port):
    """Serve until the process ends, with the token and link the launcher set."""
    import uvicorn

    # Taken out of the environment so programs this one starts don't get it.
    token = os.environ.pop(launcher_link.TOKEN_ENV, None) or None
    link_port = os.environ.pop(launcher_link.PORT_ENV, None)
    choose_folder = None
    if token and link_port:
        def choose_folder():
            return launcher_link.choose_folder(int(link_port), token)

    uvicorn.run(
        create_app(token, api=Api(choose_folder)),
        host="127.0.0.1",
        port=port,
        access_log=False,  # it would write the ?token= address to server.log
        log_config=None,   # uvicorn's own needs a console; a windowed app has none
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    print(f"Local RAG server on http://127.0.0.1:{args.port}", flush=True)
    run(args.port)


if __name__ == "__main__":
    main()
