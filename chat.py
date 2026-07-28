"""
Chat with the project this folder lives inside.
First run builds the index automatically; later runs just chat.

Usage: python chat.py
"""

import chromadb
import config
from indexer import build_index
from bedrock import embed, ask


def main():
    db = chromadb.PersistentClient(path=config.CHROMA_DIR)
    collection = db.get_or_create_collection(config.COLLECTION_NAME)

    if collection.count() == 0:
        print("No index yet - building one from this project's files...\n")
        build_index(collection)
        print(f"\nIndexed {collection.count()} chunks.\n")

    print("Ready. Ask a question about this project (Ctrl+C to quit).\n")

    while True:
        try:
            question = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nBye!")
            break

        if not question:
            continue

        results = collection.query(query_embeddings=[embed(question)], n_results=config.TOP_K)
        chunks = [
            {"source": meta["source"], "text": doc}
            for doc, meta in zip(results["documents"][0], results["metadatas"][0])
        ]

        if not chunks:
            print("LLM: Nothing relevant found in this project.\n")
            continue

        answer = ask(question, chunks)
        sources = sorted(set(c["source"] for c in chunks))
        print(f"\nLLM: {answer}\n[Sources: {', '.join(sources)}]\n")


if __name__ == "__main__":
    main()
