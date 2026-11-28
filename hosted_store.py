"""
The hosted copy of the Kavi index: where chunks live beyond the local Chroma
store, and where searches read from in a deployment.

Two backends, one interface (the service uses only this):

  PgStore     a Postgres + pgvector database the service can reach directly
              (DATABASE_URL) — pgvector_sync.py does the SQL.
  RumiStore   Rumi's own database, reached through Rumi's key-protected
              /api/kavi/store API (RUMI_STORE_URL). Used when the database
              belongs to the Rumi app and only Rumi has its credentials
              (a Roar AI app database is injected into its own app only).

Both store the same rows (the `rag_chunks` layout) and always restrict a
search to one tenant and a list of version ids.
"""

import httpx

import config
import pgvector_sync

BATCH = 50  # chunks per upsert request (each carries a 1536-number embedding)


class PgStore:
    name = "pgvector"

    def _conn(self):
        return pgvector_sync.connect(config.DATABASE_URL)

    def setup(self):
        with self._conn() as conn:
            pgvector_sync.setup(conn)

    def push(self, coll, ids):
        with self._conn() as conn:
            return pgvector_sync.push_ids(conn, coll, ids)

    def delete(self, tenant, version_id):
        with self._conn() as conn:
            return pgvector_sync.delete_version(conn, tenant, version_id)

    def search(self, collection, tenant, version_ids, embedding, k):
        with self._conn() as conn:
            return pgvector_sync.search(conn, collection, tenant, version_ids, embedding, k)

    def count(self):
        with self._conn() as conn:
            return conn.execute(f"SELECT count(*) FROM {pgvector_sync.TABLE}").fetchone()[0]

    def rows(self, collection):
        with self._conn() as conn:
            for doc_id, content, metadata, embedding in conn.execute(
                f"SELECT id, content, metadata, embedding FROM {pgvector_sync.TABLE} WHERE collection = %s",
                (collection,),
            ):
                yield doc_id, content, metadata or {}, pgvector_sync.as_floats(embedding)


class RumiStore:
    name = "rumi"
    transport = None  # tests inject an httpx.MockTransport

    def __init__(self, base_url=None, key=None):
        self.base = (base_url or config.RUMI_STORE_URL).rstrip("/")
        self.key = key if key is not None else config.KAVI_SERVICE_KEY

    def _client(self):
        return httpx.Client(base_url=self.base, headers={"x-api-key": self.key}, timeout=60,
                            transport=self.transport)

    def _post(self, path, body):
        with self._client() as client:
            response = client.post(path, json=body)
            response.raise_for_status()
            return response.json()

    def setup(self):
        pass  # Rumi creates the table on first use

    def push(self, coll, ids):
        data = pgvector_sync.fetch_chroma(coll, ids=list(ids))
        rows = [
            {"id": doc_id, "collection": coll.name, "content": doc, "metadata": meta or {},
             "embedding": [float(x) for x in emb],
             "contentHash": pgvector_sync.content_hash(doc, meta or {})}
            for doc_id, doc, meta, emb in zip(data["ids"], data["documents"], data["metadatas"], data["embeddings"])
        ]
        written = 0
        for start in range(0, len(rows), BATCH):
            written += self._post("/upsert", {"rows": rows[start:start + BATCH]})["written"]
        return written

    def delete(self, tenant, version_id):
        return self._post("/delete", {"tenant": tenant, "versionId": str(version_id)})["removed"]

    def search(self, collection, tenant, version_ids, embedding, k):
        if not tenant or not version_ids:
            return []
        return self._post("/search", {"collection": collection, "tenant": tenant,
                                      "versionIds": [str(v) for v in version_ids],
                                      "embedding": [float(x) for x in embedding], "k": int(k)})["rows"]

    def count(self):
        with self._client() as client:
            response = client.get("/stats")
            response.raise_for_status()
            return response.json()["chunks"]

    def rows(self, collection, page_size=200):
        offset = 0
        with self._client() as client:
            while True:
                response = client.get("/page", params={"collection": collection, "offset": offset, "limit": page_size})
                response.raise_for_status()
                batch = response.json()["rows"]
                for row in batch:
                    yield row["id"], row["content"], row.get("metadata") or {}, [float(x) for x in row["embedding"]]
                if len(batch) < page_size:
                    return
                offset += page_size


def get():
    """The configured hosted store, or None to use the local Chroma store only."""
    if config.DATABASE_URL:
        return PgStore()
    if config.RUMI_STORE_URL:
        return RumiStore()
    return None
