# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""Saved conversations, shared by the Streamlit app and the API server.

Three JSON files in the folder's data directory, kept in the format the app
has always used so existing history keeps working:

* ``conversations.json``: ``{thread_id: [message, ...]}``
* ``conversation_names.json``: ``{thread_id: name}`` (only renamed ones)
* ``conversation_updated.json``: ``{thread_id: ISO time of last change}``

A message is ``{"role": "user" | "assistant", "content": str}``; answers also
carry ``"sources"``, and a failed answer carries ``"retry_question"``. This
interface adds ``"passages"`` (what ``[1]``, ``[2]`` in an answer point to) and
``"error"`` (why there is no answer) or ``"stopped"`` (it was cut short).
"""

import json
import os
import uuid
from datetime import datetime, timezone

import config

UNTITLED = "New conversation"
TITLE_LENGTH = 80  # the interface shortens it to fit


def _load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary_path = f"{path}.tmp"
    with open(temporary_path, "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
    os.replace(temporary_path, path)


def load_conversations():
    return _load(config.CONVERSATIONS_PATH)


def save_conversations(conversations):
    _save(config.CONVERSATIONS_PATH, conversations)


def load_conversation_names():
    return _load(config.CONVERSATION_NAMES_PATH)


def save_conversation_names(names):
    _save(config.CONVERSATION_NAMES_PATH, names)


def load_conversation_updated():
    return _load(config.CONVERSATION_UPDATED_PATH)


def save_conversation_updated(updated):
    _save(config.CONVERSATION_UPDATED_PATH, updated)


def now():
    return datetime.now(timezone.utc).isoformat()


def title(messages, name=None):
    """The name given to a conversation, else the start of its first question."""
    if name:
        return name
    first_question = next(
        (message["content"] for message in messages if message.get("role") == "user"),
        "",
    )
    return first_question[:TITLE_LENGTH] or UNTITLED


def summaries():
    """All conversations, most recently changed first."""
    conversations = load_conversations()
    names = load_conversation_names()
    updated = load_conversation_updated()
    ordered = sorted(
        enumerate(conversations),
        key=lambda item: (bool(updated.get(item[1])), updated.get(item[1], ""), item[0]),
        reverse=True,
    )
    return [
        {
            "id": thread_id,
            "title": title(conversations[thread_id], names.get(thread_id)),
            "name": names.get(thread_id),
            "updated": updated.get(thread_id),
            "message_count": len(conversations[thread_id]),
        }
        for _, thread_id in ordered
    ]


def exists(thread_id):
    return thread_id in load_conversations()


def get_messages(thread_id):
    """Messages of one conversation, or None if there is no such conversation."""
    return load_conversations().get(thread_id)


def create():
    """Start a conversation, reusing an empty one if there is one."""
    conversations = load_conversations()
    thread_id = next((tid for tid, messages in conversations.items() if not messages), None)
    if thread_id is None:
        thread_id = str(uuid.uuid4())
        conversations[thread_id] = []
        save_conversations(conversations)
    updated = load_conversation_updated()
    updated[thread_id] = now()
    save_conversation_updated(updated)
    return thread_id


def rename(thread_id, name):
    """Give a conversation a name; a blank name goes back to the first question."""
    names = load_conversation_names()
    if name and name.strip():
        names[thread_id] = name.strip()
    else:
        names.pop(thread_id, None)
    save_conversation_names(names)


def delete(thread_id):
    conversations = load_conversations()
    names = load_conversation_names()
    updated = load_conversation_updated()
    found = conversations.pop(thread_id, None) is not None
    names.pop(thread_id, None)
    updated.pop(thread_id, None)
    save_conversations(conversations)
    save_conversation_names(names)
    save_conversation_updated(updated)
    return found


def set_messages(thread_id, messages):
    """Replace a conversation's messages and mark it as just changed."""
    conversations = load_conversations()
    conversations[thread_id] = list(messages)
    save_conversations(conversations)
    updated = load_conversation_updated()
    updated[thread_id] = now()
    save_conversation_updated(updated)
