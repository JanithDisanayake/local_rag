"""
Streamlit chat interface for this project's RAG index. Remembers earlier
turns in the same browser session via LangGraph's per-thread memory.

Usage:
    streamlit run streamlit_app.py
"""

import uuid

import streamlit as st

import config
from indexer import build_index
from vectorstore import vectorstore
from graph import ask

st.set_page_config(page_title="Local RAG", page_icon="🔎")


@st.cache_resource
def ensure_index():
    if not vectorstore.get()["ids"]:
        with st.spinner("No index yet - building one from this project's files..."):
            build_index(vectorstore)
    return len(vectorstore.get()["ids"])


chunk_count = ensure_index()

if "thread_id" not in st.session_state:
    st.session_state.thread_id = str(uuid.uuid4())  # one conversation per browser session

if "messages" not in st.session_state:
    st.session_state.messages = []

st.title("Local RAG")
st.caption(f"Scoped to this project's files - {chunk_count} chunks indexed")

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
            answer, sources = ask(st.session_state.thread_id, question)
        st.write(answer)
        if sources:
            st.caption("sources: " + ", ".join(sources))

    st.session_state.messages.append({"role": "assistant", "content": answer, "sources": sources})