"""
Shared logic for turning the project's files into chunks in the vector store.
Used by both ingest.py (manual re-index) and chat.py/app.py
(auto-index on first run).
"""

import hashlib
import json
import os
import re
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
    "config.py", "providers.py", "vectorstore.py", "graph.py", "indexer.py",
    "ingest.py", "chat.py", "app.py", "s3vectors_sync.py",
    "pgvector_sync.py", "service.py",
    "requirements.txt", "README.md",
    "launcher.py",
}

# File types read_file() understands (also what the app's uploader accepts).
SUPPORTED_EXTENSIONS = (".txt", ".md", ".html", ".htm", ".pdf", ".docx")


def _skipped_dirs():
    """Absolute paths of the app itself and its data, never indexed."""
    return {os.path.realpath(config.APP_DIR), os.path.realpath(config.DATA_DIR)}


def save_upload(name, content):
    """Save an uploaded file into the indexed folder without overwriting.

    Returns the path written. A name already taken gets " (2)", " (3)", ...
    """
    base, ext = os.path.splitext(os.path.basename(name))
    if ext.lower() not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {name}")
    os.makedirs(config.PROJECT_DIR, exist_ok=True)
    path = os.path.join(config.PROJECT_DIR, base + ext)
    number = 2
    while os.path.exists(path):
        path = os.path.join(config.PROJECT_DIR, f"{base} ({number}){ext}")
        number += 1
    with open(path, "xb") as file:
        file.write(content)
    return path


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
    skipped = _skipped_dirs()
    for root, dirs, filenames in os.walk(config.PROJECT_DIR):
        dirs[:] = [
            d for d in dirs
            if d not in EXCLUDE_DIRS
            and not d.startswith(".")
            and not d.endswith(".app")
            and os.path.realpath(os.path.join(root, d)) not in skipped
        ]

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

# --- Kavi service mode: page-aware, tenant-tagged documents ------------------
#
# The desktop app indexes a folder; the Kavi service indexes one uploaded
# document version at a time for one organization (tenant). These helpers keep
# page numbers and chapter headings with every chunk so answers can cite
# "Title · v3 · p. 12", and tag every chunk with tenant + version id so search
# can be restricted to what a teacher is allowed to read.

# "Chapter 3", "UNIT 2: Fractions", "Lesson 4 - Plants", "Module 1"
_HEADING = re.compile(
    r"^\s*((?:chapter|unit|lesson|module|section)\s+[0-9ivxlc]+\b[^\n]{0,80})\s*$",
    re.IGNORECASE | re.MULTILINE,
)
# Markdown files: "#", "##" and "###" headings open sections too.
_MD_HEADING = re.compile(
    r"^\s*((?:chapter|unit|lesson|module|section)\s+[0-9ivxlc]+\b[^\n]{0,80}|#{1,3}[ \t]+[^\n]{1,120})\s*$",
    re.IGNORECASE | re.MULTILINE,
)

def read_pages(path):
    """Return ``[(page_number, text), ...]`` for one file.

    PDFs keep their real page numbers; other types are a single page 1.
    Returns None for unsupported types (same rule as read_file).
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        reader = PdfReader(path)
        return [(number, page.extract_text() or "") for number, page in enumerate(reader.pages, start=1)]
    if ext == ".pptx":
        return _pptx_slides(path)
    text = read_file(path)
    return None if text is None else [(1, text)]


def _pptx_slides(path):
    """``[(slide_number, text), ...]``: each slide's text boxes, table rows and speaker notes."""
    import pptx  # only the service needs it (requirements-service.txt)

    slides = []
    for number, slide in enumerate(pptx.Presentation(path).slides, start=1):
        lines = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines.append(shape.text_frame.text)
            elif getattr(shape, "has_table", False) and shape.has_table:
                lines.extend(" | ".join(c.text.strip() for c in row.cells) for row in shape.table.rows)
        if slide.has_notes_slide:
            lines.append("Notes: " + slide.notes_slide.notes_text_frame.text)
        slides.append((number, "\n".join(line for line in lines if line.strip())))
    return slides


