"""
Everything that talks to Bedrock lives here: two functions.

  embed(text)            -> vector for a piece of text
  ask(question, chunks)  -> Claude's answer, grounded in retrieved chunks

Authenticates with a Bedrock API key (bearer token) rather than a full IAM
access key/secret pair. boto3 reads it automatically from the
AWS_BEARER_TOKEN_BEDROCK environment variable, which config.py loads from
.local_rag/.env.
"""

import os
import json
import boto3
import config

if not os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):
    raise RuntimeError(
        "AWS_BEARER_TOKEN_BEDROCK is not set. Add your Bedrock API key to "
        ".local_rag/.env - see .env.example."
    )

client = boto3.client("bedrock-runtime", region_name=config.AWS_REGION)


def embed(text):
    """Turn text into a vector using Titan Text Embeddings v2."""
    body = json.dumps({"inputText": text})
    response = client.invoke_model(modelId=config.EMBED_MODEL_ID, body=body)
    return json.loads(response["body"].read())["embedding"]


def ask(question, chunks):
    """Ask Claude a question, grounded only in the given context chunks."""
    context = "\n\n".join(f"[{c['source']}]\n{c['text']}" for c in chunks)

    system_prompt = (
        "Answer the question using only the context below. "
        "If the answer isn't in the context, say you don't know. "
        "Mention which source file your answer came from."
    )

    response = client.converse(
        modelId=config.CHAT_MODEL_ID,
        system=[{"text": system_prompt}],
        messages=[{"role": "user", "content": [{"text": f"Context:\n{context}\n\nQuestion: {question}"}]}],
        inferenceConfig={"maxTokens": 1024},
    )

    # Some models return multiple content blocks (e.g. a reasoning block
    # followed by the actual answer) - collect every block that has text,
    # rather than assuming the first block is always the answer.
    blocks = response["output"]["message"]["content"]
    text_parts = [block["text"] for block in blocks if "text" in block]
    return "\n".join(text_parts).strip()