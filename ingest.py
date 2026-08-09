"""
Manually (re)build the index for the project this folder lives in.
Run this after you've changed project files.

Usage: python ingest.py
"""

from indexer import build_index
from vectorstore import vectorstore


def main():
    build_index(vectorstore)
    count = len(vectorstore.get()["ids"])
    print(f"\nDone. {count} chunks stored in the local Chroma database.")


if __name__ == "__main__":
    main()