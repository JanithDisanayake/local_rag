#!/usr/bin/env python3
"""
pgvector_sync.py

Mirror the local Chroma collection into a hosted PostgreSQL database with the
pgvector extension (for example a Roar AI app database), the same way
s3vectors_sync.py mirrors it into Amazon S3 Vectors. Chroma stays the local
working store; the database is the shared, hosted copy.

Commands:
  setup     - one-time: enable pgvector and create the rag_chunks table
  backup    - push local Chroma data into Postgres (changed chunks only, or --full)
  restore   - pull data from Postgres into a local Chroma collection
  status    - show counts on both sides

The connection comes from --database-url or DATABASE_URL. On Roar AI the
database URL is injected into the deployed app and never shown, so run these
commands (or the Kavi service, which calls the same functions) inside that app.

  python pgvector_sync.py setup
  python pgvector_sync.py backup          # after (re)indexing
  python pgvector_sync.py restore         # on another machine

Unlike the S3 sync, change detection needs no local manifest: each row stores
a hash of its chunk, and backup compares against the database itself.

The Kavi service (service.py) uses the library functions below directly:
push_ids() after indexing a document, delete_version() when one is removed,
and search() to answer a query restricted to one tenant's allowed versions.
"""

import argparse
import hashlib
import json
import os
import sys

import config

TABLE = "rag_chunks"
BATCH_SIZE = 200
DEFAULT_DIMENSIONS = 1536  # text-embedding-3-small

# Chroma metadata keys that get their own column (the rest stay in `metadata`).
COLUMNS = ("tenant", "version_id", "resource_id", "title", "version", "page", "chapter", "chunk_index", "source")


# --- Connection ---------------------------------------------------------------

def connect(database_url=None):
    """Open a connection with the pgvector type registered."""
    import psycopg
    from pgvector.psycopg import register_vector

    url = database_url or os.environ.get("DATABASE_URL", "")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    conn = psycopg.connect(url, autocommit=True)
    try:
        register_vector(conn)
    except psycopg.ProgrammingError:
        pass  # a fresh database: setup() creates the extension and registers it
    return conn


