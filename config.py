"""All the settings you might want to change, in one place."""

import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))   # .local_rag/ itself
PROJECT_DIR = os.path.dirname(BASE_DIR)                  # the project it lives in

# Loads AWS_BEARER_TOKEN_BEDROCK (and optionally AWS_REGION) from .local_rag/.env
# so your API key doesn't need to be exported in your shell every session.
load_dotenv(os.path.join(BASE_DIR, ".env"))

# --- Bedrock models (verify these for your account, see README) ---
AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
S3_VECTOR_BUCKET = os.environ.get("S3_VECTOR_BUCKET", "")
S3_VECTOR_INDEX = os.environ.get("S3_VECTOR_INDEX", "")
EMBED_MODEL_ID = "amazon.titan-embed-text-v2:0"
CHAT_MODEL_ID = "openai.gpt-oss-120b-1:0"

# --- Local vector store (kept inside .local_rag, not the project root) ---
CHROMA_DIR = os.path.join(BASE_DIR, "chroma_db")
COLLECTION_NAME = "project_docs"
INDEX_STATUS_PATH = os.path.join(CHROMA_DIR, "index_status.json")
CONVERSATIONS_PATH = os.path.join(CHROMA_DIR, "conversations.json")
CONVERSATION_NAMES_PATH = os.path.join(CHROMA_DIR, "conversation_names.json")
CONVERSATION_UPDATED_PATH = os.path.join(CHROMA_DIR, "conversation_updated.json")

# --- Chunking ---
CHUNK_SIZE = 1000
CHUNK_OVERLAP = 150
TOP_K = 5
