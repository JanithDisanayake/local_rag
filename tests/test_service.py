"""Kavi service mode: auth, ingest, tenant isolation, thresholds, removal.

Embeddings are faked (a bag-of-words hash, unit length) so the tests make no
network calls. The pgvector tests run when TEST_DATABASE_URL points at a
disposable database with the pgvector extension available.
"""

import hashlib
import math
import os
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings

import config
import indexer
import service

KEY = "test-key"
ADMIN = "http://portal.test"
DIMS = 64


class FakeEmbeddings(Embeddings):
    def _vector(self, text):
        vector = [0.0] * DIMS
        for word in text.lower().split():
            word = "".join(ch for ch in word if ch.isalnum())
            if word:
                vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % DIMS] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def embed_documents(self, texts):
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        return self._vector(text)


class ServiceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeEmbeddings()
        self.store = Chroma(collection_name="kavi_test", embedding_function=self.fake,
                            persist_directory=self.tmp.name)
        self.callbacks = []
        self.documents = {}
        patches = [
            patch.object(config, "KAVI_SERVICE_KEY", KEY),
            patch.object(config, "KAVI_ADMIN_URL", ADMIN),
            patch.object(config, "DATABASE_URL", ""),
            patch.object(service, "chroma", lambda: self.store),
            patch.object(service, "embeddings", lambda: self.fake),
            patch.object(service, "_download", self._download),
            patch.object(service, "_callback", lambda req, payload: self.callbacks.append(
                {"tenant": req.tenant, "versionId": str(req.versionId), **payload})),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.client = TestClient(service.app)

    def _download(self, req):
        return self.documents[str(req.versionId)], ".txt"

    def ingest(self, tenant, version_id, text, **extra):
        self.documents[str(version_id)] = text.encode()
        body = {"tenant": tenant, "versionId": version_id, "version": extra.pop("version", 1),
                "title": extra.pop("title", f"Doc {version_id}"), "type": extra.pop("type", "txt"),
                "contentUrl": f"{ADMIN}/api/rumi/versions/{version_id}/content",
                "callback": f"{ADMIN}/api/rumi/versions/status", **extra}
        return self.client.post("/ingest", json=body, headers={"x-api-key": KEY})

    def search(self, tenant, version_ids, query, threshold=0.0):
        return self.client.post("/search", headers={"x-api-key": KEY}, json={
            "tenant": tenant, "versionIds": version_ids, "query": query, "threshold": threshold})


LONG = " ".join(["Photosynthesis turns sunlight water and carbon dioxide into glucose and oxygen."] * 3)


class AuthTests(ServiceTestCase):
    def test_missing_or_wrong_key_is_refused(self):
        for headers in ({}, {"x-api-key": "nope"}):
            for path in ("/ingest", "/remove", "/search"):
                self.assertEqual(self.client.post(path, json={}, headers=headers).status_code, 401, path)

    def test_unset_service_key_refuses_everything(self):
        with patch.object(config, "KAVI_SERVICE_KEY", ""):
            response = self.client.post("/search", headers={"x-api-key": ""}, json={})
        self.assertEqual(response.status_code, 503)

    def test_content_and_callback_must_be_on_the_portal(self):
        response = self.client.post("/ingest", headers={"x-api-key": KEY}, json={
            "tenant": "esoft", "versionId": 1, "contentUrl": "http://169.254.169.254/latest", "type": "pdf"})
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/ingest", headers={"x-api-key": KEY}, json={
            "tenant": "esoft", "versionId": 1, "contentUrl": f"{ADMIN}/x", "callback": "http://evil.test/cb"})
        self.assertEqual(response.status_code, 400)

    def test_web_pages_on_private_addresses_are_refused(self):
        self.assertFalse(service._public_http_url("http://127.0.0.1:3000/"))
        self.assertFalse(service._public_http_url("http://10.0.0.5/"))
        self.assertFalse(service._public_http_url("file:///etc/passwd"))

    def test_bad_tenant_slug_is_rejected(self):
        response = self.search("../etc", ["1"], "x")
        self.assertEqual(response.status_code, 400)


