# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""
Chat with the project this folder lives inside. Remembers earlier turns in
the same run - ask a follow-up question and it understands what "it" refers to.

First run builds the index automatically; later runs just chat.

Usage: python chat.py
"""

import uuid

from indexer import build_index
from vectorstore import get_vectorstore
from graph import ask


def main():
    if not get_vectorstore().get()["ids"]:
        print("No index yet - building one from this project's files...\n")
        build_index(get_vectorstore())
        count = len(get_vectorstore().get()["ids"])
        print(f"\nIndexed {count} chunks.\n")

    thread_id = str(uuid.uuid4())  # one conversation per run of this script
    print("Ready. Ask a question about this project (Ctrl+C to quit).\n")

    while True:
        try:
            question = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nBye!")
            break

        if not question:
            continue

        answer, sources = ask(thread_id, question)

        print(f"\nAnswer: {answer}")
        if sources:
            print(f"[Sources: {', '.join(sources)}]")
        print()


if __name__ == "__main__":
    main()