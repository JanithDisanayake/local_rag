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
import providers
from graph import ask
from vectorstore import get_vectorstore
from indexer import SUPPORTED_EXTENSIONS, build_index, get_index_status, save_upload
from s3vectors_sync import cmd_backup, cmd_restore, cmd_setup, cmd_status

st.set_page_config(page_title="Local RAG", page_icon="🔎")
st.markdown(
    """
    <style>
    div[data-testid="stVerticalBlock"][class*="st-key-conversation-row-"] {
        border: 1px solid rgba(128, 128, 128, 0.25);
        border-radius: 6px;
        padding: 0.15rem 0.25rem;
        margin-bottom: 0.35rem;
    }
    div[data-testid="stVerticalBlock"][class*="st-key-conversation-row-"] button {
        border-color: transparent;
        background: transparent;
    }
    div[data-testid="stVerticalBlock"][class*="st-key-conversation-row-"]
    div[data-testid="stVerticalBlock"][class*="st-key-edit-"] button,
    div[data-testid="stVerticalBlock"][class*="st-key-conversation-row-"]
    div[data-testid="stVerticalBlock"][class*="st-key-delete-"] button {
        opacity: 0;
        pointer-events: none;
        transition: opacity 120ms ease-in-out;
    }
    div[data-testid="stVerticalBlock"][class*="st-key-conversation-row-"]:hover
    div[data-testid="stVerticalBlock"][class*="st-key-edit-"] button,
    div[data-testid="stVerticalBlock"][class*="st-key-conversation-row-"]:hover
    div[data-testid="stVerticalBlock"][class*="st-key-delete-"] button {
        opacity: 1;
        pointer-events: auto;
    }
    div[data-testid="stModal"] {
        background: transparent !important;
        backdrop-filter: none !important;
        -webkit-backdrop-filter: none !important;
        pointer-events: none !important;
    }
    div[role="dialog"] {
        position: fixed !important;
        top: 1rem !important;
        left: auto !important;
        right: 1rem !important;
        transform: none !important;
        width: min(28rem, calc(100vw - 3rem)) !important;
        margin: 0 !important;
        pointer-events: auto !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.cache_data(ttl=600, show_spinner=False)
def cached_chat_models(provider_id, credentials_fingerprint):
    """Model list per provider; refetched when its credentials change."""
    return providers.list_chat_models(provider_id)


def credentials_fingerprint(provider_id):
    return "|".join(
        str(hash(os.environ.get(c.env, ""))) for c in providers.PROVIDERS[provider_id].credentials
    )


def provider_panel(prefix, problem=None):
    """Choose the AI provider, models and keys. Saves and reruns on submit."""
    settings = providers.load_settings()
    if problem:
        st.error(problem)

    provider_ids = list(providers.PROVIDERS)
    provider_id = st.selectbox(
        "Chat provider",
        provider_ids,
        index=provider_ids.index(settings.chat_provider),
        format_func=lambda pid: providers.PROVIDERS[pid].label,
        key=f"{prefix}-provider",
    )
    provider = providers.PROVIDERS[provider_id]
    if provider.help:
        st.caption(provider.help)

    models = cached_chat_models(provider_id, credentials_fingerprint(provider_id))
    current_model = (
        settings.chat_model_or_default if provider_id == settings.chat_provider
        else provider.default_chat_model
    )
    if current_model and current_model not in models:
        models = [current_model, *models]
    model = st.selectbox(
        "Chat model",
        models,
        index=models.index(current_model) if current_model in models else None,
        accept_new_options=True,
        placeholder="Choose or type a model ID",
        key=f"{prefix}-model-{provider_id}",
    )

    choices = providers.embedding_choices()
    embedding_options = list(choices)
    if provider_id == settings.chat_provider:
        current_embedding = settings.embedding
    else:
        current_embedding = providers.default_embedding_for(provider_id)
    embedding = st.selectbox(
        "Embeddings (used to search your documents)",
        embedding_options,
        index=embedding_options.index(current_embedding),
        format_func=choices.get,
        key=f"{prefix}-embedding-{provider_id}",
    )
    if prefix == "sidebar" and embedding != settings.embedding:
        st.caption(
            "Changing embeddings builds a separate index for this folder; "
            "the current one is kept if you switch back."
        )

    candidate = providers.Settings(provider_id, model or "", embedding)
    entered = {}
    for used_id in providers.providers_in_use(candidate):
        for credential in providers.PROVIDERS[used_id].credentials:
            saved = os.environ.get(credential.env, "")
            if credential.secret:
                value = st.text_input(
                    credential.label,
                    type="password",
                    placeholder="Saved - leave blank to keep" if saved else "",
                    key=f"{prefix}-{credential.env}",
                )
            else:
                value = st.text_input(
                    credential.label,
                    value=saved or credential.default,
                    key=f"{prefix}-{credential.env}",
                )
            if value.strip() and value.strip() != saved:
                entered[credential.env] = value.strip()

    if st.button("Save", type="primary", use_container_width=True, key=f"{prefix}-save"):
        if not model:
            st.error("Choose a chat model.")
            return
        missing = [
            c.label for c in providers.missing_credentials(candidate)
            if c.env not in entered
        ]
        if missing:
            st.error("Enter: " + ", ".join(missing))
            return
        if entered:
            providers.save_credentials(entered)
        providers.save_settings(candidate)
        cached_chat_models.clear()
        st.rerun()


def ai_setup_page(problem=None):
    """Full-page setup shown until the chosen providers have their keys."""
    st.title("Local RAG")
    st.write(
        "Local RAG answers questions about the documents in "
        f"`{config.PROJECT_DIR}`. Choose the AI service to use and enter its "
        "key. Keys are saved for your user account on this computer, so you "
        "only enter them once."
    )
    with st.container(border=True):
        provider_panel("setup", problem)
    st.stop()


if providers.missing_credentials(providers.load_settings()):
    ai_setup_page()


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


@st.dialog("S3 Vectors")
def show_sync_result(command, succeeded, output, error_message=""):
    if succeeded:
        st.success(f"{command.title()} complete")
    else:
        st.error(f"{command.title()} failed: {error_message}")
    if output:
        st.code(output)


def run_sync_command(command):
    """Run a sync command with the same settings used by the CLI."""
    if not config.S3_VECTOR_BUCKET or not config.S3_VECTOR_INDEX:
        show_sync_result(
            command,
            False,
            "",
            "Set S3_VECTOR_BUCKET and S3_VECTOR_INDEX in .env first.",
        )
        return

    args = SimpleNamespace(
        bucket=config.S3_VECTOR_BUCKET,
        index=config.S3_VECTOR_INDEX,
        chroma_path=config.CHROMA_DIR,
        collection=providers.collection_name(providers.load_settings().embedding),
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
        show_sync_result(command, False, output.getvalue(), str(error))
    else:
        show_sync_result(command, True, output.getvalue())


@st.dialog("Roar database")
def show_pg_sync_result(command, succeeded, output, error_message=""):
    if succeeded:
        st.success(f"{command.title()} complete")
    else:
        st.error(f"{command.title()} failed: {error_message}")
    if output:
        st.code(output)


def run_pg_sync_command(command):
    """Mirror the index to the hosted Postgres + pgvector database (DATABASE_URL)."""
    import pgvector_sync

    args = SimpleNamespace(
        database_url=config.DATABASE_URL,
        chroma_path=config.CHROMA_DIR,
        collection=providers.collection_name(providers.load_settings().embedding),
        dimensions=pgvector_sync.DEFAULT_DIMENSIONS,
        full=False,
    )
    output = io.StringIO()
    command_function = {
        "setup": pgvector_sync.cmd_setup,
        "status": pgvector_sync.cmd_status,
        "backup": pgvector_sync.cmd_backup,
        "restore": pgvector_sync.cmd_restore,
    }[command]
    try:
        with contextlib.redirect_stdout(output):
            command_function(args)
    except (Exception, SystemExit) as error:
        show_pg_sync_result(command, False, output.getvalue(), str(error))
    else:
        show_pg_sync_result(command, True, output.getvalue())


refresh_requested = st.session_state.pop("refresh_index_requested", False)


def ensure_index(refresh=False):
    vectorstore = get_vectorstore()
    if refresh or not vectorstore.get()["ids"]:
        message = "Refreshing index..." if refresh else "Building index from this project's files..."
        with st.spinner(message):
            build_index(vectorstore)
    return get_index_status(vectorstore)


try:
    index_status = ensure_index(refresh_requested)
except Exception as error:  # botocore ClientError; imported lazily by boto3
    if isinstance(error, providers.ProviderConfigurationError):
        ai_setup_page(str(error))
    if not providers.is_rejected_key(error):
        raise
    ai_setup_page(f"The embeddings service rejected the key: {error}")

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
if "editing_thread_id" not in st.session_state:
    st.session_state.editing_thread_id = None
if "deleting_thread_id" not in st.session_state:
    st.session_state.deleting_thread_id = None


def open_conversation(thread_id):
    st.session_state.conversation_history[st.session_state.thread_id] = list(
        st.session_state.messages
    )
    st.session_state.thread_id = thread_id
    st.session_state.messages = list(
        st.session_state.conversation_history[thread_id]
    )
    st.query_params["conversation"] = thread_id
    save_conversations(st.session_state.conversation_history)
    st.rerun()


def delete_conversation(thread_id):
    st.session_state.conversation_history.pop(thread_id, None)
    st.session_state.conversation_names.pop(thread_id, None)
    st.session_state.conversation_updated.pop(thread_id, None)
    st.session_state.hydrated_threads.discard(thread_id)
    if thread_id == st.session_state.thread_id:
        st.session_state.thread_id = str(uuid.uuid4())
        st.session_state.messages = []
        st.session_state.conversation_history[st.session_state.thread_id] = []
        st.session_state.hydrated_threads.add(st.session_state.thread_id)
        st.session_state.conversation_updated[st.session_state.thread_id] = datetime.now(
            timezone.utc
        ).isoformat()
        st.query_params["conversation"] = st.session_state.thread_id
    save_conversations(st.session_state.conversation_history)
    save_conversation_names(st.session_state.conversation_names)
    save_conversation_updated(st.session_state.conversation_updated)
    st.session_state.editing_thread_id = None
    st.session_state.deleting_thread_id = None
    st.rerun()


@st.dialog("Rename conversation")
def rename_conversation_dialog(thread_id):
    new_name = st.text_input(
        "Conversation name",
        value=st.session_state.conversation_names.get(thread_id, ""),
        key=f"dialog-name-{thread_id}",
    )
    st.caption("Save this new conversation name?")
    confirm_column, cancel_column = st.columns(2)
    with confirm_column:
        if st.button("Save", type="primary", use_container_width=True):
            if new_name.strip():
                st.session_state.conversation_names[thread_id] = new_name.strip()
            else:
                st.session_state.conversation_names.pop(thread_id, None)
            save_conversation_names(st.session_state.conversation_names)
            st.session_state.editing_thread_id = None
            st.rerun()
    with cancel_column:
        if st.button("Cancel", use_container_width=True):
            st.session_state.editing_thread_id = None
            st.rerun()


@st.dialog("Delete conversation")
def delete_conversation_dialog(thread_id):
    st.warning("Delete this conversation permanently?")
    confirm_column, cancel_column = st.columns(2)
    with confirm_column:
        if st.button("Delete", type="primary", use_container_width=True):
            delete_conversation(thread_id)
    with cancel_column:
        if st.button("Cancel", use_container_width=True):
            st.session_state.deleting_thread_id = None
            st.rerun()


with st.sidebar:
    if st.button(
        "New conversation",
        icon=":material/add:",
        type="primary",
        use_container_width=True,
    ):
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

    with st.container(border=True):
        folder_name = os.path.basename(os.path.normpath(config.PROJECT_DIR)) or config.PROJECT_DIR
        st.markdown(f":material/folder: **{folder_name}**", help=config.PROJECT_DIR)
        count_column, refresh_column = st.columns([0.78, 0.22], vertical_alignment="center")
        with count_column:
            st.caption(
                f"{index_status['file_count']} files · {index_status['chunk_count']} chunks indexed"
            )
        with refresh_column:
            if st.button(
                "",
                icon=":material/refresh:",
                help="Re-index the folder (picks up new, changed and deleted files)",
                key="refresh-index",
                use_container_width=True,
            ):
                st.session_state.refresh_index_requested = True
                st.rerun()

        with st.popover("Add documents", icon=":material/upload_file:", use_container_width=True):
            with st.form("add-documents", clear_on_submit=True, border=False):
                uploads = st.file_uploader(
                    "Files are copied into the folder and indexed",
                    type=[extension.lstrip(".") for extension in SUPPORTED_EXTENSIONS],
                    accept_multiple_files=True,
                )
                if st.form_submit_button("Add and index", type="primary", use_container_width=True):
                    if uploads:
                        saved = [
                            os.path.basename(save_upload(upload.name, upload.getvalue()))
                            for upload in uploads
                        ]
                        st.session_state.uploaded_files = saved
                        st.session_state.refresh_index_requested = True
                        st.rerun()
        if st.session_state.get("uploaded_files"):
            st.success("Added: " + ", ".join(st.session_state.pop("uploaded_files")))

    active = providers.load_settings()
    with st.expander(
        f"AI provider: {providers.PROVIDERS[active.chat_provider].label}",
        icon=":material/smart_toy:",
    ):
        st.caption(f"Model: {active.chat_model_or_default}")
        provider_panel("sidebar")

    if st.session_state.conversation_history:
        st.markdown("**Conversation history**")
        # Scroll inside a fixed box only once the list gets long.
        many = len(st.session_state.conversation_history) > 5
        with st.container(height=320 if many else "content", border=False):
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
                with st.container(key=f"conversation-row-{history_thread_id}"):
                    conversation_column, edit_column, delete_column = st.columns([0.72, 0.14, 0.14])
                    with conversation_column:
                        if st.button(
                            label or "New conversation",
                            key=f"conversation-{history_thread_id}",
                            use_container_width=True,
                            disabled=history_thread_id == st.session_state.thread_id,
                        ):
                            open_conversation(history_thread_id)
                    with edit_column:
                        if st.button(
                            "",
                            icon=":material/edit:",
                            help="Edit conversation name",
                            key=f"edit-{history_thread_id}",
                        ):
                            st.session_state.editing_thread_id = history_thread_id
                            st.session_state.deleting_thread_id = None
                            st.rerun()
                    with delete_column:
                        if st.button(
                            "",
                            icon=":material/delete:",
                            help="Delete conversation",
                            key=f"delete-{history_thread_id}",
                        ):
                            st.session_state.deleting_thread_id = history_thread_id
                            st.session_state.editing_thread_id = None
                            st.rerun()



    st.divider()
    with st.expander("Cloud backup (S3 Vectors)", icon=":material/cloud:"):
        sync_columns = st.columns(4)
        for column, (command, icon, label) in zip(
            sync_columns,
            (
                ("setup", ":material/settings:", "Set up S3 Vectors"),
                ("status", ":material/info:", "Show S3 Vectors status"),
                ("backup", ":material/cloud_upload:", "Back up to S3 Vectors"),
                ("restore", ":material/cloud_download:", "Restore from S3 Vectors"),
            ),
        ):
            with column:
                if st.button(
                    "", icon=icon, help=label, key=f"s3-{command}", use_container_width=True
                ):
                    run_sync_command(command)

    if config.DATABASE_URL:
        with st.expander("Cloud backup (Roar database)", icon=":material/database:"):
            pg_columns = st.columns(4)
            for column, (command, icon, label) in zip(
                pg_columns,
                (
                    ("setup", ":material/settings:", "Set up the Roar database"),
                    ("status", ":material/info:", "Show Roar database status"),
                    ("backup", ":material/cloud_upload:", "Back up to the Roar database"),
                    ("restore", ":material/cloud_download:", "Restore from the Roar database"),
                ),
            ):
                with column:
                    if st.button(
                        "", icon=icon, help=label, key=f"pg-{command}", use_container_width=True
                    ):
                        run_pg_sync_command(command)

if st.session_state.editing_thread_id:
    rename_conversation_dialog(st.session_state.editing_thread_id)
elif st.session_state.deleting_thread_id:
    delete_conversation_dialog(st.session_state.deleting_thread_id)

st.title("Local RAG")
st.caption(
    f"Scoped to {config.PROJECT_DIR} - {index_status['file_count']} files, "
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
                if providers.is_rejected_key(error):
                    answer += " - check the key under 'AI provider' in the sidebar."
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