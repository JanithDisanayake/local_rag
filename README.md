# Local RAG

A local-first tool for chatting with a folder of documents. Put the app inside
any folder and open it: it indexes the documents in that folder (and its
subfolders) into a local Chroma database, then answers questions about them.

This is a source-available, bring-your-own-key tool. Your documents and
Bedrock credentials stay on your machine unless you choose to use the optional
cloud vector store. The app reads files locally and does not grant Bedrock
access to your directory. During indexing, each supported document chunk is
sent to Bedrock for embeddings; retrieved chunks are sent again when
generating an answer. Review your data policy before indexing sensitive
content.

Supports `.html`, `.htm`, `.txt`, `.md`, `.pdf`, `.docx` anywhere in the
project, recursively.

## Desktop app (Windows, macOS, Linux)

1. Download the ZIP for your system from the GitHub release and extract it.
2. Move the app into the folder you want to chat with:
   - Windows / Linux: move the whole `LocalRAG` folder there.
   - macOS: drag `LocalRAG.app` there **in Finder** (see the macOS note below).
3. Open it (`LocalRAG.exe`, `LocalRAG`, or `LocalRAG.app`). The first time,
   it asks which AI service to use and for its key (see **AI providers**
   below). Keys are saved for your user account, so other folders don't ask
   again.
4. It indexes the folder's documents and opens the chat in its own window.

```
Reports/                  <- the folder being indexed
 ├── LocalRAG/            <- the app (Windows/Linux), or LocalRAG.app (macOS)
 ├── .localrag/           <- created automatically: Chroma index, chat history
 ├── q3-summary.pdf
 └── notes/plan.docx
```

Each folder gets its own index in a hidden `.localrag/` folder, so a copy of
the app in another folder has its own documents and history, and moving the
folder keeps its index. The app's own files and `.localrag/` are never
indexed. If the folder isn't writable, the index is kept in your user's
app-data folder instead.

**Adding documents later:** drop files into the folder and click refresh
(the ⟳ button) in the sidebar, or use **Add documents** in the sidebar to
upload files: they are copied into the folder (never overwriting an existing
file) and indexed straight away. Refreshing only re-embeds new or changed
files, and removes files that were deleted.

The window's **Local RAG** menu opens the indexed folder, the data folder, or
the chat in your browser. The server log is `.localrag/server.log`. Set
`LOCAL_RAG_DOCUMENTS_DIR` or `LOCAL_RAG_DATA_DIR` to override either location.

Platform notes:

- **macOS:** the release build isn't signed, so the first time, right-click the
  app and choose **Open**. Move it with Finder before opening it: a downloaded
  app opened where it was unzipped runs from a temporary copy (App
  Translocation) and can't see its folder; Local RAG tells you if that
  happens. The CI build is for Apple silicon.
- **Windows:** uses Edge WebView2, which ships with Windows 10 and 11.
- **Linux:** uses Qt WebEngine, bundled with the app. If no window can be
  created, the app opens in your browser instead.

## AI providers

Pick the service in the app: on first start, or later under **AI provider**
in the sidebar. There are two choices:

- **Chat provider and model** write the answers: **Roar AI** (the default),
  **Claude (Anthropic)**, **ChatGPT (OpenAI)** or **AWS Bedrock**. The model
  list comes from your account where the service publishes one; you can also
  type any model ID.
- **Embeddings** turn your documents into vectors for search: Roar AI or
  OpenAI `text-embedding-3-small`/`-large`, Bedrock Titan, or **On this
  computer**, a small local model (all-MiniLM-L6-v2, downloaded once, about
  80 MB) that needs no key and keeps your documents on your machine during
  indexing. Anthropic has no embeddings API, so Claude users pick one of the
  others.

| Provider | What you enter |
|---|---|
| Roar AI | API key and base URL from your Roar AI account (OpenAI-compatible) |
| Claude (Anthropic) | Anthropic API key |
| ChatGPT (OpenAI) | OpenAI API key |
| AWS Bedrock | Bedrock API key and region |

Keys are stored in a `.env` file in your user's config folder, readable only
by you. Each embedding model has its own index, so switching embeddings
builds a new index for the folder and switching back reuses the old one.
Answers are streamed from Roar AI, OpenAI and Claude. Claude Opus, Sonnet and
Fable models use Anthropic's server-side refusal fallback.

## Source files

