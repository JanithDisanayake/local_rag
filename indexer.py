# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""
Shared logic for turning the project's files into chunks in the vector store.
Used by both ingest.py (manual re-index) and chat.py/app.py
(auto-index on first run).
"""

import csv
import hashlib
import json
import os
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree

from pypdf import PdfReader
import docx
import openpyxl
import pptx
from bs4 import BeautifulSoup
from langchain_core.documents import Document
from striprtf.striprtf import rtf_to_text

import config

# Folders never walked into. Note: .local_rag itself is skipped automatically
# below because its name starts with "." - no need to list it here.
EXCLUDE_DIRS = {"chroma_db", "venv", ".venv", "__pycache__", "node_modules"}

# This tool's own files - never treated as project content
EXCLUDE_FILES = {
    "config.py", "providers.py", "vectorstore.py", "graph.py", "indexer.py",
    "ingest.py", "chat.py", "app.py", "s3vectors_sync.py",
    "requirements.txt", "README.md",
    "launcher.py", "api.py", "conversations.py",
}

# Files that are already plain text: prose, data, config and source code.
TEXT_EXTENSIONS = (
    ".txt", ".md", ".markdown", ".rst", ".log",
    ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".scss", ".java", ".kt", ".swift",
    ".go", ".rs", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".sh", ".sql",
    ".r", ".tex",
)

# OpenDocument files (LibreOffice text, spreadsheet, presentation).
ODF_EXTENSIONS = (".odt", ".ods", ".odp")

# File types read_file() understands (also what the app's uploader accepts).
SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS + ODF_EXTENSIONS + (
    ".html", ".htm", ".pdf", ".docx", ".xlsx", ".csv", ".tsv", ".pptx", ".rtf",
)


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

    if ext in TEXT_EXTENSIONS:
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
        return _read_docx(path)

    if ext in (".csv", ".tsv"):
        with open(path, "r", encoding="utf-8-sig", errors="ignore", newline="") as f:
            rows = csv.reader(f, delimiter="\t" if ext == ".tsv" else ",")
            return "\n".join(_row_text(row) for row in rows if any(c.strip() for c in row))

    if ext == ".xlsx":
        return _read_xlsx(path)

    if ext == ".pptx":
        return _read_pptx(path)

    if ext == ".rtf":
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return rtf_to_text(f.read(), errors="ignore")

    if ext in ODF_EXTENSIONS:
        return _read_odf(path)

    return None


def _row_text(cells):
    """One table row as a line of text, empty cells dropped."""
    return " | ".join(str(c).strip() for c in cells if c is not None and str(c).strip())


def _read_docx(path):
    """Paragraphs and table rows, in the order they appear in the document."""
    parts = []
    for block in docx.Document(path).iter_inner_content():
        if isinstance(block, docx.table.Table):
            parts.extend(_row_text(c.text for c in row.cells) for row in block.rows)
        else:
            parts.append(block.text)
    return "\n\n".join(p for p in parts if p.strip())


def _read_xlsx(path):
    """Every sheet's rows, with the sheet name above them. Formulas give their last value."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheets = []
        for sheet in workbook.worksheets:
            rows = [_row_text(row) for row in sheet.iter_rows(values_only=True)]
            rows = [row for row in rows if row]
            if rows:
                sheets.append(f"Sheet: {sheet.title}\n" + "\n".join(rows))
        return "\n\n".join(sheets)
    finally:
        workbook.close()


def _read_pptx(path):
    """Text, tables and speaker notes from each slide."""
    slides = []
    for number, slide in enumerate(pptx.Presentation(path).slides, start=1):
        lines = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines.append(shape.text_frame.text)
            elif shape.has_table:
                lines.extend(_row_text(c.text for c in row.cells) for row in shape.table.rows)
        if slide.has_notes_slide:
            lines.append("Notes: " + slide.notes_slide.notes_text_frame.text)
        text = "\n".join(line for line in lines if line.strip())
        if text:
            slides.append(f"Slide {number}\n{text}")
    return "\n\n".join(slides)


_ODF_TEXT = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"


def _read_odf(path):
    """Headings and paragraphs (including table cells) from an OpenDocument file."""
    with zipfile.ZipFile(path) as archive:
        root = ElementTree.fromstring(archive.read("content.xml"))
    parts = [
        "".join(element.itertext())
        for element in root.iter()
        if element.tag in (_ODF_TEXT + "p", _ODF_TEXT + "h")
    ]
    return "\n".join(p for p in parts if p.strip())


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


def load_excluded():
    """Files removed from the index in the app; kept in the folder, never indexed."""
    try:
        with open(config.EXCLUDED_SOURCES_PATH, "r", encoding="utf-8") as file:
            return set(json.load(file))
    except (OSError, json.JSONDecodeError, TypeError):
        return set()


def save_excluded(sources):
    os.makedirs(os.path.dirname(config.EXCLUDED_SOURCES_PATH), exist_ok=True)
    temporary_path = f"{config.EXCLUDED_SOURCES_PATH}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(sorted(sources), file, indent=2)
    os.replace(temporary_path, config.EXCLUDED_SOURCES_PATH)


def build_index(vectorstore):
    """Incrementally reconcile project files with the vector store."""
    project_files = {}
    skipped = _skipped_dirs()
    excluded = load_excluded()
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
            if os.path.relpath(path, config.PROJECT_DIR) in excluded:
                continue  # removed in the app; its chunks are dropped below
            try:
                text = read_file(path)
            except Exception as error:  # a damaged or locked file shouldn't stop the index
                print(f"Skipped {os.path.relpath(path, config.PROJECT_DIR)}: {error}")
                continue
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