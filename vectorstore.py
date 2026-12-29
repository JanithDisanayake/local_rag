# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""
The local Chroma vector store, wrapped with LangChain so indexer.py and
graph.py share one consistent object instead of talking to chromadb
directly.

Each embedding model has its own collection (see providers.collection_name),
so switching embeddings builds a separate index instead of mixing vectors
that can't be compared. s3vectors_sync.py reads the same collections.
"""

import os
import re
from functools import lru_cache

from langchain_chroma import Chroma

import config
import providers

# A question naming more files than this is treated as an ordinary search
# for the extra ones, so each named file still gets a useful share of chunks.
MAX_NAMED_FILES = 3
# A file name without its extension counts as a mention only from this length,
# so short stems like "a" or "io" don't match ordinary words.
MIN_STEM_LENGTH = 4


@lru_cache(maxsize=4)
def _store(embedding):
    return Chroma(
        collection_name=providers.collection_name(embedding),
        embedding_function=providers.make_embeddings(embedding),
        persist_directory=config.CHROMA_DIR,
    )


def get_vectorstore(settings=None):
    """The collection for the embedding model in the saved settings."""
    settings = settings or providers.load_settings()
    return _store(settings.embedding)


def _mentions(text, name):
    """Whether name appears in text as a whole name, not inside a longer one."""
    return re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)", text) is not None


def mentioned_sources(question, sources):
    """Indexed files the question names, by path, file name, or file name
    without its extension (case ignored). Longer, more specific matches come
    first; at most MAX_NAMED_FILES."""
    text = question.lower()
    matches = []
    for source in sources:
        path = source.lower()
        name = os.path.basename(path)
        stem = os.path.splitext(name)[0]
        names = [path, name]
        if len(stem) >= MIN_STEM_LENGTH:
            names.append(stem)
        matched = [candidate for candidate in names if _mentions(text, candidate)]
        if matched:
            matches.append((-max(map(len, matched)), source))
    return [source for _, source in sorted(matches)[:MAX_NAMED_FILES]]


def _chunk_key(document):
    metadata = document.metadata or {}
    return metadata.get("source"), metadata.get("chunk_index"), document.page_content


def search(question, k, store=None):
    """Top-k chunks for the question. Similarity alone ignores file names,
    since chunks don't contain them, so when the question names indexed files
    their best-matching chunks come first and the plain search fills the rest."""
    store = store or get_vectorstore()
    metadatas = store.get(include=["metadatas"]).get("metadatas") or []
    sources = {metadata["source"] for metadata in metadatas if metadata and metadata.get("source")}
    named = mentioned_sources(question, sources)

    results = []
    if named:
        per_file = -(-k // len(named))  # ceiling, so k is reached
        for source in named:
            results += store.similarity_search(question, k=per_file, filter={"source": source})
    results += store.similarity_search(question, k=k)

    documents, seen = [], set()
    for document in results:
        key = _chunk_key(document)
        if key not in seen:
            seen.add(key)
            documents.append(document)
    return documents[:k]
