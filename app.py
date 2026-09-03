"""
Streamlit chat interface for this project's RAG index. Remembers earlier
turns in the same browser session via LangGraph's per-thread memory.

Usage:
    streamlit run app.py
"""

import contextlib
import io
import json
import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import streamlit as st

import config
from indexer import build_index, get_index_status
from vectorstore import vectorstore
from graph import ask
from s3vectors_sync import cmd_backup, cmd_restore, cmd_setup, cmd_status

st.set_page_config(page_title="Local RAG", page_icon="🔎")


def render_sources(sources):
    if sources:
        st.markdown("**Sources**")
        st.markdown("\n".join(f"- `{source}`" for source in sources))


def load_conversations():
    if not os.path.exists(config.CONVERSATIONS_PATH):
        return {}
    try:
        with open(config.CONVERSATIONS_PATH, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}


def save_conversations(conversations):
    os.makedirs(os.path.dirname(config.CONVERSATIONS_PATH), exist_ok=True)
    temporary_path = f"{config.CONVERSATIONS_PATH}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(conversations, file, indent=2)
    os.replace(temporary_path, config.CONVERSATIONS_PATH)


def load_conversation_names():
    if not os.path.exists(config.CONVERSATION_NAMES_PATH):
        return {}
    try:
        with open(config.CONVERSATION_NAMES_PATH, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}


def save_conversation_names(names):
    os.makedirs(os.path.dirname(config.CONVERSATION_NAMES_PATH), exist_ok=True)
    temporary_path = f"{config.CONVERSATION_NAMES_PATH}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(names, file, indent=2)
    os.replace(temporary_path, config.CONVERSATION_NAMES_PATH)


def load_conversation_updated():
    if not os.path.exists(config.CONVERSATION_UPDATED_PATH):
        return {}
    try:
        with open(config.CONVERSATION_UPDATED_PATH, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}


def save_conversation_updated(updated):
    os.makedirs(os.path.dirname(config.CONVERSATION_UPDATED_PATH), exist_ok=True)
    temporary_path = f"{config.CONVERSATION_UPDATED_PATH}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(updated, file, indent=2)
    os.replace(temporary_path, config.CONVERSATION_UPDATED_PATH)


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

    refresh_requested = st.button("Refresh index", use_container_width=True)


def ensure_index(refresh=False):
    if refresh or not vectorstore.get()["ids"]:
        message = "Refreshing index..." if refresh else "Building index from this project's files..."
        with st.spinner(message):
            build_index(vectorstore)
    return get_index_status(vectorstore)


index_status = ensure_index(refresh_requested)
with st.sidebar:
    st.divider()
    st.subheader("Index status")
    st.metric("Files", index_status["file_count"])
    st.metric("Chunks", index_status["chunk_count"])
    last_refresh = index_status["last_refresh"] or "Never"
    st.caption(f"Last refresh: {last_refresh.replace('T', ' ')[:19]}")

if "conversation_history" not in st.session_state:
    st.session_state.conversation_history = load_conversations()
if "conversation_names" not in st.session_state:
    st.session_state.conversation_names = load_conversation_names()
if "conversation_updated" not in st.session_state:
    st.session_state.conversation_updated = load_conversation_updated()

if "thread_id" not in st.session_state:
    saved_thread_id = st.query_params.get("conversation")
    if saved_thread_id not in st.session_state.conversation_history:
        saved_thread_id = str(uuid.uuid4())
        st.session_state.conversation_history[saved_thread_id] = []
    st.session_state.thread_id = saved_thread_id
    st.session_state.messages = list(
        st.session_state.conversation_history[saved_thread_id]
    )
    st.session_state.hydrated_threads = set()
    st.query_params["conversation"] = saved_thread_id
elif st.session_state.thread_id not in st.session_state.conversation_history:
    st.session_state.conversation_history[st.session_state.thread_id] = list(
        st.session_state.get("messages", [])
    )

if "messages" not in st.session_state:
    st.session_state.messages = []

