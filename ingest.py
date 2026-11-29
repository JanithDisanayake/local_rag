# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""
Manually (re)build the index for the project this folder lives in.
Run this after you've changed project files.

Usage: python ingest.py
"""

from indexer import build_index
from vectorstore import get_vectorstore


def main():
    status = build_index(get_vectorstore())
    print(
        f"\nDone. {status['file_count']} files and "
        f"{status['chunk_count']} chunks stored in the local Chroma database."
    )


if __name__ == "__main__":
    main()