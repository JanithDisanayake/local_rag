# .local_rag

A hidden, self-contained tool for chatting with the project it lives inside.
Search happens locally (Chroma, stored right here in `.local_rag/chroma_db`);
only embedding and answer generation go out to Bedrock. No subscription -
pay per token, that's it.

This is a source-available, bring-your-own-key tool. Your documents and
Bedrock credentials stay on your machine unless you choose to use the optional
cloud vector store. Bedrock still receives the text needed to create
embeddings and generate answers, so review your data policy before indexing
sensitive content.

Supports `.html`, `.htm`, `.txt`, `.md`, `.pdf`, `.docx` anywhere in the
project, recursively.

## Files

- `config.py` — every setting, in one place (models, chunk size, paths)
- `bedrock.py` — the only file that talks to AWS: `embed()` and `ask()`
- `indexer.py` — reads project files, chunks them, stores them in Chroma
- `ingest.py` — manually rebuild the index (run after editing project files)
- `chat.py` — chat loop; builds the index automatically the first time
- `.env.example` — template for your Bedrock API key; copy to `.env` and fill in
- `.gitignore` — keeps `.env` and `chroma_db/` out of version control

## 1. Where this lives

```
your-project/
 ├── cv/
 ├── index.html
 └── .local_rag/
      ├── config.py
      ├── bedrock.py
      ├── indexer.py
      ├── ingest.py
      ├── chat.py
      └── requirements.txt
```

Everything here targets the folder *above* `.local_rag` automatically -
that's your project root - and skips its own files, so it only ever indexes
your real content (`cv/`, `index.html`, etc).

## 2. Setup

```bash
cd .local_rag
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## 3. AWS setup (one-time)

This uses a **Bedrock API key** (bearer token) instead of a full IAM access
key/secret pair - simpler to set up, and it can only call Bedrock/Bedrock
Runtime actions, nothing else in your account.

1. In the Bedrock console: **Model access** → request access to Titan Text
   Embeddings V2 and the Claude model you want to use.
2. In the Bedrock console: **API keys** → generate a key (short-term,
   12 hours, is the safer choice; long-term is fine for personal exploration).
3. Copy `.env.example` to `.env` inside `.local_rag/` and paste your key in:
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
delete `.local_rag/chroma_db` and run `chat.py` or `ingest.py` again.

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

The tests do not call AWS or require a Bedrock key. Use `.env.example` as the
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
