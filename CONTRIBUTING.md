# Contributing

Thanks for helping improve Local RAG. Contributions that improve correctness,
privacy, documentation, accessibility, and developer experience are welcome.

## Before opening an issue

- Search existing issues first.
- Do not include API keys, private repositories, personal documents, or other
  sensitive data in issues, logs, or pull requests.
- For security vulnerabilities, follow `SECURITY.md` instead.

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The test suite is offline and must not require AWS credentials. Keep changes
focused, update the README when behavior or setup changes, and include tests
for new indexing or parsing behavior.

## Licensing contributions

This project uses a source-available personal-use license and a separate
commercial license. By submitting a contribution, you confirm that you have
the right to submit it and agree that the project maintainer may distribute
the contribution under both licenses. The
maintainer may ask for a signed contributor license agreement before merging
substantial contributions. Do not submit code copied from a project whose
license is incompatible with this policy.

## Pull requests

Use a descriptive title, explain the user-visible behavior, and mention any
AWS or data-handling implications. Maintainers may request documentation,
tests, or a narrower change before merging.