def setup(conn, dimensions=DEFAULT_DIMENSIONS):
    """Enable pgvector and create the table and indexes (safe to run again)."""
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # register_vector needs the type to exist; re-register after creating it.
    from pgvector.psycopg import register_vector
    register_vector(conn)
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS {TABLE} (
            id              TEXT PRIMARY KEY,
            collection      TEXT NOT NULL,
            tenant          TEXT,
            version_id      TEXT,
            resource_id     TEXT,
            title           TEXT,
            version         INTEGER,
            page            INTEGER,
            chapter         TEXT,
            chunk_index     INTEGER,
            source          TEXT,
            content         TEXT NOT NULL,
            metadata        JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            embedding       vector({int(dimensions)}) NOT NULL,
            content_hash    TEXT NOT NULL,
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
        )""")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_tenant_version ON {TABLE} (tenant, version_id)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_collection ON {TABLE} (collection)")
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS {TABLE}_embedding ON {TABLE} USING hnsw (embedding vector_cosine_ops)"
    )


# --- Chroma side ----------------------------------------------------------------

def content_hash(document, metadata):
    """Fingerprint a chunk's text + metadata to detect changes (same as the S3 sync)."""
    payload = json.dumps({"doc": document, "meta": metadata}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_chroma_collection(chroma_path, collection_name):
    import chromadb

    client = chromadb.PersistentClient(path=chroma_path)
    return client.get_or_create_collection(collection_name)


def fetch_chroma(coll, ids=None):
    """Read ids/documents/metadatas/embeddings from Chroma (all, or just ``ids``)."""
    out = {"ids": [], "documents": [], "metadatas": [], "embeddings": []}
    if ids is not None:
        if not ids:
            return out
        batches = [ids[i:i + BATCH_SIZE] for i in range(0, len(ids), BATCH_SIZE)]
        for batch in batches:
            got = coll.get(ids=batch, include=["documents", "metadatas", "embeddings"])
            _extend(out, got)
        return out
    total = coll.count()
    for offset in range(0, total, BATCH_SIZE):
        got = coll.get(limit=BATCH_SIZE, offset=offset, include=["documents", "metadatas", "embeddings"])
        _extend(out, got)
    return out


def _extend(out, got):
    out["ids"].extend(got["ids"])
    out["documents"].extend(got["documents"])
    out["metadatas"].extend(got["metadatas"])
    out["embeddings"].extend([list(map(float, e)) for e in got["embeddings"]])


# --- Postgres side ------------------------------------------------------------

def _row(collection, doc_id, document, metadata, embedding):
    meta = dict(metadata or {})
    values = {key: meta.get(key) for key in COLUMNS}
    for key in ("version_id", "resource_id"):
        if values[key] is not None:
            values[key] = str(values[key])
    return (
        doc_id, collection, values["tenant"], values["version_id"], values["resource_id"],
        values["title"], _int(values["version"]), _int(values["page"]), values["chapter"],
        _int(values["chunk_index"]), values["source"], document,
        json.dumps(meta, default=str), embedding, content_hash(document, meta),
    )


def as_floats(vector):
    """A pgvector value (Vector, numpy array or list) as a plain list of floats."""
    if hasattr(vector, "to_list"):
        return [float(x) for x in vector.to_list()]
    return [float(x) for x in vector]


def _int(value):
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def upsert(conn, collection, data):
    """Insert or update rows from a fetch_chroma() result. Returns the count written."""
    import numpy as np

    rows = [
        _row(collection, doc_id, doc, meta, np.array(emb, dtype=np.float32))
        for doc_id, doc, meta, emb in zip(data["ids"], data["documents"], data["metadatas"], data["embeddings"])
    ]
    with conn.cursor() as cur:
        for start in range(0, len(rows), BATCH_SIZE):
            cur.executemany(
                f"""INSERT INTO {TABLE} (id, collection, tenant, version_id, resource_id, title, version,
                        page, chapter, chunk_index, source, content, metadata, embedding, content_hash, updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s, now())
                    ON CONFLICT (id) DO UPDATE SET
                        collection = EXCLUDED.collection, tenant = EXCLUDED.tenant,
                        version_id = EXCLUDED.version_id, resource_id = EXCLUDED.resource_id,
                        title = EXCLUDED.title, version = EXCLUDED.version, page = EXCLUDED.page,
                        chapter = EXCLUDED.chapter, chunk_index = EXCLUDED.chunk_index,
                        source = EXCLUDED.source, content = EXCLUDED.content,
                        metadata = EXCLUDED.metadata, embedding = EXCLUDED.embedding,
                        content_hash = EXCLUDED.content_hash, updated_at = now()""",
                rows[start:start + BATCH_SIZE],
            )
    return len(rows)


def remote_hashes(conn, collection):
    rows = conn.execute(f"SELECT id, content_hash FROM {TABLE} WHERE collection = %s", (collection,)).fetchall()
    return dict(rows)


def push_ids(conn, coll, ids):
    """Copy specific Chroma chunks (e.g. one document just indexed) to Postgres."""
    return upsert(conn, coll.name, fetch_chroma(coll, ids=list(ids)))


def delete_version(conn, tenant, version_id):
    """Delete one tenant's document version. Returns the number of rows removed."""
    cur = conn.execute(
        f"DELETE FROM {TABLE} WHERE tenant = %s AND version_id = %s", (tenant, str(version_id))
    )
    return cur.rowcount


def search(conn, collection, tenant, version_ids, embedding, k):
    """Nearest chunks for one tenant, restricted to ``version_ids``.

    Both filters are mandatory: no tenant or no versions means no results,
    never "everything". Returns dicts with a cosine ``score`` (1 = identical).
    """
    import numpy as np

    version_ids = [str(v) for v in (version_ids or [])]
    if not tenant or not version_ids:
        return []
    query = np.array(embedding, dtype=np.float32)
    rows = conn.execute(
        f"""SELECT id, content, title, version, version_id, page, chapter, metadata,
                   1 - (embedding <=> %s) AS score
            FROM {TABLE}
            WHERE collection = %s AND tenant = %s AND version_id = ANY(%s)
            ORDER BY embedding <=> %s
            LIMIT %s""",
        (query, collection, tenant, version_ids, query, int(k)),
    ).fetchall()
    keys = ("id", "content", "title", "version", "version_id", "page", "chapter", "metadata", "score")
    return [dict(zip(keys, row)) for row in rows]


# --- Commands -------------------------------------------------------------------

def cmd_setup(args):
    with connect(args.database_url) as conn:
        setup(conn, args.dimensions)
    print(f"Ready: pgvector enabled, table {TABLE} created.")


def cmd_backup(args):
    coll = get_chroma_collection(args.chroma_path, args.collection)
    data = fetch_chroma(coll)
    with connect(args.database_url) as conn:
        existing = {} if args.full else remote_hashes(conn, args.collection)
        changed = {"ids": [], "documents": [], "metadatas": [], "embeddings": []}
        for i, doc_id in enumerate(data["ids"]):
            meta = data["metadatas"][i] or {}
            if args.full or existing.get(doc_id) != content_hash(data["documents"][i], meta):
                for key in changed:
                    changed[key].append(data[key][i])
        written = upsert(conn, args.collection, changed)
        local = set(data["ids"])
        stale = [doc_id for doc_id in remote_hashes(conn, args.collection) if doc_id not in local]
        if stale:
            conn.execute(f"DELETE FROM {TABLE} WHERE id = ANY(%s)", (stale,))
    print(f"Backup done: {written} chunk(s) written, {len(stale)} removed, {len(data['ids'])} local.")


def cmd_restore(args):
    coll = get_chroma_collection(args.chroma_path, args.collection)
    with connect(args.database_url) as conn:
        rows = conn.execute(
            f"SELECT id, content, metadata, embedding FROM {TABLE} WHERE collection = %s", (args.collection,)
        ).fetchall()
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start:start + BATCH_SIZE]
        coll.upsert(
            ids=[r[0] for r in batch],
            documents=[r[1] for r in batch],
            metadatas=[r[2] or {} for r in batch],
            embeddings=[as_floats(r[3]) for r in batch],
        )
    print(f"Restored {len(rows)} chunk(s) into {args.collection}.")