class IngestAndSearchTests(ServiceTestCase):
    def test_ingest_indexes_and_reports_processed(self):
        response = self.ingest("esoft", 11, "Chapter 1 Plants\n" + LONG, title="Biology")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.callbacks[-1]["status"], "Processed")
        self.assertGreater(self.callbacks[-1]["chunks"], 0)
        self.assertEqual(self.callbacks[-1]["chapters"], ["Chapter 1 Plants"])
        chunks = self.search("esoft", [11], "photosynthesis glucose").json()["chunks"]
        self.assertTrue(chunks)
        self.assertEqual(chunks[0]["title"], "Biology")
        self.assertIsNone(chunks[0]["page"])  # only PDFs have real page numbers
        self.assertEqual(chunks[0]["chapter"], "Chapter 1 Plants")
        self.assertTrue(chunks[0]["content"].startswith("[Biology › Chapter 1 Plants]\n"))

    def test_ingest_reports_each_stage_before_the_result(self):
        self.ingest("esoft", 12, "Chapter 1 Plants\n" + LONG, title="Biology")
        steps = [c.get("stage") for c in self.callbacks if c["status"] == "Processing"]
        self.assertEqual(steps, ["downloading", "reading", "chunking", "embedding"])
        embedding = [c for c in self.callbacks if c.get("stage") == "embedding"][0]
        self.assertEqual(embedding["chunks"], self.callbacks[-1]["chunks"])
        self.assertEqual(self.callbacks[-1]["status"], "Processed")

    def test_powerpoint_is_indexed_slide_by_slide(self):
        import pptx
        deck = pptx.Presentation()
        for title, body in (("Photosynthesis", LONG), ("Respiration", "Cells release energy from glucose " * 40)):
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = title
            slide.placeholders[1].text = body
        deck.slides[1].notes_slide.notes_text_frame.text = "Ask about mitochondria"
        folder = tempfile.mkdtemp(dir=self.tmp.name)
        path = os.path.join(folder, "deck.pptx")
        deck.save(path)
        with open(path, "rb") as file:
            data = file.read()
        with patch.object(service, "_download", lambda req: (data, ".pptx")):
            response = self.ingest("esoft", 21, "", title="Biology slides", type="pptx")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.callbacks[-1]["status"], "Processed")
        self.assertEqual(self.callbacks[-1]["pages"], 2)
        found = self.search("esoft", [21], "mitochondria release energy").json()["chunks"]
        self.assertTrue(found)
        self.assertIn(2, [c["page"] for c in found])  # slide numbers stand in for pages

    def test_powerpoint_type_is_known(self):
        self.assertEqual(service.EXTENSIONS["pptx"], ".pptx")
        self.assertEqual(service._extension_from(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation", b"PK\x03\x04"), ".pptx")

    def test_search_never_crosses_tenants_or_unlisted_versions(self):
        self.ingest("esoft", 1, LONG)
        self.ingest("other-org", 2, LONG)
        self.ingest("esoft", 3, LONG)

        def version_ids(tenant, allowed):
            return {c["versionId"] for c in self.search(tenant, allowed, "photosynthesis").json()["chunks"]}

        self.assertEqual(version_ids("esoft", [1]), {"1"})
        self.assertEqual(version_ids("esoft", [1, 2]), {"1"})        # 2 belongs to other-org
        self.assertEqual(version_ids("other-org", [1, 3]), set())    # esoft's versions
        self.assertEqual(version_ids("esoft", []), set())            # nothing allowed = nothing
        self.assertEqual(version_ids("esoft", [1, 3]), {"1", "3"})

    def test_threshold_drops_weak_matches(self):
        self.ingest("esoft", 1, LONG)
        self.assertTrue(self.search("esoft", [1], "photosynthesis glucose oxygen", 0.3).json()["chunks"])
        self.assertEqual(self.search("esoft", [1], "football tournament results", 0.3).json()["chunks"], [])

    def test_reingest_replaces_and_remove_deletes(self):
        self.ingest("esoft", 1, LONG)
        first = self.store.get(where={"version_id": "1"})["ids"]
        self.ingest("esoft", 1, "Short replacement text about volcanoes and lava flows here.")
        self.assertLessEqual(len(self.store.get(where={"version_id": "1"})["ids"]), len(first))
        self.assertTrue(self.search("esoft", [1], "volcanoes lava").json()["chunks"])
        removed = self.client.post("/remove", headers={"x-api-key": KEY},
                                   json={"tenant": "esoft", "versionId": 1}).json()["removed"]
        self.assertGreater(removed, 0)
        self.assertEqual(self.search("esoft", [1], "volcanoes").json()["chunks"], [])

    def test_remove_cannot_touch_another_tenant(self):
        self.ingest("esoft", 1, LONG)
        self.client.post("/remove", headers={"x-api-key": KEY}, json={"tenant": "other-org", "versionId": 1})
        self.assertTrue(self.search("esoft", [1], "photosynthesis").json()["chunks"])

    def test_scanned_document_reports_needs_ocr(self):
        self.ingest("esoft", 5, "  ")
        self.assertEqual(self.callbacks[-1]["status"], "NeedsOCR")
        self.assertEqual(self.search("esoft", [5], "anything").json()["chunks"], [])

    def test_failures_are_reported(self):
        with patch.object(service, "_download", side_effect=ValueError("boom")):
            self.ingest("esoft", 6, LONG)
        self.assertEqual(self.callbacks[-1]["status"], "Failed")
        self.assertIn("boom", self.callbacks[-1]["error"])


class ChunkPagesTests(unittest.TestCase):
    def test_pages_and_chapters_are_kept_and_chapters_never_merge(self):
        pages = [(1, "Intro.\nChapter 1 Fractions\n" + "a " * 400), (2, "more\nUnit 2 Decimals\n" + "b " * 50)]
        chunks = indexer.chunk_pages(pages, size=300, overlap=50)
        self.assertEqual(chunks[0], {"text": "Intro.", "page": 1, "chapter": None})
        self.assertTrue(all(("b b" in c["text"]) == (c["chapter"] == "Unit 2 Decimals") for c in chunks))
        self.assertEqual(chunks[-1]["page"], 2)
        self.assertTrue(all(len(c["text"]) <= 300 for c in chunks))

    def test_markdown_headings_open_sections(self):
        text = "---\ntitle: Session 5\n---\n# Session 5\nIntro.\n## Step 3: Do\nBuild it.\n#hashtag stays text"
        plain = indexer.chunk_pages([(1, text)])
        self.assertEqual({c["chapter"] for c in plain}, {None})
        chunks = indexer.chunk_pages([(1, text)], markdown=True)
        self.assertEqual([c["chapter"] for c in chunks], [None, "Session 5", "Step 3: Do"])
        self.assertIn("#hashtag stays text", chunks[-1]["text"])

    def test_chunks_are_labelled_with_title_and_section(self):
        chunks = [{"text": "Build it.", "page": 1, "chapter": "Step 3: Do"}, {"text": "Intro.", "page": 1, "chapter": None}]
        service.label_chunks(chunks, "Session 5", paged=False)
        self.assertEqual(chunks[0], {"text": "[Session 5 › Step 3: Do]\nBuild it.", "page": None, "chapter": "Step 3: Do"})
        self.assertEqual(chunks[1]["text"], "[Session 5]\nIntro.")
        pdf = [{"text": "x", "page": 4, "chapter": None}]
        self.assertEqual(service.label_chunks(pdf, "", paged=True), [{"text": "x", "page": 4, "chapter": None}])

    def test_detect_heading_and_scanned(self):
        self.assertEqual(indexer.detect_heading("x\nUNIT 3: Forces\ny"), "UNIT 3: Forces")
        self.assertIsNone(indexer.detect_heading("Chapters are fun"))
        self.assertTrue(indexer.looks_scanned([(1, " "), (2, "ab")], 50))
        self.assertFalse(indexer.looks_scanned([(1, "x" * 80)], 50))


class FakeRumiStore:
    """In-memory stand-in for Rumi's /api/kavi/store API (same contract)."""

    def __init__(self):
        self.rows = {}
        self.requests = []

    def handler(self, request):
        import json

        import httpx

        self.requests.append(request)
        if request.headers.get("x-api-key") != KEY:
            return httpx.Response(401, json={"error": "unauthorised"})
        path = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        if path == "upsert":
            for row in body["rows"]:
                self.rows[row["id"]] = row
            return httpx.Response(200, json={"written": len(body["rows"])})
        if path == "delete":
            gone = [i for i, r in self.rows.items()
                    if r["metadata"].get("tenant") == body["tenant"] and str(r["metadata"].get("version_id")) == body["versionId"]]
            for i in gone:
                del self.rows[i]
            return httpx.Response(200, json={"removed": len(gone)})
        if path == "search":
            q = body["embedding"]
            hits = []
            for r in self.rows.values():
                m = r["metadata"]
                if (r["collection"] == body["collection"] and m.get("tenant") == body["tenant"]
                        and str(m.get("version_id")) in body["versionIds"]):
                    score = sum(a * b for a, b in zip(q, r["embedding"]))
                    hits.append({"id": r["id"], "content": r["content"], "title": m.get("title"),
                                 "version": m.get("version"), "version_id": str(m.get("version_id")),
                                 "page": m.get("page"), "chapter": m.get("chapter"), "score": score})
            hits.sort(key=lambda h: -h["score"])
            return httpx.Response(200, json={"rows": hits[:body["k"]]})
        if path == "stats":
            return httpx.Response(200, json={"chunks": len(self.rows)})
        if path == "page":
            off, lim = int(request.url.params["offset"]), int(request.url.params["limit"])
            rows = [r for r in self.rows.values() if r["collection"] == request.url.params["collection"]]
            return httpx.Response(200, json={"rows": [{"id": r["id"], "content": r["content"], "metadata": r["metadata"],
                                                       "embedding": r["embedding"]} for r in rows[off:off + lim]]})
        return httpx.Response(404)


class RumiStoreTests(ServiceTestCase):
    """The index kept in Rumi's database, through Rumi's store API."""

    def setUp(self):
        super().setUp()
        import httpx

        import hosted_store

        self.rumi = FakeRumiStore()
        for p in (patch.object(config, "RUMI_STORE_URL", "https://rumi.test/api/kavi/store"),
                  patch.object(hosted_store.RumiStore, "transport", httpx.MockTransport(self.rumi.handler)),
                  patch.object(service, "collection_name", lambda: "kavi_test")):
            p.start()
            self.addCleanup(p.stop)

    def test_ingest_writes_to_rumi_and_search_reads_from_it(self):
        self.ingest("esoft", 1, LONG, title="Biology")
        self.assertTrue(self.rumi.rows)
        self.assertTrue(all(r["metadata"]["tenant"] == "esoft" and len(r["embedding"]) == DIMS
                            for r in self.rumi.rows.values()))
        self.assertTrue(all(req.headers["x-api-key"] == KEY for req in self.rumi.requests))
        self.store.delete(ids=self.store.get()["ids"])  # prove search no longer reads Chroma
        chunks = self.search("esoft", [1], "photosynthesis glucose").json()["chunks"]
        self.assertTrue(chunks)
        self.assertEqual(chunks[0]["title"], "Biology")

    def test_rumi_search_never_crosses_tenants_or_versions(self):
        self.ingest("esoft", 1, LONG)
        self.ingest("other-org", 2, LONG)
        got = {c["versionId"] for c in self.search("esoft", [1, 2], "photosynthesis").json()["chunks"]}
        self.assertEqual(got, {"1"})
        self.assertEqual(self.search("other-org", [1], "photosynthesis").json()["chunks"], [])

    def test_remove_deletes_in_rumi_and_health_counts(self):
        self.ingest("esoft", 1, LONG)
        health = self.client.get("/health").json()
        self.assertEqual((health["search"], health["database"]), ("rumi", "reachable"))
        self.client.post("/remove", headers={"x-api-key": KEY}, json={"tenant": "esoft", "versionId": 1})
        self.assertEqual(self.rumi.rows, {})

    def test_startup_refills_chroma_from_rumi(self):
        self.ingest("esoft", 1, LONG)
        ids = sorted(self.store.get()["ids"])
        self.store.delete(ids=ids)
        service.prepare_database()
        self.assertEqual(sorted(self.store.get()["ids"]), ids)

    def test_rumi_unreachable_is_reported(self):
        import httpx

        import hosted_store

        def down(request):
            raise httpx.ConnectError("refused")

        with patch.object(hosted_store.RumiStore, "transport", httpx.MockTransport(down)):
            body = self.client.get("/health").json()
            self.ingest("esoft", 7, LONG)
        self.assertEqual((body["ok"], body["database"]), (False, "unreachable"))
        self.assertEqual(self.callbacks[-1]["status"], "Failed")


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "set TEST_DATABASE_URL to run pgvector tests")
class PgvectorTests(ServiceTestCase):
    def setUp(self):
        super().setUp()
        import pgvector_sync

        self.sync = pgvector_sync
        url = os.environ["TEST_DATABASE_URL"]
        with pgvector_sync.connect(url) as conn:
            conn.execute(f"DROP TABLE IF EXISTS {pgvector_sync.TABLE}")
            pgvector_sync.setup(conn, dimensions=DIMS)
        for p in (patch.object(config, "DATABASE_URL", url),
                  patch.object(service, "collection_name", lambda: "kavi_test")):
            p.start()
            self.addCleanup(p.stop)

    def rows(self, where="true"):
        with self.sync.connect(os.environ["TEST_DATABASE_URL"]) as conn:
            return conn.execute(f"SELECT tenant, version_id FROM {self.sync.TABLE} WHERE {where}").fetchall()

    def test_ingest_mirrors_to_pgvector_and_search_reads_it(self):
        self.ingest("esoft", 1, LONG, title="Biology")
        self.assertTrue(self.rows())
        self.assertEqual({r[0] for r in self.rows()}, {"esoft"})
        chunks = self.search("esoft", [1], "photosynthesis glucose").json()["chunks"]
        self.assertTrue(chunks)
        self.assertEqual(chunks[0]["title"], "Biology")

    def test_pgvector_search_never_crosses_tenants_or_unlisted_versions(self):
        self.ingest("esoft", 1, LONG)
        self.ingest("other-org", 2, LONG)
        self.ingest("esoft", 3, LONG)
        got = {c["versionId"] for c in self.search("esoft", [1, 2], "photosynthesis").json()["chunks"]}
        self.assertEqual(got, {"1"})
        self.assertEqual(self.search("other-org", [1, 3], "photosynthesis").json()["chunks"], [])
        self.assertEqual(self.search("esoft", [], "photosynthesis").json()["chunks"], [])

    def test_remove_deletes_from_both_stores(self):
        self.ingest("esoft", 1, LONG)
        self.client.post("/remove", headers={"x-api-key": KEY}, json={"tenant": "esoft", "versionId": 1})
        self.assertEqual(self.rows("version_id = '1'"), [])
        self.assertEqual(self.store.get(where={"version_id": "1"})["ids"], [])

    def test_health_reports_the_database(self):
        self.ingest("esoft", 1, LONG)
        body = self.client.get("/health").json()
        self.assertEqual(body["database"], "reachable")
        self.assertGreater(body["chunks"], 0)
        with patch.object(config, "DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none"):
            body = self.client.get("/health").json()
        self.assertEqual((body["ok"], body["database"]), (False, "unreachable"))
        self.assertNotIn("nobody", str(body))

    def test_startup_restores_an_empty_chroma_from_the_database(self):
        self.ingest("esoft", 1, LONG)
        ids = self.store.get()["ids"]
        self.store.delete(ids=ids)
        self.assertEqual(self.store._collection.count(), 0)
        service.prepare_database()
        self.assertEqual(sorted(self.store.get()["ids"]), sorted(ids))
        self.assertTrue(self.search("esoft", [1], "photosynthesis").json()["chunks"])

    def test_backup_is_incremental_and_removes_stale_rows(self):
        self.ingest("esoft", 1, LONG)
        with self.sync.connect(os.environ["TEST_DATABASE_URL"]) as conn:
            conn.execute(f"DELETE FROM {self.sync.TABLE}")
        args = type("Args", (), {"chroma_path": self.tmp.name, "collection": "kavi_test",
                                 "database_url": os.environ["TEST_DATABASE_URL"], "full": False})
        with patch("builtins.print"):
            self.sync.cmd_backup(args)
        count = len(self.rows())
        self.assertGreater(count, 0)
        with patch("builtins.print") as printed:
            self.sync.cmd_backup(args)
        self.assertIn("0 chunk(s) written", printed.call_args[0][0])
        indexer.delete_document(self.store, "esoft", "1")
        with patch("builtins.print"):
            self.sync.cmd_backup(args)
        self.assertEqual(self.rows(), [])


if __name__ == "__main__":
    unittest.main()
