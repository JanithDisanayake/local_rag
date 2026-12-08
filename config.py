# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""All the settings you might want to change, in one place."""

import os
import platformdirs
from dotenv import load_dotenv

# The app indexes the folder it is placed in. The launcher sets these for the
# desktop app; running from source, the checkout (e.g. a hidden .local_rag/)
# sits inside the folder it indexes, just like the packaged app does.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))   # application files
APP_DIR = os.environ.get("LOCAL_RAG_APP_DIR", BASE_DIR)  # never indexed
PROJECT_DIR = os.environ.get("LOCAL_RAG_DOCUMENTS_DIR", os.path.dirname(BASE_DIR))
DATA_DIR = os.environ.get("LOCAL_RAG_DATA_DIR", os.path.join(BASE_DIR, "data"))

# Per-user settings shared by every folder (the AI keys you enter in the
# app is saved here, so it is entered once per computer, not once per folder).
USER_CONFIG_DIR = os.environ.get("LOCAL_RAG_CONFIG_DIR") or platformdirs.user_config_dir(
    "LocalRAG", appauthor=False
)
USER_ENV_PATH = os.path.join(USER_CONFIG_DIR, ".env")
SETTINGS_PATH = os.path.join(USER_CONFIG_DIR, "settings.json")  # chosen provider/models

# Loads AWS_BEARER_TOKEN_BEDROCK (and optionally AWS_REGION) from .env so your
# API key doesn't need to be exported in your shell every session. Earlier
# files win: a folder's own .env, then the per-user one, then the source one.
load_dotenv(os.path.join(DATA_DIR, ".env"))
load_dotenv(USER_ENV_PATH)
load_dotenv(os.path.join(BASE_DIR, ".env"))

# --- AWS Bedrock defaults (the AI provider is chosen in the app) ---
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
S3_VECTOR_BUCKET = os.environ.get("S3_VECTOR_BUCKET", "")
S3_VECTOR_INDEX = os.environ.get("S3_VECTOR_INDEX", "")
EMBED_MODEL_ID = "amazon.titan-embed-text-v2:0"
CHAT_MODEL_ID = "openai.gpt-oss-120b-1:0"

# --- Local user data ---
CHROMA_DIR = os.path.join(DATA_DIR, "chroma_db")
COLLECTION_NAME = "project_docs"
INDEX_STATUS_PATH = os.path.join(CHROMA_DIR, "index_status.json")
EXCLUDED_SOURCES_PATH = os.path.join(CHROMA_DIR, "excluded_sources.json")  # removed in the app
CONVERSATIONS_PATH = os.path.join(CHROMA_DIR, "conversations.json")
CONVERSATION_NAMES_PATH = os.path.join(CHROMA_DIR, "conversation_names.json")
CONVERSATION_UPDATED_PATH = os.path.join(CHROMA_DIR, "conversation_updated.json")

# --- Chunking ---
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
TOP_K = 5
