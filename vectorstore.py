"""
The local Chroma vector store, wrapped with LangChain so indexer.py and
graph.py share one consistent object instead of talking to chromadb
directly.

Uses the same CHROMA_DIR / COLLECTION_NAME as before, so anything else that
reads this database directly - s3vectors_sync.py included - keeps working
unchanged.
"""

from langchain_chroma import Chroma

import config
from bedrock import embeddings

vectorstore = Chroma(
    collection_name=config.COLLECTION_NAME,
    embedding_function=embeddings,
    persist_directory=config.CHROMA_DIR,
)