- `config.py` — every setting, in one place (models, chunk size, paths)
- `providers.py` — the only file that talks to AI services (chat + embeddings)
- `indexer.py` — reads project files, chunks them, stores them in Chroma
- `ingest.py` — manually rebuild the index (run after editing project files)
- `chat.py` — chat loop; builds the index automatically the first time
- `app.py` — the Streamlit interface
- `launcher.py` — desktop launcher: native window plus background server
- `build.py` — packages the desktop app with PyInstaller
- `pgvector_sync.py` — mirror the Chroma index to a hosted Postgres + pgvector database (e.g. a Roar AI database)
- `service.py` — Kavi service mode: the index as a multi-tenant HTTP service
- `.env.example` — template for your Bedrock API key; copy to `.env` and fill in
- `.gitignore` — keeps credentials and generated data out of version control

## 1. Running from source

Like the app, a source checkout indexes the folder it sits in, so clone it as
a hidden `.local_rag/` folder inside the folder to index. Its own data goes
in `.local_rag/data/`. Set `LOCAL_RAG_DOCUMENTS_DIR` to index another folder.

## 2. Setup

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Then start the desktop window, or use `--browser` to open it in your browser:

```bash
python launcher.py
```

### Building the desktop app

```bash
pip install -r requirements-dev.txt
python build.py
```

This writes `dist/LocalRAG.app` on macOS or the portable `dist/LocalRAG/`
folder on Windows and Linux, plus `dist/LocalRAG-<platform>.zip`. PyInstaller
can't cross-compile, so build on each system you want to support.

The GitHub Actions workflow in `.github/workflows/build-release.yml` runs the
tests and builds all three on native runners. Run it manually, or push a tag
such as `v1.0.0` to create a GitHub release with the three ZIP files.

## 3. AWS Bedrock setup (optional)

Only needed if you choose AWS Bedrock. This uses a **Bedrock API key** (bearer token) instead of a full IAM access
key/secret pair - simpler to set up, and it can only call Bedrock/Bedrock
Runtime actions, nothing else in your account.

1. In the Bedrock console: **Model access** → request access to Titan Text
   Embeddings V2 and the Claude model you want to use.
2. In the Bedrock console: **API keys** → generate a key (short-term,
   12 hours, is the safer choice; long-term is fine for personal exploration).
3. The desktop app asks for the key on first start. From source you can
   also copy `.env.example` to `.env` in the checkout and paste your key in:
   ```bash
   cp .env.example .env
   ```
   ```
   AWS_BEARER_TOKEN_BEDROCK=your-bedrock-api-key-here
   AWS_REGION=us-east-1
   ```
   `.env` is gitignored, so the key never gets committed. `config.py` loads
   it automatically, and boto3 picks it up from there - no `aws configure`,
   no access key/secret needed.
       For S3 Vectors sync, also add `S3_VECTOR_BUCKET` and `S3_VECTOR_INDEX` to
       `.env`. The Streamlit app uses these values for its sidebar sync buttons.
       `CHROMA_DIR` and `COLLECTION_NAME` stay fixed in `config.py` so chat and
       sync always use the same local collection.
4. Confirm your model IDs. Bedrock API keys don't cover the CLI's
   `list-foundation-models`/`list-inference-profiles` commands (those need
   separate IAM credentials), so the easiest way is to check directly in the
   Bedrock console: **Model catalog** for the embedding model ID, and
   **Cross-region inference** for the chat model's inference profile ID.
   Many current Claude models need an inference profile ID
   (e.g. `us.anthropic.claude-sonnet-4-6`) rather than the bare model ID -
   set whichever one you want in `config.py` (`CHAT_MODEL_ID`).

## 4. Just chat

```bash
python chat.py
```

That's it - one command. First run detects there's no index yet, builds one
from your project files, then drops you into the chat. Every run after that
just chats.

## 5. Refresh after editing the project

```bash
python ingest.py
```

Same file path always gets the same chunk ID, so this overwrites old chunks
for changed files instead of duplicating them. To start completely fresh,
delete the `chroma_db` folder inside the data folder (`.localrag/` for the
app, `data/` from source) and refresh again. In the app, use the sidebar's
refresh button after changing files in the folder.

## Tuning

Everything adjustable lives in `config.py`:

- `CHUNK_SIZE` / `CHUNK_OVERLAP` — bigger chunks give more context per
  retrieval but are less precise; smaller chunks are more precise but may
  lose context. 1000/150 is a reasonable starting point.
