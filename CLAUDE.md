# Local RAG

Local-first RAG over a folder of documents. Files are chunked into a local ChromaDB store and answered with a chosen AI provider (AWS Bedrock, Anthropic, OpenAI or offline). It ships as a desktop app for Windows, macOS and Linux. Licensed AGPL-3.0-or-later, with a separate commercial license. Read `CONTRIBUTING.md`; this file adds notes for Claude.

## Repository
- Default branch is `main`. Branch from `main` and open pull requests into `main`, unless the issue names a release branch (such as `release/v0.3.0`).
- Code: `launcher.py` (desktop app entry), `app.py` (Streamlit UI), `providers.py` (the one place that talks to AI services), `indexer.py` and `ingest.py` (chunking and indexing), `vectorstore.py` (Chroma via LangChain), `graph.py` (LangGraph retrieve-then-generate), `chat.py` (terminal chat), `config.py` (settings), `s3vectors_sync.py` (S3 Vectors backup and restore), `build.py` and `packaging/` (PyInstaller builds), `infra/github/` (Terraform for repo secrets).
- Check your change with `python -m unittest discover -s tests -v`. Tests run offline: never call a real AI service or need API keys; mock the clients as `tests/test_providers.py` does. Add tests for new indexing, parsing or provider behavior.
- CI builds the desktop app on all three systems for every pull request; those builds must pass before merging.
- CONTRIBUTING.md asks for signed-off commits, which certify who wrote the change. Never add a `Signed-off-by` line in someone else's name; say in the pull request that its commits aren't signed off.
- Start new source files with the same SPDX license header as the existing ones.
- Never commit secrets, `.env` files or private documents. Keep the README current when setup or behavior changes.
- Leave `.github/workflows/build-release.yml`, the signing setup and `infra/` alone unless the issue asks for it.
- In the pull request, say if the change affects what data goes to AI providers or where keys and data are stored.

## GitHub project board rules
All Local RAG work is tracked on the [Local RAG project board](https://github.com/users/JanithDisanayake/projects/7).
- Work starts from an issue. The issue is what goes on the board, never the pull request.
- Every pull request must be linked to its issue: start the description with `Closes #<issue number>`, following `.github/PULL_REQUEST_TEMPLATE.md`. GitHub only links it when the pull request targets `main`.
- When a pull request is open for an issue, that issue's board item goes to **In review** (until the board has an In review status, In Progress stands in for it, as CONTRIBUTING.md says). The board's own workflows move it; don't try to edit the project board yourself.
- Use one pull request per issue, and keep the title in plain words about what changes.
