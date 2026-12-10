# interface/

Local RAG's own interface, replacing the Streamlit app (#57). It runs the way
Streamlit did: a local web server that the desktop window loads and that a
browser on the same computer can open too. Why it is a server and not a
direct bridge: [docs/decisions/0001-interface-local-server.md](../docs/decisions/0001-interface-local-server.md).

```
interface/
  api.py            Api: everything the interface can do, as plain Python.
                    No HTTP. Returns JSON-ready dicts; raises ApiError kinds.
  server.py         FastAPI app over Api: /api/* routes, token and localhost
                    checks, serves the built page from web/dist.
  launcher_link.py  How the server asks the window process for the folder picker.
  native.py         Open a file, or show it in Finder / Explorer.
  conversations.py  Saved conversations (JSON files), shared with app.py
                    until the Streamlit app is removed.
web/                The page itself (React), built into web/dist. See web/README.md.
tests/
  test_interface_api.py     what each Api method does
  test_interface_server.py  access rules, and that each route reaches Api
```

The layers only point one way: `server.py` → `api.py` → the core modules
(`config`, `providers`, `indexer`, `vectorstore`, `graph`). `api.py` must not
import FastAPI, so the same class works behind another transport.

## Run it

The desktop app starts Streamlit unless `LOCALRAG_UI=web` is set (until #66):

```bash
LOCALRAG_UI=web python launcher.py
```

`launcher.py` starts the server in a second process on a free 127.0.0.1 port
with a new token, waits for `GET /api/health`, and opens the window on it.
**Local RAG → Open in browser** opens the same address in a browser;
`--browser`, or a computer with no webview, uses only the browser. The server
stops when the window closes. Switching folders restarts the server at the
same address with the same token, so an open browser tab only needs a reload.

The server alone, for development:

```bash
LOCALRAG_API_TOKEN=secret python -m interface.server --port 8765
```

Open `http://127.0.0.1:8765/?token=secret`. The token is swapped for an
HttpOnly cookie and dropped from the address. `GET /api/health` needs no
token, so a launcher can wait for start-up.

Browsers share cookies between ports, so the cookie is named after the port
(`localrag_token_8765`), and requests from pages on any other address,
including other local ports, are refused.

## Routes

| Route | Api method |
| --- | --- |
| `GET /api/health` | (none, start-up check) |
| `GET /api/status` | `status` |
| `GET` / `PUT /api/settings` | `get_settings` / `save_settings` |
| `PUT /api/credentials` | `save_credentials` |
| `GET /api/providers/{id}/models` | `list_models` |
| `GET` / `POST /api/conversations` | `list_conversations` / `create_conversation` |
| `GET` / `PATCH` / `DELETE /api/conversations/{id}` | `get_conversation` / `rename_conversation` / `delete_conversation` |
| `POST /api/conversations/{id}/ask` | `ask` (`replace: true` puts this question in place of the last one; without a `question` it asks the last one again) |
| `POST /api/conversations/{id}/stop` | `stop` (end the answer; what there is of it is saved) |
| `POST /api/index/refresh` | `refresh_index` |
| `GET /api/documents` | `list_documents` |
| `POST /api/documents` (multipart `files`) | `add_uploads` |
| `DELETE /api/documents/{source}` | `remove_document` |
| `POST /api/documents/{source}/restore` | `restore_document` |
| `POST /api/documents/{source}/open` | `open_document` (source code is revealed, not opened: its default app may run it) |
| `POST /api/documents/{source}/reveal` | `reveal_document` |
| `POST /api/folder/choose` | `choose_folder` (the native picker, in the app window; when it answers `restarting: true`, wait for `/api/health` and reload) |
| `GET /api/search?q=&k=` | `search` |
| `POST /api/sync/{setup,status,backup,restore}` | `sync` |

With `Accept: text/event-stream`, `ask` sends the answer as it is written:
`sources` (the passages, after the search), `token` (a piece of text), then
`done` (the saved answer) or `error`. If the page goes away, the answer is
stopped and what there is of it is saved.

`Api.add_files` (by path) has no route: a browser sends file contents, not
paths. It stays for a native file picker.

Errors come back as `{"kind", "name", "message"}` with status 422 (`invalid`),
404 (`not_found`), 400 (`configuration`, `rejected_key`), 409 (`unavailable`,
e.g. choosing a folder without the app window) or 502 (`local_server`).