- `TOP_K` — how many chunks get retrieved per question.
- `CHAT_MODEL_ID` — swap in a cheaper/faster model if cost matters more
  than answer quality.

To exclude more files or folders (e.g. build output, `.git`), add them to
`EXCLUDE_DIRS` / `EXCLUDE_FILES` at the top of `indexer.py`.

## Kavi service mode

`service.py` runs Local RAG as an HTTP service for the Kavi platform: many
organizations ("tenants") share one index, and every search is restricted to
one tenant and to the document versions the caller names, so one
organization's content never answers another's users. The desktop app is
unchanged.

| Endpoint | What it does |
|---|---|
| `POST /ingest` | Index one document version in the background, then POST the result to `callback` |
| `POST /remove` | Delete one document version from Chroma and the hosted database |
| `POST /search` | Nearest chunks for `query`, limited to `tenant` + `versionIds`, at or above `threshold` |
| `GET /health` | Liveness, and whether searches read Chroma or pgvector |

Every request needs the header `x-api-key: $KAVI_SERVICE_KEY` (unset key =
every request refused). `/ingest` body:

```json
{ "tenant": "esoft", "resourceId": 4, "versionId": 9, "version": 2, "title": "Grade 5 Science",
  "type": "pdf", "contentUrl": "https://portal/api/rumi/versions/9/content", "url": null,
  "metadata": { "programme": "...", "subject": "...", "level": "...", "language": "en" },
  "callback": "https://portal/api/rumi/versions/status" }
```

The service downloads `contentUrl` (with the same key) or the public web page
`url`, reads it page by page, keeps chapter/unit headings, flags documents with
almost no text as `NeedsOCR`, chunks and embeds it, and calls back with
`{tenant, versionId, status: Processed|Failed|NeedsOCR, chunks, pages, chapters, preview, error}`.
`contentUrl` and `callback` must be on `KAVI_ADMIN_URL`; web pages must
resolve to public addresses.

Chunks are stored in Chroma (as the desktop app does) and, when
`DATABASE_URL` is set, mirrored to Postgres + pgvector; searches then read the
hosted copy. `/search` returns
`{chunks: [{content, title, version, versionId, page, chapter, score}]}` with a
cosine `score` between 0 and 1.

When the database belongs to another app that alone holds its credentials (a Roar AI
app database is injected into its own app only), set `RUMI_STORE_URL` instead of
`DATABASE_URL`: the service then sends finished chunks to Rumi's key-protected
`/api/kavi/store` API, and Rumi writes and searches them in its own database
(`hosted_store.py` holds both backends).

Settings (environment): `KAVI_SERVICE_KEY`, `KAVI_ADMIN_URL`, `DATABASE_URL` or `RUMI_STORE_URL`,
`ROAR_API_KEY`, `ROAR_BASE_URL`, `KAVI_EMBEDDING` (default
`roar:text-embedding-3-small`), `LOCAL_RAG_DATA_DIR`, `PORT`,
`MIN_CHARS_PER_PAGE`, `MAX_DOWNLOAD_BYTES`.

```bash
uvicorn service:app --port 8600          # or: python service.py
python pgvector_sync.py setup            # once per database (the service also runs it at startup)
python pgvector_sync.py status
```

**On Roar AI:** deploy this repository (the `Procfile` starts the service),
add a database to the app, check that `CREATE EXTENSION vector` succeeds
there, and set the variables above. Roar injects `DATABASE_URL` into the app
and never shows it, so run `pgvector_sync.py` inside the deployed app.

## Development

Run the offline test suite from this directory:

```bash
python -m unittest discover -s tests -v
```

The tests do not call AWS or require a Bedrock key. The pgvector tests run
when `TEST_DATABASE_URL` points at a disposable database with pgvector
available; otherwise they are skipped. Use `.env.example` as the
template for local credentials, and never commit `.env`.

## Licensing and commercial use

Individuals may use and modify this project for personal, educational, and
other non-commercial purposes under the [Personal Use License](LICENSE).

Businesses and organizations need a separate commercial license for internal
use, redistribution, private hosting, SaaS, embedding, resale, or
white-labeling. See [LICENSE-COMMERCIAL.md](LICENSE-COMMERCIAL.md) for the
commercial licensing policy.

This project is source-available, not OSI-approved open source. Hosted
operation, private AWS/VPC deployments, support, and custom integrations may
be offered under commercial agreements.

Bug reports, documentation improvements, tests, and small features are
welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md)
before opening an issue.