def cmd_status(args):
    coll = get_chroma_collection(args.chroma_path, args.collection)
    with connect(args.database_url) as conn:
        remote = conn.execute(f"SELECT count(*) FROM {TABLE} WHERE collection = %s", (args.collection,)).fetchone()[0]
    print(f"Local Chroma: {coll.count()} chunk(s) · Postgres: {remote} chunk(s) · collection {args.collection}")


def default_collection():
    import providers

    return providers.collection_name(providers.load_settings().embedding)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sync local Chroma <-> PostgreSQL + pgvector")
    parser.add_argument("--chroma-path", default=config.CHROMA_DIR)
    parser.add_argument("--collection", default=None, help="Defaults to the collection for the chosen embeddings")
    parser.add_argument("--database-url", default=None, help="Defaults to DATABASE_URL")
    sub = parser.add_subparsers(dest="command", required=True)
    p_setup = sub.add_parser("setup")
    p_setup.add_argument("--dimensions", type=int, default=DEFAULT_DIMENSIONS)
    p_backup = sub.add_parser("backup")
    p_backup.add_argument("--full", action="store_true", help="Re-upload every chunk")
    sub.add_parser("restore")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    args.collection = args.collection or default_collection()
    try:
        {"setup": cmd_setup, "backup": cmd_backup, "restore": cmd_restore, "status": cmd_status}[args.command](args)
    except RuntimeError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
