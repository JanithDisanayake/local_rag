# Contributing

Thanks for helping improve Local RAG. Contributions that improve correctness,
privacy, documentation, accessibility, platform support and developer
experience are welcome. Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Before opening an issue

- Search existing issues first.
- Never include API keys, `.env` files, private documents, or other
  sensitive data in issues, logs, screenshots or pull requests.
- For security vulnerabilities, follow [SECURITY.md](SECURITY.md) instead of
  opening a public issue.

## Development setup

macOS / Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

Run the app with `python launcher.py` (or `python launcher.py --browser`).
The new interface is in `web/`; see [web/README.md](web/README.md).
Set `LOCAL_RAG_DOCUMENTS_DIR` to point it at a test folder and
`LOCAL_RAG_CONFIG_DIR` to keep test keys out of your real user settings.

The test suite runs offline: it must never need API keys or call a real AI
service (mock the clients, as `tests/test_providers.py` does). Keep changes
focused, update the README when behavior or setup changes, and add tests for
new indexing, parsing or provider behavior. CI runs the tests and builds the
desktop app on Windows, macOS and Linux for every pull request.

## Planning and tracking

All work is planned on the
[Local RAG project board](https://github.com/users/JanithDisanayake/projects/7),
which tracks **issues, not pull requests**:

- **Every change starts with an issue.** Features, fixes, docs and releases
  each get one, even small ones. Search for an existing issue first.
- **Every pull request closes its issue.** Put `Closes #N` at the top of the
  description. Pull requests themselves don't go on the board: the linked
  issue moves instead, and GitHub closes it when the pull request merges.
  GitHub only links the issue when the pull request targets `main`, so
  retarget a stacked pull request to `main` before relying on the link.
- **Dependency updates** from Dependabot are tracked together in one issue
  per batch, which lists the pull requests. Don't edit Dependabot pull
  requests to add `Closes`: Dependabot rewrites their descriptions.
- **Fill in the board fields** for each issue:
  - **Status:** Todo, In Progress (being worked on or has an open pull
    request) or Done (merged or released).
  - **Phase:** the release or stage it belongs to, for example
    `4 · Offline & new layout (v0.2.0)` or `5 · Later`.
  - **Start date / Target date:** used by the Roadmap view. Use real dates
    for past work and best guesses for future work.
  - **Milestone:** the release it ships in (for example `v0.2.0`), once that
    is decided.
- **Work done without an issue** (for example commits pushed straight to
  `main`) still gets a closed issue afterwards that lists its commits, so the
  board and roadmap show the whole history.
- When a release ships, close its milestone and post a project status update
  with what shipped and what's next.

## Pull requests

Use a descriptive title, start the description with `Closes #N` for the
issue it resolves, and explain the user-visible change. Mention anything
that affects which data is sent to AI providers, where keys or data are
stored, or the desktop packaging. Maintainers may ask for tests,
documentation or a narrower change before merging.

## Licensing of contributions

Local RAG is licensed under the [AGPL-3.0-or-later](LICENSE), and the
maintainer also offers it under a separate
[commercial license](LICENSE-COMMERCIAL.md). For that to stay possible,
contributions are accepted under these terms:

1. **Sign off every commit** to certify the
   [Developer Certificate of Origin 1.1](https://developercertificate.org/):
   that you wrote the change, or otherwise have the right to submit it under
   this project's license. Use `git commit -s`, which adds a line like:

   ```
   Signed-off-by: Your Name <your-email@example.com>
   ```

2. By submitting a contribution, you license it to everyone under the
   AGPL-3.0-or-later, **and** grant the project maintainer a perpetual,
   worldwide, non-exclusive, royalty-free, irrevocable license to use,
   modify, sublicense and distribute your contribution under other terms,
   including the commercial license. You keep the copyright to your work.

Don't submit code copied from projects whose license is incompatible with the
AGPL. For a large contribution, the maintainer may ask you to sign a short
contributor license agreement first.
