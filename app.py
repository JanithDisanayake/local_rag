# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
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

SOURCE_URL = "https://github.com/JanithDisanayake/local_rag"

st.set_page_config(
    page_title="Local RAG",
    page_icon="🔎",
    menu_items={
        "Get help": f"{SOURCE_URL}#readme",
        "Report a bug": f"{SOURCE_URL}/issues/new/choose",
        # AGPL section 13: tell people who use this over a network where the
        # source is.
        "About": (
            "**Local RAG** is free software, licensed under the "
            f"[GNU AGPL v3.0 or later]({SOURCE_URL}/blob/main/LICENSE). "
            f"[Source code]({SOURCE_URL})."
        ),
    },
)
st.markdown(
    """
    <style>
    /* Conversation list: compact single-line rows, like other chat apps. */
    .st-key-conversation-list,
    .st-key-conversation-list [data-testid="stVerticalBlock"] { gap: 2px !important; }
    [class*="st-key-conversation-row-"] {
        border-radius: 8px;
        padding: 0;
        margin: 0;
        transition: background 120ms ease-in-out;
    }
    [class*="st-key-conversation-row-"]:hover { background: rgba(128, 128, 128, 0.12); }
    [class*="st-key-conversation-row-"] [data-testid="stHorizontalBlock"] {
        gap: 0;
        align-items: center;
    }
    [class*="st-key-conversation-row-"] button {
        border-color: transparent !important;
        background: transparent !important;
        min-height: 2.1rem;
        padding: 0.2rem 0.4rem;
    }
    [class*="st-key-conversation-"] button,
    [class*="st-key-conversation-"] button > div,
    [class*="st-key-conversation-"] button > div > span { justify-content: flex-start; }
    [class*="st-key-conversation-"] button p {
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        text-align: left;
    }
    /* The open conversation is highlighted instead of greyed out. */
    [class*="st-key-conversation-row-"]:has(button:disabled) {
        background: rgba(128, 128, 128, 0.2);
    }
    [class*="st-key-conversation-"] button:disabled {
        color: inherit !important;
        opacity: 1;
        cursor: default;
    }
    [class*="st-key-conversation-row-"] [class*="st-key-edit-"] button,
    [class*="st-key-conversation-row-"] [class*="st-key-delete-"] button {
        opacity: 0;
        pointer-events: none;
        padding: 0.2rem;
        justify-content: center;
        transition: opacity 120ms ease-in-out;
    }
    [class*="st-key-conversation-row-"]:hover [class*="st-key-edit-"] button,
    [class*="st-key-conversation-row-"]:hover [class*="st-key-delete-"] button {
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
    /* Title and folder button: a slim bar that sticks under the toolbar. */
    .stMainBlockContainer { padding-top: 3.9rem !important; }
    /* The style blocks themselves take no room (their rules still apply). */
    .stMainBlockContainer [data-testid="stElementContainer"]:has(style) { display: none; }
    [data-testid="stLayoutWrapper"]:has(> .st-key-app-header) {
        position: sticky;
        top: 3.75rem;
        z-index: 999;
    }
    .st-key-app-header {
        padding: 0.5rem 0;
        border-bottom: 1px solid rgba(128, 128, 128, 0.2);
    }
    .st-key-app-header [data-testid="stHeaderActionElements"] { display: none; }
    /* Streamlit pulls headings 16 px out of their box (negative margin), which
       put the title on top of the bar's line. Give it a box that fits, so the
       title and buttons centre on one line with equal space above and below. */
    .st-key-app-header [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
    .st-key-app-header h1 { padding: 0 !important; line-height: 1.15 !important; }
    /* A little wider than Streamlit's default column, like other chat apps. */
    .stMainBlockContainer,
    [data-testid="stBottomBlockContainer"] { max-width: 54rem !important; }
    /* Bottom: chat box and model picker close together, little padding. */
    [data-testid="stBottomBlockContainer"] {
        padding-top: 0.5rem !important;
        padding-bottom: 0.5rem !important;
    }
    [data-testid="stBottomBlockContainer"] [data-testid="stVerticalBlock"] { gap: 0.25rem !important; }
    .st-key-folder-toggle button { white-space: nowrap; }
    /* Model picker under the chat box, kept small like other chat apps. */
    .st-key-model-picker { margin-top: 0; }
    .st-key-model-picker div[data-baseweb="select"] > div {
        border-color: transparent;
        background: transparent;
        min-height: 2rem;
    }
    .st-key-model-picker div[data-baseweb="select"] > div:hover {
        border-color: rgba(128, 128, 128, 0.4);
    }
    </style>
    """,
    unsafe_allow_html=True,
)
# The sticky title bar needs a solid background in the current theme, so
# messages scrolling underneath don't show through.
_page_background = "rgb(14, 17, 23)" if st.context.theme.type == "dark" else "white"
st.markdown(
    f"<style>.st-key-app-header {{ background: {_page_background}; }}</style>",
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

    current_model = (
        settings.chat_model_or_default if provider_id == settings.chat_provider
        else provider.default_chat_model
    )
    # Day to day, the model is changed next to the chat box. A model is asked
    # for here only on first setup or when switching to another provider.
    if prefix in ("setup", "first-index") or provider_id != settings.chat_provider:
        models = cached_chat_models(provider_id, credentials_fingerprint(provider_id))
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
    else:
        model = current_model
        st.caption(
            f"Model: **{current_model}** · change it from the picker under the chat box.",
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
    if prefix == "panel" and embedding != settings.embedding:
        st.caption(
            "Changing embeddings builds a separate index for this folder; "
            "the current one is kept if you switch back."
        )

    candidate = providers.Settings(provider_id, model or "", embedding)
    if providers.is_offline(candidate):
        st.success(
            "Fully offline: your documents and questions stay on this computer. "
            "The first index downloads the small search model once (about 80 MB).",
            icon=":material/wifi_off:",
        )
    elif provider_id == providers.LOCAL_CHAT:
        st.warning(
            "Answers run on this computer, but these embeddings send your "
            "documents to an online service while indexing. Pick "
            f"'{providers.LOCAL_EMBEDDING_LABEL}' to work fully offline.",
            icon=":material/cloud_upload:",
        )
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
    """One compact line under the answer, as in other chat apps."""
    if sources:
        st.caption(
            ":material/description: " + " · ".join(f"`{source}`" for source in sources),
        )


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


refresh_requested = st.session_state.pop("refresh_index_requested", False)


def first_index_page(settings):
    """Shown before a folder's first index, so nothing is sent unannounced.

    The setup page only appears when a key is missing; with keys already
    saved (an earlier install, or keys in the environment), this is where
    the person sees which services will read their documents.
    """
    st.title("Local RAG")
    st.write(
        "Before you can ask questions, Local RAG builds a search index of the "
        f"documents in `{config.PROJECT_DIR}`."
    )
    destination = providers.indexing_destination(settings.embedding)
    if destination:
        st.warning(
            f"Indexing sends the text of these documents to **{destination}** "
            "to make them searchable.",
            icon=":material/cloud_upload:",
        )
    else:
        st.success(
            "Indexing runs on this computer: your documents are not sent anywhere. "
            "The first index downloads the small search model once (about 80 MB).",
            icon=":material/lock:",
        )
    chat = providers.PROVIDERS[settings.chat_provider]
    if settings.chat_provider == providers.LOCAL_CHAT:
        st.write(
            f"Questions are answered by **{settings.chat_model_or_default}** on this computer."
        )
    else:
        st.write(
            f"Questions, with the passages found for them, go to **{chat.label}** "
            f"(`{settings.chat_model_or_default}`)."
        )

    if st.button("Start indexing", type="primary", use_container_width=True):
        providers.confirm_indexing(config.PROJECT_DIR, settings.embedding)
        st.rerun()
    with st.expander("Use a different AI service", icon=":material/tune:"):
        provider_panel("first-index")
    st.stop()


def ensure_index(refresh=False):
    if not refresh:
        settings = providers.load_settings()
        if not providers.indexing_confirmed(config.PROJECT_DIR, settings.embedding):
            if not get_vectorstore(settings).get(limit=1)["ids"]:
                first_index_page(settings)
            # An index built before this question existed counts as an answer.
            providers.confirm_indexing(config.PROJECT_DIR, settings.embedding)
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


    if st.session_state.conversation_history:
        st.markdown("**Conversation history**")
        # Scroll inside a fixed box only once the list gets long.
        many = len(st.session_state.conversation_history) > 10
        with st.container(
            height=400 if many else "content", border=False, key="conversation-list"
        ):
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
    st.caption(
        f"Free software under the [AGPL-3.0]({SOURCE_URL}/blob/main/LICENSE) · "
        f"[Source code]({SOURCE_URL})"
    )

if st.session_state.editing_thread_id:
    rename_conversation_dialog(st.session_state.editing_thread_id)
elif st.session_state.deleting_thread_id:
    delete_conversation_dialog(st.session_state.deleting_thread_id)

def folder_panel():
    """The indexed folder and the AI service settings, under the top-right button."""
    st.markdown(f":material/folder: **{folder_name}**")
    st.caption(config.PROJECT_DIR)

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

    with st.expander("Add documents", icon=":material/upload_file:"):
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

    with st.expander("AI provider and keys", icon=":material/smart_toy:"):
        provider_panel("panel")


folder_name = os.path.basename(os.path.normpath(config.PROJECT_DIR)) or config.PROJECT_DIR

# A slim bar that stays at the top while the conversation scrolls.
with st.container(key="app-header"):
    title_column, folder_column = st.columns([0.6, 0.4], vertical_alignment="center")
with title_column:
    st.title("Local RAG")
with folder_column:
    with st.container(
        key="folder-toggle", horizontal=True, horizontal_alignment="right",
        vertical_alignment="center", gap="small",
    ):
        # Filled at the end of the run, so an export includes the newest answer.
        export_slot = st.empty()
        # A popover opens under its button and closes when clicked again or
        # when you click elsewhere, so the panel shows only when wanted.
        with st.popover(
            folder_name,
            icon=":material/folder:",
            width="content",
        ):
            folder_panel()
if st.session_state.get("uploaded_files"):
    st.toast("Added: " + ", ".join(st.session_state.pop("uploaded_files")), icon=":material/check:")


def model_picker():
    """Switch the chat model from under the chat box, like other chat apps."""
    settings = providers.load_settings()
    provider_id = settings.chat_provider
    current_model = settings.chat_model_or_default
    models = cached_chat_models(provider_id, credentials_fingerprint(provider_id))
    if current_model and current_model not in models:
        models = [current_model, *models]

    def save_model():
        chosen = st.session_state.get(f"chat-model-picker-{provider_id}")
        if chosen and chosen != current_model:
            settings.chat_model = chosen
            providers.save_settings(settings)

    label = providers.PROVIDERS[provider_id].label
    if providers.is_offline(settings):
        label = ":material/wifi_off: Offline · " + label
    with st.container(key="model-picker"):
        info_column, picker_column = st.columns([0.55, 0.45], vertical_alignment="center")
        with info_column:
            st.caption(label, help="Change the provider from the folder button at the top right")
        with picker_column:
            st.selectbox(
                "Model",
                models,
                index=models.index(current_model) if current_model in models else None,
                accept_new_options=True,
                placeholder="Choose a model",
                label_visibility="collapsed",
                key=f"chat-model-picker-{provider_id}",
                on_change=save_model,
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
                    answer += " - check the key under the folder button at the top right."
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

if st.session_state.get("pending_question"):
    pending_question = st.session_state.pop("pending_question")
    submit_question(pending_question)

with st.bottom:
    question = st.chat_input("Ask something about this project...")
    model_picker()

if question:
    submit_question(question)

if st.session_state.get("messages"):
    export_slot.download_button(
        "",
        icon=":material/download:",
        help="Export this conversation (JSON)",
        data=json.dumps(st.session_state.messages, indent=2),
        file_name="local-rag-conversation.json",
        mime="application/json",
        key="export-conversation",
    )