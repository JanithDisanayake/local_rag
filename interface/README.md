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
  conversations.py  Saved conversations (JSON files), shared with app.py
                    until the Streamlit app is removed.
web/                The page itself (#59), built into web/dist. Not yet added.
tests/
  test_interface_api.py     what each Api method does
  test_interface_server.py  access rules, and that each route reaches Api
```

The layers only point one way: `server.py` → `api.py` → the core modules
(`config`, `providers`, `indexer`, `vectorstore`, `graph`). `api.py` must not
import FastAPI, so the same class works behind another transport.

## Run it (development)

```bash
LOCALRAG_API_TOKEN=secret python -m interface.server --port 8765
```

Open `http://127.0.0.1:8765/?token=secret`. The token is swapped for an
HttpOnly cookie and dropped from the address. `GET /api/health` needs no
token, so a launcher can wait for start-up.

The desktop app still starts Streamlit; switching `launcher.py` and
`build.py` over to this server is #62.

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
| `POST /api/conversations/{id}/ask` | `ask` |
| `POST /api/index/refresh` | `refresh_index` |
| `GET /api/documents` | `list_documents` |
| `POST /api/documents` (multipart `files`) | `add_uploads` |
| `DELETE /api/documents/{source}` | `remove_document` |
| `POST /api/documents/{source}/restore` | `restore_document` |
| `GET /api/search?q=&k=` | `search` |
| `POST /api/sync/{setup,status,backup,restore}` | `sync` |

`Api.add_files` (by path) has no route: a browser sends file contents, not
paths. It stays for a native file picker.

Errors come back as `{"kind", "name", "message"}` with status 422 (`invalid`),
404 (`not_found`), 400 (`configuration`, `rejected_key`) or 502
(`local_server`).
