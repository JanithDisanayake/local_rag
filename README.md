# Local RAG

A local-first tool for chatting with a folder of documents. Put the app inside
any folder and open it: it indexes the documents in that folder (and its
subfolders) into a local Chroma database, then answers questions about them.

[![CI](https://github.com/JanithDisanayake/local_rag/actions/workflows/build-release.yml/badge.svg)](https://github.com/JanithDisanayake/local_rag/actions/workflows/build-release.yml)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

Local RAG is free, open-source software (AGPL-3.0-or-later) that brings your
own AI key: use Roar AI, Claude, ChatGPT or AWS Bedrock, with no subscription.
Or run it **fully offline** with a model on your own computer through Ollama
or LM Studio: then nothing leaves your machine.

**What leaves your computer:** the app reads your files locally and never
gives an AI service access to your folder. Text is sent only to the
providers you choose: document chunks to the embeddings provider while
indexing (nothing, if you pick the on-device embeddings), and the passages
relevant to each question to the chat provider. Review your provider's data
policy before indexing sensitive content. In offline mode (see below), both
happen on your computer and nothing is sent anywhere.

Reads these files anywhere in the folder, recursively:

- Documents: `.pdf`, `.docx` (with tables), `.rtf`, `.odt`, `.txt`, `.md`, `.html`
- Spreadsheets: `.xlsx`, `.ods`, `.csv`, `.tsv`
- Slides: `.pptx` (with speaker notes), `.odp`
- Data and code: `.json`, `.yaml`, `.xml`, `.toml`, `.ini`, `.log`, `.sql`,
  `.py`, `.js`, `.ts`, `.java`, `.go`, `.sh` and other common source files

Not read: images and scanned PDFs (no OCR), audio and video, old binary
`.doc`/`.xls`/`.ppt` files, and archives. A file that can't be opened is
skipped and the rest of the folder is still indexed.

## Desktop app (Windows, macOS, Linux)

There are two ways to use it, and you can mix them:

**Install it (macOS).** Download `LocalRAG-macos.dmg` from the GitHub
release, open it and drag **LocalRAG** to **Applications**, like any Mac app.
On first start it asks which folder to chat with; it remembers the folder,
and **Local RAG → Choose folder…** switches to another one.

**Copy it into a folder (all systems).** Put the app inside the folder you
want to chat with and it indexes that folder, no questions asked. Copy it
into as many folders as you like:

1. Get the app: the `.zip` for Windows or Linux from the GitHub release
   (extract it), or on a Mac copy `LocalRAG.app` from the disk image or from
   Applications (hold ⌥ Option while dragging in Finder to copy).
2. Move it into the folder:
   - Windows / Linux: move the whole `LocalRAG` folder there.
   - macOS: put `LocalRAG.app` there **with Finder**.
3. Open it (`LocalRAG.exe`, `LocalRAG`, or `LocalRAG.app`).

Either way, the window title and the sidebar show the name of the folder
being indexed. The first time, the app asks which AI service to use and for
its key (see **AI providers** below). Keys are saved for your user account,
so other folders don't ask again.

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

**Adding documents later:** open the folder button at the top right of the
window. Drop files into the folder and click refresh (the ⟳ button) there, or
use **Add documents** to upload files: they are copied into the folder (never overwriting an existing
file) and indexed straight away. Refreshing only re-embeds new or changed
files, and removes files that were deleted.

The window's **Local RAG** menu chooses another folder, opens the indexed
folder or the data folder, or opens the chat in your browser. The server log is `.localrag/server.log`. Set
`LOCAL_RAG_DOCUMENTS_DIR` or `LOCAL_RAG_DATA_DIR` to override either location.

Platform notes:

- **macOS:** release builds are signed with a Developer ID and notarized by
  Apple, so they open normally. If an older or self-built copy shows
  "Apple could not verify…", click **Done**, then go to **System Settings →
  Privacy & Security** and click **Open Anyway**. An app that runs from
  Applications, from the disk image, or straight from Downloads asks for a
  folder instead of indexing the folder around it. The CI build is for
  Apple silicon.
- **Windows:** uses Edge WebView2, which ships with Windows 10 and 11.
- **Linux:** uses Qt WebEngine, bundled with the app. If no window can be
  created, the app opens in your browser instead.

## AI providers

Pick the service in the app: on first start, or later under **AI provider
and keys** in the folder button at the top right. There are two choices:

- **Chat provider** writes the answers: **Roar AI** (the default),
  **Claude (Anthropic)**, **ChatGPT (OpenAI)**, **AWS Bedrock**, or **On this
  computer** (a local model through Ollama or LM Studio). Switch between that
  provider's models with the picker under the chat box, as in other chat apps.
  The list comes from your account or local server where it publishes one;
  you can also type any model ID.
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
| On this computer | Nothing, unless your local server uses another address |

Keys are stored in a `.env` file in your user's config folder, readable only
by you. Each embedding model has its own index, so switching embeddings
builds a new index for the folder and switching back reuses the old one.
Answers are streamed from Roar AI, OpenAI and Claude. Claude Opus, Sonnet and
Fable models use Anthropic's server-side refusal fallback.

### Offline mode

To answer questions with no internet and no key, run a model on your own
computer:

1. Install [Ollama](https://ollama.com) or [LM Studio](https://lmstudio.ai)
   and download a chat model there, for example `ollama pull llama3.2`.
   Smaller models (3-8B) run on most laptops; larger ones answer better but
   need more memory.
2. In Local RAG, under **AI provider and keys** (folder button, top right), choose **On this computer (Ollama, LM
   Studio)** as the chat provider and **On this computer** for embeddings.
3. Leave the address as `http://localhost:11434/v1` for Ollama, or use
   `http://localhost:1234/v1` for LM Studio (start its server first). Any other
   OpenAI-compatible local server works too.

The app says **Fully offline** when both choices run locally. The first index
needs the internet once to download the small search model (about 80 MB);
after that, indexing and chat work without a connection. Local models are
slower and usually less accurate than the online ones, especially on long or
tricky questions.

## Source files

- `config.py` — every setting, in one place (models, chunk size, paths)
- `providers.py` — the only file that talks to AI services (chat + embeddings)
- `indexer.py` — reads project files, chunks them, stores them in Chroma
- `ingest.py` — manually rebuild the index (run after editing project files)
- `chat.py` — chat loop; builds the index automatically the first time
- `app.py` — the Streamlit interface
- `launcher.py` — desktop launcher: native window plus background server
- `build.py` — packages the desktop app with PyInstaller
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

This writes `dist/LocalRAG.app` plus the `dist/LocalRAG-macos.dmg` installer
on macOS, or the portable `dist/LocalRAG/` folder on Windows and Linux, plus
`dist/LocalRAG-<platform>.zip`. PyInstaller
can't cross-compile, so build on each system you want to support.

The GitHub Actions workflow in `.github/workflows/build-release.yml` runs the
tests and builds all three on native runners. Run it manually, or push a tag
such as `v1.0.0` to create a GitHub release with the three ZIP files.

### Signing and notarizing the macOS build

Without a Developer ID signature and Apple's notarization, macOS blocks the
downloaded app ("Apple could not verify…"). `build.py` signs and notarizes it
when these environment variables are set, and the workflow sets them from
these repository secrets:

| Secret | What it is |
| --- | --- |
| `MACOS_CERTIFICATE_P12_BASE64` | Your own (personal team) **Developer ID Application** certificate and private key, exported from Keychain Access as `.p12`, then `base64 -i cert.p12 \| pbcopy` |
| `MACOS_CERTIFICATE_PASSWORD` | The password you gave the `.p12` export |
| `APPLE_API_KEY_P8` | Full text of an App Store Connect API key (`AuthKey_XXXX.p8`): **Users and Access → Integrations → App Store Connect API**, role **Developer** |
| `APPLE_API_KEY_ID` | That key's Key ID |
| `APPLE_API_ISSUER_ID` | The Issuer ID shown above the keys list |

Create the certificate at
[developer.apple.com/account/resources/certificates](https://developer.apple.com/account/resources/certificates)
(type **Developer ID Application**) if you don't have one.

The secrets are managed with Terraform in `infra/github/`. Keep the `.p12`
and `.p8` files in `infra/github/secrets/` and the other values in
`infra/github/terraform.tfvars`; both are gitignored:

```bash
cd infra/github
mkdir -p secrets && mv ~/Downloads/Certificates.p12 ~/Downloads/AuthKey_*.p8 secrets/
cp terraform.tfvars.example terraform.tfvars   # .p12 password, key IDs
export GITHUB_TOKEN=$(gh auth token)
terraform init
terraform apply
```

The `notary_*` values are optional until you notarize. After renewing the
certificate or the key, update `terraform.tfvars` and apply again.
`secrets/`, `terraform.tfvars` and the Terraform state all hold secret
values, so they stay local and gitignored: keep them private (`chmod 600`),
and back up `secrets/` somewhere safe, since Apple only lets you download a
`.p8` key once.

Builds with the certificate are signed with the hardened runtime
(entitlements in `packaging/macos/entitlements.plist`). Tag and manual
builds also notarize and staple the app and the disk image, and a tag build fails rather than
publish an unsigned Mac app if a secret is missing. To sign locally, set
`MACOS_CODESIGN_IDENTITY` (and optionally `APPLE_API_KEY_PATH`,
`APPLE_API_KEY_ID`, `APPLE_API_ISSUER_ID`) before `python build.py`.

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
app, `data/` from source) and refresh again. In the app, use the refresh button
under the folder button after changing files in the folder.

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

## Development

Run the offline test suite from this directory:

```bash
python -m unittest discover -s tests -v
```

The tests run offline: they never call an AI service or need an API key. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the full development setup.

## License

Copyright (c) 2026 Janith Disanayake and contributors.

Local RAG is free software: you can redistribute it and/or modify it under
the terms of the [GNU Affero General Public License](LICENSE) as published by
the Free Software Foundation, either version 3 of the License, or (at your
option) any later version. It is distributed in the hope that it will be
useful, but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the license for
details.

In short: you may use Local RAG for any purpose, including commercially. If
you distribute it, or let others use a modified version over a network, you
must make your source code available under the same license.

If those terms don't fit your use, for example a closed-source product or a
hosted service with private modifications, a separate
[commercial license](LICENSE-COMMERCIAL.md) is available.

Third-party dependencies keep their own licenses (mostly MIT, Apache-2.0 and
BSD; the Linux desktop build bundles Qt for Python, which is LGPL-3.0).

## Contributing

Bug reports, documentation, tests and features are welcome. Please read
[CONTRIBUTING.md](CONTRIBUTING.md), including how contributions are licensed,
and the [Code of Conduct](CODE_OF_CONDUCT.md). Report security issues
privately as described in [SECURITY.md](SECURITY.md).
