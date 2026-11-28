"""
Kavi service mode: Local RAG as a multi-tenant HTTP service.

The desktop app indexes one folder for one person. This service indexes
documents for many organizations ("tenants") and only ever searches the
document versions a caller names, so one organization's content never
answers another's teachers.

  POST /ingest   index one document version (runs in the background; the
                 result is POSTed to the caller's callback URL)
  POST /remove   delete one document version's chunks
  POST /search   nearest chunks for a query, restricted to a tenant and a
                 list of version ids, above a similarity threshold
  GET  /health   liveness and which store searches read from

Every request must carry `x-api-key: KAVI_SERVICE_KEY`. Chunks are written to
the local Chroma store (as the desktop app does) and mirrored to a hosted
Postgres + pgvector database when DATABASE_URL is set; searches then read the
hosted copy. Run with:  uvicorn service:app --port 8600
"""

import hmac
import ipaddress
import logging
import os
import re
import socket
import tempfile
from typing import Optional
from urllib.parse import urlparse

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

import config
import indexer
import providers
import vectorstore

log = logging.getLogger("kavi.service")

TENANT = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
EXTENSIONS = {"pdf": ".pdf", "docx": ".docx", "txt": ".txt", "text": ".txt", "web page": ".html", "html": ".html"}

app = FastAPI(title="Local RAG · Kavi service", version="1.0")


# --- Auth -------------------------------------------------------------------------

def require_key(x_api_key: Optional[str] = Header(default=None)):
    expected = config.KAVI_SERVICE_KEY
    if not expected:
        raise HTTPException(503, "KAVI_SERVICE_KEY is not configured")
    if not x_api_key or not hmac.compare_digest(x_api_key.encode(), expected.encode()):
        raise HTTPException(401, "unauthorised")


# --- Stores -----------------------------------------------------------------------

def chroma():
    return vectorstore._store(config.KAVI_EMBEDDING)


def embeddings():
    return providers.make_embeddings(config.KAVI_EMBEDDING)


def collection_name():
    return providers.collection_name(config.KAVI_EMBEDDING)


def pg():
    """A pgvector connection, or None when no hosted database is configured."""
    if not config.DATABASE_URL:
        return None
    import pgvector_sync

    return pgvector_sync.connect(config.DATABASE_URL)


@app.on_event("startup")
def prepare_database():
    """Create the table if needed, and refill an empty Chroma from the hosted copy.

    Hosts like Roar wipe the app's disk on every redeploy; the database is the
    lasting copy, so a fresh Chroma is restored from it.
    """
    if not config.DATABASE_URL:
        return
    import pgvector_sync

    try:
        with pg() as conn:
            pgvector_sync.setup(conn)
            store = chroma()
            if store._collection.count() == 0:
                rows = conn.execute(
                    f"SELECT id, content, metadata, embedding FROM {pgvector_sync.TABLE} WHERE collection = %s",
                    (collection_name(),),
                ).fetchall()
                for start in range(0, len(rows), pgvector_sync.BATCH_SIZE):
                    batch = rows[start:start + pgvector_sync.BATCH_SIZE]
                    store._collection.upsert(
                        ids=[r[0] for r in batch], documents=[r[1] for r in batch],
                        metadatas=[r[2] or {} for r in batch],
                        embeddings=[pgvector_sync.as_floats(r[3]) for r in batch],
                    )
                if rows:
                    log.info("restored %d chunk(s) into Chroma from the database", len(rows))
    except Exception as error:  # the service still runs; /health and ingest report the error
        log.error("pgvector setup failed: %s", error)


# --- Requests -----------------------------------------------------------------------

class Metadata(BaseModel):
    programme: Optional[str] = None
    subject: Optional[str] = None
    level: Optional[str] = None
    language: Optional[str] = None


class IngestRequest(BaseModel):
    tenant: str
    resourceId: Optional[int | str] = None
    versionId: int | str
    version: Optional[int] = None
    title: str = ""
    type: str = "pdf"
    contentUrl: Optional[str] = None
    url: Optional[str] = None
    metadata: Metadata = Field(default_factory=Metadata)
    callback: Optional[str] = None


class RemoveRequest(BaseModel):
    tenant: str
    versionId: int | str