with st.sidebar:
    if st.button("New conversation", use_container_width=True):
        st.session_state.conversation_history[st.session_state.thread_id] = list(
            st.session_state.messages
        )
        empty_thread_id = next(
            (
                thread_id
                for thread_id, messages in st.session_state.conversation_history.items()
                if not messages
            ),
            None,
        )
        if empty_thread_id is None:
            empty_thread_id = str(uuid.uuid4())
            st.session_state.conversation_history[empty_thread_id] = []
            st.session_state.conversation_updated[empty_thread_id] = datetime.now(
                timezone.utc
            ).isoformat()
        st.session_state.thread_id = empty_thread_id
        st.session_state.messages = list(
            st.session_state.conversation_history[empty_thread_id]
        )
        st.session_state.hydrated_threads.add(empty_thread_id)
        st.query_params["conversation"] = st.session_state.thread_id
        save_conversations(st.session_state.conversation_history)
        save_conversation_updated(st.session_state.conversation_updated)
        st.session_state.pop("pending_question", None)
        st.rerun()

    if st.session_state.conversation_history:
        st.subheader("Conversation history")
        conversation_ids = list(st.session_state.conversation_history)
        conversation_ids = sorted(
            enumerate(conversation_ids),
            key=lambda item: (
                bool(st.session_state.conversation_updated.get(item[1])),
                st.session_state.conversation_updated.get(item[1], ""),
                item[0],
            ),
            reverse=True,
        )
        conversation_ids = [item[1] for item in conversation_ids]
        for history_thread_id in conversation_ids:
            history_messages = st.session_state.conversation_history[history_thread_id]
            first_question = next(
                (
                    message["content"]
                    for message in history_messages
                    if message["role"] == "user"
                ),
                "New conversation",
            )
            label = st.session_state.conversation_names.get(history_thread_id) or first_question[:30]
            with st.expander(label or "New conversation"):
                if history_thread_id != st.session_state.thread_id and st.button(
                    "Open", key=f"open-{history_thread_id}", use_container_width=True
                ):
                    st.session_state.conversation_history[st.session_state.thread_id] = list(
                        st.session_state.messages
                    )
                    st.session_state.thread_id = history_thread_id
                    st.session_state.messages = list(history_messages)
                    st.query_params["conversation"] = history_thread_id
                    save_conversations(st.session_state.conversation_history)
                    st.rerun()

                new_name = st.text_input(
                    "Conversation name",
                    value=st.session_state.conversation_names.get(history_thread_id, ""),
                    key=f"name-{history_thread_id}",
                )
                if st.button("Save name", key=f"save-name-{history_thread_id}", use_container_width=True):
                    if new_name.strip():
                        st.session_state.conversation_names[history_thread_id] = new_name.strip()
                    else:
                        st.session_state.conversation_names.pop(history_thread_id, None)
                    save_conversation_names(st.session_state.conversation_names)
                    st.rerun()

                if st.button("Delete", key=f"delete-{history_thread_id}", use_container_width=True):
                    st.session_state.conversation_history.pop(history_thread_id, None)
                    st.session_state.conversation_names.pop(history_thread_id, None)
                    st.session_state.hydrated_threads.discard(history_thread_id)
                    if history_thread_id == st.session_state.thread_id:
                        st.session_state.thread_id = str(uuid.uuid4())
                        st.session_state.messages = []
                        st.session_state.conversation_history[st.session_state.thread_id] = []
                        st.session_state.hydrated_threads.add(st.session_state.thread_id)
                        st.query_params["conversation"] = st.session_state.thread_id
                    save_conversations(st.session_state.conversation_history)
                    save_conversation_names(st.session_state.conversation_names)
                    st.rerun()

st.title("Local RAG")
st.caption(
    f"Scoped to this project's files - {index_status['file_count']} files, "
    f"{index_status['chunk_count']} chunks indexed"
)


def submit_question(question):
    previous_messages = list(st.session_state.messages)
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.write(question)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            try:
                answer, sources = ask(
                    st.session_state.thread_id,
                    question,
                    history=(
                        previous_messages
                        if st.session_state.thread_id
                        not in st.session_state.hydrated_threads
                        else None
                    ),
                )
            except Exception as error:
                answer, sources = f"I couldn't answer that: {error}", []
                st.error(answer)
                st.session_state.messages.append(
                    {
                        "role": "assistant",
                        "content": answer,
                        "sources": sources,
                        "retry_question": question,
                    }
                )
                st.session_state.conversation_updated[st.session_state.thread_id] = datetime.now(
                    timezone.utc
                ).isoformat()
                st.session_state.conversation_history[st.session_state.thread_id] = list(
                    st.session_state.messages
                )
                save_conversations(st.session_state.conversation_history)
                save_conversation_updated(st.session_state.conversation_updated)
                return
        st.session_state.hydrated_threads.add(st.session_state.thread_id)
        st.write(answer)
        render_sources(sources)

    st.session_state.messages.append({"role": "assistant", "content": answer, "sources": sources})
    st.session_state.conversation_updated[st.session_state.thread_id] = datetime.now(
        timezone.utc
    ).isoformat()
    st.session_state.conversation_history[st.session_state.thread_id] = list(
        st.session_state.messages
    )
    save_conversations(st.session_state.conversation_history)
    save_conversation_updated(st.session_state.conversation_updated)

for message_index, msg in enumerate(st.session_state.messages):
    with st.chat_message(msg["role"]):
        if msg.get("retry_question"):
            st.error(msg["content"])
            if st.button("Retry", key=f"retry-{message_index}"):
                st.session_state.pending_question = msg["retry_question"]
                st.session_state.messages.pop(message_index)
                st.rerun()
        else:
            st.write(msg["content"])
            render_sources(msg.get("sources", []))

if not st.session_state.messages:
    st.write("Ask about the project's files to get started.")
    st.caption("Try one of these")
    for example in (
        "What does this project do?",
        "Where is the main entry point?",
        "How is the project structured?",
    ):
        if st.button(example, key=f"example-{example}", use_container_width=True):
            st.session_state.pending_question = example
            st.rerun()

if st.session_state.get("messages"):
    export_data = json.dumps(st.session_state.messages, indent=2)
    st.download_button(
        "Export conversation",
        data=export_data,
        file_name="local-rag-conversation.json",
        mime="application/json",
    )

if st.session_state.get("pending_question"):
    pending_question = st.session_state.pop("pending_question")
    submit_question(pending_question)

question = st.chat_input("Ask something about this project...")

if question:
    submit_question(question)