def detect_heading(text):
    """The last chapter/unit/lesson heading in ``text``, or None."""
    found = _HEADING.findall(text or "")
    return " ".join(found[-1].split()) if found else None


def _clean(text):
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def looks_scanned(pages, min_chars_per_page):
    """True when the text layer is too thin to be real text (a scanned file)."""
    if not pages:
        return True
    total = sum(len((text or "").strip()) for _, text in pages)
    return total / len(pages) < min_chars_per_page


def chunk_pages(pages, size=None, overlap=None, markdown=False):
    """Split pages into chunks that remember their page and chapter.

    Each chunk is ``{"text", "page", "chapter"}``. A chunk never spans two
    chapters: a new heading starts a new chunk (with ``markdown``, "#" headings
    count too). Within a chapter, text flows
    across page breaks and the chunk keeps the page it starts on.
    """
    size = size or config.CHUNK_SIZE
    overlap = config.CHUNK_OVERLAP if overlap is None else overlap
    chunks, chapter = [], None
    buffer, buffer_page = "", None

    def flush():
        nonlocal buffer, buffer_page
        start = 0
        while start < len(buffer):
            piece = _clean(buffer[start:start + size])
            if piece:
                chunks.append({"text": piece, "page": buffer_page, "chapter": chapter})
            if start + size >= len(buffer):
                break
            start += size - overlap
        buffer, buffer_page = "", None

    for page_number, text in pages:
        # Split the page at headings so each heading opens a fresh chunk.
        parts = (_MD_HEADING if markdown else _HEADING).split(text or "")
        # parts = [before, heading1, after1, heading2, after2, ...]
        for index, part in enumerate(parts):
            if index % 2 == 1:  # a heading
                flush()
                chapter = " ".join(part.split()).lstrip("#").strip()
                part = part + "\n"
            if not part.strip():
                continue
            if buffer_page is None:
                buffer_page = page_number
            buffer += part if not buffer else "\n" + part
            # Emit full-size chunks as they fill, keeping the overlap.
            while len(buffer) >= size + overlap:
                piece = _clean(buffer[:size])
                if piece:
                    chunks.append({"text": piece, "page": buffer_page, "chapter": chapter})
                buffer = buffer[size - overlap:]
                buffer_page = page_number
    flush()
    return chunks


def version_chunk_id(tenant, version_id, index):
    return f"{tenant}:{version_id}:{index}"


def index_document(vectorstore, chunks, metadata):
    """Replace one document version's chunks in the vector store.

    ``metadata`` must include ``tenant`` and ``version_id``; it is copied onto
    every chunk with the chunk's page/chapter. Returns the ids written.
    """
    tenant, version_id = metadata["tenant"], metadata["version_id"]
    if not tenant or version_id in (None, ""):
        raise ValueError("tenant and version_id are required")
    delete_document(vectorstore, tenant, version_id)
    base = {k: v for k, v in metadata.items() if v is not None and v != ""}
    ids, documents = [], []
    for index, item in enumerate(chunks):
        meta = dict(base, chunk_index=index)
        if item.get("page") is not None:
            meta["page"] = item["page"]
        if item.get("chapter"):
            meta["chapter"] = item["chapter"]
        ids.append(version_chunk_id(tenant, version_id, index))
        documents.append(Document(page_content=item["text"], metadata=meta))
    if documents:
        vectorstore.add_documents(documents, ids=ids)
    return ids


def delete_document(vectorstore, tenant, version_id):
    """Remove every chunk of one tenant's document version. Returns the ids removed."""
    existing = vectorstore.get(where={"$and": [{"tenant": tenant}, {"version_id": version_id}]})
    ids = existing.get("ids", [])
    if ids:
        vectorstore.delete(ids=ids)
    return ids
