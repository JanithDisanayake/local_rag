#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""
s3vectors_sync.py

Migrate / sync a local Chroma persistent collection with Amazon S3 Vectors,
so you (and a friend) can share vector data without passing chroma_db/ files
around directly.

Commands:
  setup     - one-time: create the S3 vector bucket + index
  backup    - push local Chroma data into S3 Vectors (full or incremental)
  restore   - pull data from S3 Vectors into a local Chroma collection
  status    - show counts on both sides

Requirements:
  pip install boto3 chromadb --break-system-packages

AWS credentials must already be configured (env vars, ~/.aws/credentials, or SSO).
The IAM identity needs s3vectors:* permissions on the target bucket/index.

--------------------------------------------------------------------------
FIRST TIME (you):
  python s3vectors_sync.py --bucket local-rag-vectors --index local-rag-index --chroma-path "./chroma_db" --collection project_docs setup
  python s3vectors_sync.py --bucket local-rag-vectors --index local-rag-index --chroma-path "./chroma_db" --collection project_docs backup --full

EVERY TIME AFTER (you, after re-ingesting / updating docs):
  python s3vectors_sync.py --bucket local-rag-vectors --index local-rag-index --chroma-path "./chroma_db" --collection project_docs backup

FRIEND'S SIDE (pull it down into their own local Chroma):
  python s3vectors_sync.py --bucket local-rag-vectors --index local-rag-index --chroma-path "./chroma_db" --collection project_docs restore
--------------------------------------------------------------------------
"""

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import boto3
import chromadb

# ---------------------------------------------------------------------------
# Config defaults - override via CLI flags
# ---------------------------------------------------------------------------
DEFAULT_CHROMA_PATH = "./chroma_db"
DEFAULT_COLLECTION = "project_docs"
# Kept in the data folder when the launcher sets it, so a packaged app never
# writes into its current directory (often read-only, e.g. "/" on macOS).
MANIFEST_PATH = os.path.join(os.environ.get("LOCAL_RAG_DATA_DIR", "."), "s3vectors_manifest.json")
BATCH_SIZE = 200  # vectors per put_vectors / delete_vectors call (stay well under API limits)
DISTANCE_METRIC = "cosine"  # match whatever your Chroma collection uses


def get_client(region):
    return boto3.client("s3vectors", region_name=region)


def content_hash(document, metadata):
    """Fingerprint a chunk's content + metadata so we can detect changes for incremental sync."""
    payload = json.dumps({"doc": document, "meta": metadata}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load_manifest():
    p = Path(MANIFEST_PATH)
    if p.exists():
        return json.loads(p.read_text())
    return {}


def save_manifest(manifest):
    p = Path(MANIFEST_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, indent=2))


# ---------------------------------------------------------------------------
# setup
# ---------------------------------------------------------------------------
def cmd_setup(args):
    client = get_client(args.region)

    print(f"Creating vector bucket '{args.bucket}' (if it doesn't already exist)...")
    try:
        client.create_vector_bucket(vectorBucketName=args.bucket)
        print("  Created.")
    except client.exceptions.ConflictException:
        print("  Already exists, skipping.")
    except Exception as e:
        # Some SDK versions raise a generic ClientError instead of a typed exception
        if "ConflictException" in str(e) or "already exists" in str(e).lower():
            print("  Already exists, skipping.")
        else:
            raise

    # Figure out embedding dimensionality from the local Chroma collection
    coll = get_chroma_collection(args.chroma_path, args.collection)
    peek = coll.peek(limit=1)
    # After (works whether peek() returns a list or a numpy array):
    if len(peek["embeddings"]) == 0:
        print("ERROR: local Chroma collection is empty - can't infer vector dimension.")
        sys.exit(1)
    dimension = len(peek["embeddings"][0])
    print(f"Detected embedding dimension: {dimension}")

    print(f"Creating vector index '{args.index}' in bucket '{args.bucket}'...")
    try:
        client.create_index(
            vectorBucketName=args.bucket,
            indexName=args.index,
            dataType="float32",
            dimension=dimension,
            distanceMetric=DISTANCE_METRIC,
            metadataConfiguration={
                # keep the full chunk text out of the filterable metadata size limit
                "nonFilterableMetadataKeys": ["text"]
            },
        )
        print("  Created.")
    except client.exceptions.ConflictException:
        print("  Already exists, skipping.")
    except Exception as e:
        if "ConflictException" in str(e) or "already exists" in str(e).lower():
            print("  Already exists, skipping.")
        else:
            raise

    print("\nSetup complete. Next step:")
    print(f"  python s3vectors_sync.py --bucket {args.bucket} --index {args.index} --chroma-path {args.chroma_path} --collection {args.collection} backup --full")


# ---------------------------------------------------------------------------
# chroma helpers
# ---------------------------------------------------------------------------
def get_chroma_collection(chroma_path, collection_name):
    client = chromadb.PersistentClient(path=chroma_path)
    return client.get_or_create_collection(collection_name)


def fetch_all_chroma(coll):
    """Chroma's get() with no ids returns everything; batch it for large collections."""
    total = coll.count()
    if total == 0:
        return {"ids": [], "documents": [], "metadatas": [], "embeddings": []}

    ids, docs, metas, embs = [], [], [], []
    offset = 0
    page = 500
    while offset < total:
        chunk = coll.get(
            include=["documents", "metadatas", "embeddings"],
            limit=page,
            offset=offset,
        )
        ids.extend(chunk["ids"])
        docs.extend(chunk["documents"])
        metas.extend(chunk["metadatas"])
        embs.extend(chunk["embeddings"])
        offset += page
    return {"ids": ids, "documents": docs, "metadatas": metas, "embeddings": embs}


