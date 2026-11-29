# Security Policy

## Supported versions

Security fixes are made on the default branch and shipped in the next
release. Please update to the latest release before reporting an issue.

## Reporting a vulnerability

**Do not open a public issue for a suspected vulnerability.** Report it
privately through GitHub: on the repository's **Security** tab, choose
**Report a vulnerability**. Include a description, affected versions or
files, steps to reproduce, and the potential impact.

You can expect an acknowledgement within a week. Please give us a reasonable
amount of time to fix the issue before disclosing it publicly.

Never send API keys, private documents or other sensitive data in a report.

## How Local RAG handles keys and data

- **Keys** you enter in the app are stored in a `.env` file in your user's
  config folder (for example `~/Library/Application Support/LocalRAG` on
  macOS), readable only by your user account on macOS and Linux. They are
  never written into the indexed folder or the repository.
- **Documents** are read locally. Their text is sent to the AI provider you
  choose: to the embeddings provider while indexing (unless you choose the
  on-device embeddings), and the retrieved passages to the chat provider with
  each question. Review a provider's data policy before indexing sensitive
  material.
- **The index and chat history** are stored in a hidden `.localrag/` folder
  inside the indexed folder.
- **The local server**, when started by the app or `launcher.py`, listens
  only on `127.0.0.1` on a random port and stops when the window closes.
  (Running `streamlit run app.py` directly uses Streamlit's own defaults,
  which can listen on your network.)

## Recommendations

- Never commit `.env` files. Rotate a key immediately if it is exposed.
- Use provider-side limits (spending caps, quotas, budgets) to bound the cost
  of a leaked key.
- Treat generated answers as untrusted output and verify important results.