class SearchRequest(BaseModel):
    tenant: str
    versionIds: list[int | str]
    query: str
    topK: int = Field(default=config.TOP_K, ge=1, le=20)
    threshold: float = Field(default=0.0, ge=0.0, le=1.0)


def _check_tenant(tenant):
    if not TENANT.match(tenant or ""):
        raise HTTPException(400, "invalid tenant")


def _same_origin(url, base):
    a, b = urlparse(url), urlparse(base)
    return bool(base) and (a.scheme, a.netloc) == (b.scheme, b.netloc)


def _public_http_url(url):
    """True for an http(s) URL whose host resolves only to public addresses."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
            return False
    return True


# --- Ingest ---------------------------------------------------------------------------

def _download(req: IngestRequest):
    """Return (bytes, extension) for the document to index."""
    if req.contentUrl:
        if not _same_origin(req.contentUrl, config.KAVI_ADMIN_URL):
            raise ValueError("contentUrl must be on KAVI_ADMIN_URL")
        headers = {"x-api-key": config.KAVI_SERVICE_KEY}
        extension = EXTENSIONS.get(req.type.lower(), "")
    else:
        if not _public_http_url(req.url):
            raise ValueError("web page URL must be a public http(s) address")
        headers = {"user-agent": "LocalRAG-Kavi/1.0"}
        extension = ".html"
    with httpx.Client(timeout=60, follow_redirects=bool(req.url)) as client:
        with client.stream("GET", req.contentUrl or req.url, headers=headers) as response:
            response.raise_for_status()
            data = bytearray()
            for block in response.iter_bytes():
                data.extend(block)
                if len(data) > config.MAX_DOWNLOAD_BYTES:
                    raise ValueError("document is larger than MAX_DOWNLOAD_BYTES")
            if not extension:
                extension = _extension_from(response.headers.get("content-type", ""), bytes(data))
    if not extension:
        raise ValueError(f"unsupported document type: {req.type}")
    return bytes(data), extension


def _extension_from(content_type, data):
    if data.startswith(b"%PDF"):
        return ".pdf"
    if data.startswith(b"PK") and "word" in content_type:
        return ".docx"
    if content_type.startswith("text/"):
        return ".html" if "html" in content_type else ".txt"
    return ""


def _callback(req: IngestRequest, payload):
    if not req.callback:
        return
    if not _same_origin(req.callback, config.KAVI_ADMIN_URL):
        log.error("callback %s is not on KAVI_ADMIN_URL; not sent", req.callback)
        return
    body = {"tenant": req.tenant, "versionId": req.versionId, **payload}
    try:
        httpx.post(req.callback, json=body, headers={"x-api-key": config.KAVI_SERVICE_KEY}, timeout=30)
    except httpx.HTTPError as error:
        log.error("callback failed for %s/%s: %s", req.tenant, req.versionId, error)


def process(req: IngestRequest):
    """Download, read, chunk, embed and store one document version, then report back."""
    tenant, version_id = req.tenant, str(req.versionId)
    try:
        data, extension = _download(req)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "document" + extension)
            with open(path, "wb") as file:
                file.write(data)
            pages = indexer.read_pages(path)
        if pages is None:
            raise ValueError(f"unsupported document type: {extension}")

        store = chroma()
        if indexer.looks_scanned(pages, config.MIN_CHARS_PER_PAGE):
            _remove_everywhere(store, tenant, version_id)
            _callback(req, {"status": "NeedsOCR", "chunks": 0, "pages": len(pages), "chapters": [],
                            "preview": "", "error": "Very little text found: this looks like a scanned document."})
            return

        chunks = indexer.chunk_pages(pages)
        metadata = {
            "tenant": tenant, "version_id": version_id,
            "resource_id": None if req.resourceId is None else str(req.resourceId),
            "title": req.title or None, "version": req.version, "source": req.title or None,
            **req.metadata.model_dump(),
        }
        ids = indexer.index_document(store, chunks, metadata)
        conn = pg()
        if conn is not None:
            import pgvector_sync

            with conn:
                pgvector_sync.delete_version(conn, tenant, version_id)
                pgvector_sync.push_ids(conn, store._collection, ids)

        chapters = list(dict.fromkeys(c["chapter"] for c in chunks if c.get("chapter")))
        preview = "\n\n".join(text for _, text in pages if text.strip())[:2000]
        _callback(req, {"status": "Processed", "chunks": len(ids), "pages": len(pages),
                        "chapters": chapters, "preview": preview, "error": None})
    except Exception as error:
        log.exception("ingest failed for %s/%s", tenant, version_id)
        _callback(req, {"status": "Failed", "chunks": 0, "pages": 0, "chapters": [],
                        "preview": "", "error": str(error)[:500]})


def _remove_everywhere(store, tenant, version_id):
    removed = len(indexer.delete_document(store, tenant, str(version_id)))
    conn = pg()
    if conn is not None:
        import pgvector_sync

        with conn:
            removed = max(removed, pgvector_sync.delete_version(conn, tenant, version_id))
    return removed


# --- Routes ------------------------------------------------------------------------------

@app.get("/health")
def health():
    """Liveness, where searches read from, and whether the hosted database answers."""
    body = {"ok": True, "search": "pgvector" if config.DATABASE_URL else "chroma",
            "embedding": config.KAVI_EMBEDDING, "database": "not configured"}
    if config.DATABASE_URL:
        import pgvector_sync

        try:
            with pg() as conn:
                count = conn.execute(f"SELECT count(*) FROM {pgvector_sync.TABLE}").fetchone()[0]
            body.update(database="reachable", chunks=count)
        except Exception as error:  # report, don't leak the URL
            body.update(ok=False, database="unreachable", error=type(error).__name__)
    return body


@app.post("/ingest", status_code=202, dependencies=[Depends(require_key)])
def ingest(req: IngestRequest, background: BackgroundTasks):
    _check_tenant(req.tenant)
    if not req.contentUrl and not req.url:
        raise HTTPException(400, "contentUrl or url is required")
    if req.contentUrl and not _same_origin(req.contentUrl, config.KAVI_ADMIN_URL):
        raise HTTPException(400, "contentUrl must be on KAVI_ADMIN_URL")
    if req.callback and not _same_origin(req.callback, config.KAVI_ADMIN_URL):
        raise HTTPException(400, "callback must be on KAVI_ADMIN_URL")
    background.add_task(process, req)
    return {"accepted": True, "tenant": req.tenant, "versionId": req.versionId}


@app.post("/remove", dependencies=[Depends(require_key)])
def remove(req: RemoveRequest):
    _check_tenant(req.tenant)
    return {"removed": _remove_everywhere(chroma(), req.tenant, req.versionId)}


@app.post("/search", dependencies=[Depends(require_key)])
def search(req: SearchRequest):
    _check_tenant(req.tenant)
    version_ids = [str(v) for v in req.versionIds]
    if not version_ids or not req.query.strip():
        return {"chunks": []}
    query = embeddings().embed_query(req.query)

    conn = pg()
    if conn is not None:
        import pgvector_sync

        with conn:
            rows = pgvector_sync.search(conn, collection_name(), req.tenant, version_ids, query, req.topK)
        hits = [{"content": r["content"], "title": r["title"], "version": r["version"],
                 "versionId": r["version_id"], "page": r["page"], "chapter": r["chapter"],
                 "score": float(r["score"])} for r in rows]
    else:
        hits = _chroma_search(req.tenant, version_ids, query, req.topK)

    hits = [h for h in hits if h["score"] >= req.threshold]
    return {"chunks": hits}


def _chroma_search(tenant, version_ids, query, k):
    """Search the local Chroma store with the same mandatory tenant/version filter."""
    collection = chroma()._collection
    result = collection.query(
        query_embeddings=[query], n_results=k,
        where={"$and": [{"tenant": tenant}, {"version_id": {"$in": version_ids}}]},
        include=["documents", "metadatas", "distances"],
    )
    space = (collection.metadata or {}).get("hnsw:space", "l2")
    hits = []
    for doc, meta, distance in zip(result["documents"][0], result["metadatas"][0], result["distances"][0]):
        # Chroma's l2 is the squared distance; for unit-length embeddings
        # (OpenAI / Roar) that is 2 - 2·cos, so cos = 1 - d/2.
        score = 1 - distance if space == "cosine" else 1 - distance / 2
        hits.append({"content": doc, "title": meta.get("title"), "version": meta.get("version"),
                     "versionId": meta.get("version_id"), "page": meta.get("page"),
                     "chapter": meta.get("chapter"), "score": float(score)})
    return hits


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=config.SERVICE_PORT)
