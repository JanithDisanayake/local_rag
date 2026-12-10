# 0001: The interface talks to Python through a local server

- Status: accepted
- Date: 2026-12-09
- Issues: #57 (own interface), #58 (Python API), #62 (desktop launcher)

## Context

Local RAG is replacing its Streamlit page with its own interface (#57),
because Streamlit can't be styled or laid out freely. The page needs a way to
call Python: conversations, asking, settings and keys, the index, documents,
search and S3 Vectors backup.

## Options

**A. Direct bridge.** The desktop window hands an `Api` object to pywebview
as `js_api`; the page calls `window.pywebview.api.ask(...)`. No server, port
or token, and nothing else on the computer can reach it. But the interface
only works inside the desktop window.

**B. Local server.** A FastAPI server on 127.0.0.1 (like Streamlit's) with a
per-launch token and a localhost Host check. The desktop window loads it, and
a browser on the same computer can open it too. Costs a port, a token and a
second process, as Streamlit already does.

## Decision

**B, the local server.** Being able to open the app in a browser, as with
Streamlit, matters more than avoiding the server.

The same day A was chosen first and then reversed. The A work is kept on the
branch `archive/option-a-js-bridge` (commits `7b63087` and `0fef1dc`); this
branch was rebuilt from it, so `Api` is the same class in both.

## Consequences

- `interface/api.py` holds `Api`, with no HTTP in it; `interface/server.py`
  puts it behind `/api/*` routes. Both are tested separately.
- Browsers upload file contents, so `Api.add_uploads` takes `(name, bytes)`
  pairs; `Api.add_files` (by path) is kept for a native picker.
- The launcher (#62) starts this server instead of Streamlit and waits for
  `GET /api/health`; the window opens `http://127.0.0.1:PORT/?token=...`,
  which sets an HttpOnly, SameSite=Strict cookie.
- Kavi's RAG service (#52) is unaffected: it is a separate server; both share
  the core modules (#69).

## Switching back to A

1. `git log archive/option-a-js-bridge` shows the bridge version.
2. In the launcher, create the window with `js_api=Api()` and load the built
   page as a file instead of starting the server.
3. `interface/server.py` and its tests can then be deleted; `Api` needs no
   change (its errors already carry the class name pywebview passes on).
4. The page swaps `fetch('/api/...')` for `window.pywebview.api.<method>(...)`,
   one call per route in `interface/README.md`.
