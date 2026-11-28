"""
Shared logic for turning the project's files into chunks in the vector store.
Used by both ingest.py (manual re-index) and chat.py/app.py
(auto-index on first run).
"""

import hashlib
import json
import os
from datetime import datetime, timezone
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
    "ingest.py", "chat.py", "app.py", "s3vectors_sync.py",
    "requirements.txt", "README.md",
    "launcher.py",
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


def _file_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_index_status(vectorstore):
    """Return counts and the last completed refresh time for the index."""
    data = vectorstore.get(include=["metadatas"])
    sources = {
        metadata.get("source")
        for metadata in data.get("metadatas", [])
        if metadata and metadata.get("source")
    }
    last_refresh = None
    if os.path.exists(config.INDEX_STATUS_PATH):
        with open(config.INDEX_STATUS_PATH, "r", encoding="utf-8") as file:
            last_refresh = json.load(file).get("last_refresh")
    return {
        "file_count": len(sources),
        "chunk_count": len(data.get("ids", [])),
        "last_refresh": last_refresh,
    }


def build_index(vectorstore):
    """Incrementally reconcile project files with the vector store."""
    project_files = {}
    for root, dirs, filenames in os.walk(config.PROJECT_DIR):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS and not d.startswith(".")]

        for filename in filenames:
            if filename in EXCLUDE_FILES or filename.startswith("."):
                continue

            path = os.path.join(root, filename)
            text = read_file(path)
            if text is None:
                continue  # unsupported file type

            source = os.path.relpath(path, config.PROJECT_DIR)
            project_files[source] = (text, _file_hash(text))

    existing = vectorstore.get(include=["metadatas"])
    existing_by_source = {}
    for doc_id, metadata in zip(existing.get("ids", []), existing.get("metadatas", [])):
        if metadata and metadata.get("source"):
            existing_by_source.setdefault(metadata["source"], []).append(doc_id)

    current_sources = set(project_files)
    stale_ids = [
        doc_id
        for source, ids in existing_by_source.items()
        if source not in current_sources
        for doc_id in ids
    ]
    if stale_ids:
        vectorstore.delete(ids=stale_ids)

    for source, (text, file_hash) in project_files.items():
        source_ids = existing_by_source.get(source, [])
        source_metadata = [
            metadata
            for doc_id, metadata in zip(existing.get("ids", []), existing.get("metadatas", []))
            if doc_id in source_ids and metadata
        ]
        if source_metadata and all(metadata.get("file_hash") == file_hash for metadata in source_metadata):
            continue

        if source_ids:
            vectorstore.delete(ids=source_ids)

        pieces = chunk(text)
        print(f"{source}: {len(pieces)} chunks")
        documents = [
            Document(
                page_content=piece,
                metadata={"source": source, "chunk_index": i, "file_hash": file_hash},
            )
            for i, piece in enumerate(pieces)
        ]
        if documents:
            vectorstore.add_documents(
                documents,
                ids=[f"{source}::{i}" for i in range(len(pieces))],
            )

    status = get_index_status(vectorstore)
    status["last_refresh"] = datetime.now(timezone.utc).isoformat()
    os.makedirs(os.path.dirname(config.INDEX_STATUS_PATH), exist_ok=True)
    with open(config.INDEX_STATUS_PATH, "w", encoding="utf-8") as file:
        json.dump(status, file, indent=2)
    return status