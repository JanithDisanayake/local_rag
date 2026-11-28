"""
Sets up the LangChain objects that talk to Bedrock - everything else in this
project (indexer.py, graph.py) imports `embeddings` and `llm` from here
rather than calling boto3 directly.

Authenticates with a Bedrock API key (bearer token), loaded from .env by
config.py into AWS_BEARER_TOKEN_BEDROCK. ChatBedrockConverse picks that env
var up on its own; BedrockEmbeddings uses the same boto3 credential
resolution, so no key ever needs to be passed explicitly here.
"""

import os
from langchain_aws import ChatBedrockConverse, BedrockEmbeddings

import config


class BedrockConfigurationError(RuntimeError):
    """Raised when Bedrock is used without the required local configuration."""


def _require_bedrock_token():
    if not os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
        raise BedrockConfigurationError(
            "Bedrock API key is not configured. Create a .env file in "
            f"{config.DATA_DIR} containing AWS_BEARER_TOKEN_BEDROCK=<your key> "
            "(see .env.example), then try again."
        )


class ActionableBedrockEmbeddings(BedrockEmbeddings):
    def embed_documents(self, texts):
        _require_bedrock_token()
        return super().embed_documents(texts)

    def embed_query(self, text):
        _require_bedrock_token()
        return super().embed_query(text)


class ActionableChatBedrockConverse(ChatBedrockConverse):
    def invoke(self, *args, **kwargs):
        _require_bedrock_token()
        return super().invoke(*args, **kwargs)

embeddings = ActionableBedrockEmbeddings(
    model_id=config.EMBED_MODEL_ID,
    region_name=config.AWS_REGION,
)

llm = ActionableChatBedrockConverse(
    model_id=config.CHAT_MODEL_ID,
    region_name=config.AWS_REGION,
    max_tokens=1024,
)