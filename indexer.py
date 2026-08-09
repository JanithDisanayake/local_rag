"""
Shared logic for turning the project's files into chunks in the vector store.
Used by both ingest.py (manual re-index) and chat.py/streamlit_app.py
(auto-index on first run).
"""

import os
from pypdf import PdfReader
import docx
from bs4 import BeautifulSoup
from langchain_core.documents import Document

import config

# Folders never walked into. Note: .local_rag itself is skipped automatically
# below because its name starts with "." - no need to list it here.
EXCLUDE_DIRS = {"chroma_db", "venv", ".venv", "__pycache__", "node_modules"}

# This tool's own files - never treated as project content
EXCLUDE_FILES = {
    "config.py", "bedrock.py", "vectorstore.py", "graph.py", "indexer.py",
    "ingest.py", "chat.py", "streamlit_app.py", "s3vectors_sync.py",
    "requirements.txt", "README.md",
}


def read_file(path):
    """Return the plain text of one file, or None if the type isn't supported."""
    ext = os.path.splitext(path)[1].lower()

    if ext in (".txt", ".md"):
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()

    if ext in (".html", ".htm"):
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            soup = BeautifulSoup(f.read(), "html.parser")

        # Visible page text (headings, paragraphs, nav, etc.)
        visible_text = soup.get_text(separator="\n")

        # Some sites (React/Angular/Svelte especially) keep real content -
        # like a structured experience/projects array - inline inside
        # <script> tags rather than in the visible DOM. BeautifulSoup's
        # get_text() skips script content by default, so pull it back in
        # separately rather than losing it.
        script_text = "\n".join(
            s.get_text() for s in soup.find_all("script")
            if not s.attrs.get("src") and s.get_text().strip()
        )

        return f"{visible_text}\n\n{script_text}".strip()

    if ext == ".pdf":
        reader = PdfReader(path)
        return "\n\n".join(page.extract_text() or "" for page in reader.pages)

    if ext == ".docx":
        d = docx.Document(path)
        return "\n\n".join(p.text for p in d.paragraphs if p.text.strip())

    return None


def chunk(text):
    """Split text into overlapping fixed-size chunks."""
    size, overlap = config.CHUNK_SIZE, config.CHUNK_OVERLAP
    pieces, start = [], 0
    while start < len(text):
        pieces.append(text[start:start + size])
        start += size - overlap
    return [p.strip() for p in pieces if p.strip()]


def build_index(vectorstore):
    """Walk the project folder and upsert every supported file's chunks."""
    for root, dirs, files in os.walk(config.PROJECT_DIR):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS and not d.startswith(".")]

        for filename in files:
            if filename in EXCLUDE_FILES or filename.startswith("."):
                continue

            path = os.path.join(root, filename)
            text = read_file(path)
            if text is None:
                continue  # unsupported file type

            source = os.path.relpath(path, config.PROJECT_DIR)
            pieces = chunk(text)
            print(f"{source}: {len(pieces)} chunks")

            documents = [
                Document(page_content=piece, metadata={"source": source, "chunk_index": i})
                for i, piece in enumerate(pieces)
            ]
            ids = [f"{source}::{i}" for i in range(len(pieces))]

            if documents:
                vectorstore.add_documents(documents, ids=ids)