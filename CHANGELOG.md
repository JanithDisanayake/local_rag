# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

## [0.2.0] - 2026-12-02

### Changed
- The folder, its index and the AI provider settings moved from the sidebar
  to a folder button at the top right that opens and closes on click. Switch
  models from a picker under the chat box, as in other chat apps.

### Added
- Offline mode: choose "On this computer (Ollama, LM Studio)" as the chat
  provider to answer with a local model. With on-device embeddings too, no
  document or question leaves the computer and no key is needed.

## [0.1.0] - 2026-12-01

### Changed
- Updated pypdf to 6.21.4 to pick up security fixes.
- Relicensed as free and open-source software under the GNU AGPL v3.0 or
  later, with an optional commercial license. Replaces the earlier
  personal-use license.
- The Linux desktop build uses Qt for Python (PySide6, LGPL) instead of PyQt6.

### Added
- Desktop app for Windows, macOS and Linux (native window via pywebview,
  packaged with PyInstaller; CI builds all three on every pull request).
- Indexes the folder the app is placed in, with a per-folder index in a
  hidden `.localrag/` folder, and an "Add documents" uploader.
- Choice of AI provider in the app: Roar AI, Claude (Anthropic), ChatGPT
  (OpenAI) or AWS Bedrock, plus on-device embeddings that need no key.
- Code of Conduct, issue and pull request templates, security policy with
  private vulnerability reporting, and Dependabot.

## Earlier

- Streamlit chat interface with saved conversations, index status and
  S3 Vectors backup/restore.
- Offline tests for chunking and document parsing; pinned dependencies.

[0.2.0]: https://github.com/JanithDisanayake/local_rag/releases/tag/v0.2.0
[0.1.0]: https://github.com/JanithDisanayake/local_rag/releases/tag/v0.1.0
