"""
Streamlit chat interface for this project's RAG index. Remembers earlier
turns in the same browser session via LangGraph's per-thread memory.

Usage:
    streamlit run streamlit_app.py
"""

import contextlib
import io
import uuid
from types import SimpleNamespace

import streamlit as st

import config
from indexer import build_index
from vectorstore import vectorstore
from graph import ask
from s3vectors_sync import cmd_backup, cmd_restore, cmd_setup, cmd_status

st.set_page_config(page_title="Local RAG", page_icon="🔎")


def run_sync_command(command):
    """Run a sync command with the same settings used by the CLI."""
    if not config.S3_VECTOR_BUCKET or not config.S3_VECTOR_INDEX:
        st.sidebar.error("Set S3_VECTOR_BUCKET and S3_VECTOR_INDEX in .env first.")
        return

    args = SimpleNamespace(
        bucket=config.S3_VECTOR_BUCKET,
        index=config.S3_VECTOR_INDEX,
        chroma_path=config.CHROMA_DIR,
        collection=config.COLLECTION_NAME,
        region=config.AWS_REGION,
        full=False,
    )
    output = io.StringIO()
    command_function = {
        "setup": cmd_setup,
        "status": cmd_status,
        "backup": cmd_backup,
        "restore": cmd_restore,
    }[command]

    try:
        with contextlib.redirect_stdout(output):
            command_function(args)
    except (Exception, SystemExit) as error:
        st.sidebar.error(f"{command.title()} failed: {error}")
    else:
        st.sidebar.success(f"{command.title()} complete")
    finally:
        if output.getvalue():
            st.sidebar.code(output.getvalue())


with st.sidebar:
    st.header("S3 Vectors")
    st.caption(f"{config.S3_VECTOR_BUCKET or 'Bucket not configured'}")
    st.caption(f"Index: {config.S3_VECTOR_INDEX or 'not configured'}")
    st.caption(f"Local: {config.COLLECTION_NAME}")

    if st.button("Setup", use_container_width=True):
        run_sync_command("setup")
    if st.button("Status", use_container_width=True):
        run_sync_command("status")
    if st.button("Backup", use_container_width=True):
        run_sync_command("backup")
    if st.button("Restore", use_container_width=True):
        run_sync_command("restore")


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