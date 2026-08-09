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

if not os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
    raise RuntimeError(
        "AWS_BEARER_TOKEN_BEDROCK is not set. Add your Bedrock API key to "
        ".env - see .env.example."
    )

embeddings = BedrockEmbeddings(
    model_id=config.EMBED_MODEL_ID,
    region_name=config.AWS_REGION,
)

llm = ChatBedrockConverse(
    model_id=config.CHAT_MODEL_ID,
    region_name=config.AWS_REGION,
    max_tokens=1024,
)