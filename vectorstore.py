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

from functools import lru_cache

from langchain_chroma import Chroma

import config
import providers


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
