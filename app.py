"""
Streamlit chat interface for this project's RAG index.
Same index, same bedrock.py, same auto-index-on-first-run behavior as chat.py -
just rendered as a chat UI instead of a terminal loop.

Usage:
    streamlit run streamlit_app.py
"""

import streamlit as st
import chromadb

import config
from indexer import build_index
from bedrock import embed, ask

st.set_page_config(page_title="Local RAG", page_icon="🔎")


@st.cache_resource
def get_collection():
    db = chromadb.PersistentClient(path=config.CHROMA_DIR)
    collection = db.get_or_create_collection(config.COLLECTION_NAME)
    if collection.count() == 0:
        with st.spinner("No index yet - building one from this project's files..."):
            build_index(collection)
    return collection


collection = get_collection()

st.title("Local RAG")
st.caption(f"Scoped to this project's files · {collection.count()} chunks indexed")

if "messages" not in st.session_state:
    st.session_state.messages = []

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.write(msg["content"])
        if msg.get("sources"):
            st.caption("sources: " + ", ".join(msg["sources"]))

question = st.chat_input("Ask something about this project...")

if question:
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.write(question)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            results = collection.query(query_embeddings=[embed(question)], n_results=config.TOP_K)
            chunks = [
                {"source": meta["source"], "text": doc}
                for doc, meta in zip(results["documents"][0], results["metadatas"][0])
            ]

            if not chunks:
                answer = "Nothing relevant found in this project."
                sources = []
            else:
                answer = ask(question, chunks)
                sources = sorted(set(c["source"] for c in chunks))

        st.write(answer)
        if sources:
            st.caption("sources: " + ", ".join(sources))

    st.session_state.messages.append({"role": "assistant", "content": answer, "sources": sources})