# ---------------------------------------------------------------------------
# backup (Chroma -> S3 Vectors)
# ---------------------------------------------------------------------------
def cmd_backup(args):
    client = get_client(args.region)
    coll = get_chroma_collection(args.chroma_path, args.collection)

    print("Reading local Chroma collection...")
    data = fetch_all_chroma(coll)
    ids = data["ids"]
    print(f"  {len(ids)} chunks found locally.")

    manifest = {} if args.full else load_manifest()
    to_upsert = []
    new_manifest = {}

    for i, doc_id in enumerate(ids):
        doc = data["documents"][i]
        meta = data["metadatas"][i] or {}
        emb = data["embeddings"][i]
        h = content_hash(doc, meta)
        new_manifest[doc_id] = h

        if args.full or manifest.get(doc_id) != h:
            to_upsert.append(
                {
                    "key": doc_id,
                    "data": {"float32": [float(x) for x in emb]},
                    "metadata": {"text": doc, **{k: v for k, v in meta.items() if v is not None}},
                }
            )

    # Anything in the old manifest but not in the new local data = deleted locally
    to_delete = [doc_id for doc_id in manifest if doc_id not in new_manifest] if not args.full else []

    print(f"  {len(to_upsert)} chunks to upload (new or changed).")
    print(f"  {len(to_delete)} chunks to delete (removed locally).")

    if not to_upsert and not to_delete:
        print("Nothing to sync - S3 Vectors is already up to date.")
        return

    # Upload in batches
    for i in range(0, len(to_upsert), BATCH_SIZE):
        batch = to_upsert[i : i + BATCH_SIZE]
        client.put_vectors(
            vectorBucketName=args.bucket,
            indexName=args.index,
            vectors=batch,
        )
        print(f"  Uploaded {min(i + BATCH_SIZE, len(to_upsert))}/{len(to_upsert)}")

    # Delete removed ones in batches
    for i in range(0, len(to_delete), BATCH_SIZE):
        batch = to_delete[i : i + BATCH_SIZE]
        client.delete_vectors(
            vectorBucketName=args.bucket,
            indexName=args.index,
            keys=batch,
        )
        print(f"  Deleted {min(i + BATCH_SIZE, len(to_delete))}/{len(to_delete)}")

    save_manifest(new_manifest)
    print("\nBackup complete. Manifest saved to", MANIFEST_PATH)


# ---------------------------------------------------------------------------
# restore (S3 Vectors -> Chroma)
# ---------------------------------------------------------------------------
def cmd_restore(args):
    client = get_client(args.region)

    print(f"Listing vectors in s3://{args.bucket}/{args.index} ...")
    all_vectors = []
    next_token = None
    while True:
        kwargs = {
            "vectorBucketName": args.bucket,
            "indexName": args.index,
            "returnData": True,
            "returnMetadata": True,
            "maxResults": 500,
        }
        if next_token:
            kwargs["nextToken"] = next_token
        resp = client.list_vectors(**kwargs)
        all_vectors.extend(resp.get("vectors", []))
        next_token = resp.get("nextToken")
        print(f"  Fetched {len(all_vectors)} so far...")
        if not next_token:
            break

    if not all_vectors:
        print("No vectors found in S3 Vectors index. Nothing to restore.")
        return

    print(f"Total vectors retrieved: {len(all_vectors)}")
    print(f"Writing into local Chroma collection at {args.chroma_path} ...")

    coll = get_chroma_collection(args.chroma_path, args.collection)

    ids, embeddings, documents, metadatas = [], [], [], []
    for v in all_vectors:
        meta = dict(v.get("metadata", {}))
        doc = meta.pop("text", "")
        ids.append(v["key"])
        embeddings.append(v["data"]["float32"])
        documents.append(doc)
        metadatas.append(meta)

    # upsert in batches to avoid huge single calls
    for i in range(0, len(ids), BATCH_SIZE):
        coll.upsert(
            ids=ids[i : i + BATCH_SIZE],
            embeddings=embeddings[i : i + BATCH_SIZE],
            documents=documents[i : i + BATCH_SIZE],
            metadatas=metadatas[i : i + BATCH_SIZE],
        )
        print(f"  Restored {min(i + BATCH_SIZE, len(ids))}/{len(ids)}")

    print("\nRestore complete. Local Chroma collection is now in sync with S3 Vectors.")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------
def cmd_status(args):
    coll = get_chroma_collection(args.chroma_path, args.collection)
    local_count = coll.count()
    print(f"Local Chroma ('{args.collection}'): {local_count} chunks")

    client = get_client(args.region)
    try:
        resp = client.get_index(vectorBucketName=args.bucket, indexName=args.index)
        print(f"S3 Vectors index '{args.index}': exists (dimension={resp['index']['dimension']})")
    except Exception as e:
        print(f"S3 Vectors index '{args.index}': not found or inaccessible ({e})")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Sync local Chroma <-> Amazon S3 Vectors")
    parser.add_argument("--chroma-path", default=DEFAULT_CHROMA_PATH)
    parser.add_argument("--collection", default=DEFAULT_COLLECTION)
    parser.add_argument("--bucket", required=True, help="S3 Vectors bucket name")
    parser.add_argument("--index", required=True, help="S3 Vectors index name")
    parser.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-1"))

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("setup")

    p_backup = sub.add_parser("backup")
    p_backup.add_argument(
        "--full",
        action="store_true",
        help="Force a full re-upload of everything (use for the very first backup).",
    )

    sub.add_parser("restore")
    sub.add_parser("status")

    args = parser.parse_args()

    if args.command == "setup":
        cmd_setup(args)
    elif args.command == "backup":
        cmd_backup(args)
    elif args.command == "restore":
        cmd_restore(args)
    elif args.command == "status":
        cmd_status(args)


if __name__ == "__main__":
    main()
