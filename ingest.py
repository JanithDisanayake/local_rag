"""
Manually (re)build the index for the project this folder lives in.
Run this after you've changed project files.

Usage: python ingest.py
"""

import chromadb
import config
from indexer import build_index


def main():
    db = chromadb.PersistentClient(path=config.CHROMA_DIR)
    collection = db.get_or_create_collection(config.COLLECTION_NAME)

    build_index(collection)

    print(f"\nDone. {collection.count()} chunks stored in {config.CHROMA_DIR}")


if __name__ == "__main__":
    main()
