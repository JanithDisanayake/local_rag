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
                "title": extra.pop("title", f"Doc {version_id}"), "type": "txt",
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
        self.assertEqual(chunks[0]["page"], 1)
        self.assertEqual(chunks[0]["chapter"], "Chapter 1 Plants")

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

    def test_detect_heading_and_scanned(self):
        self.assertEqual(indexer.detect_heading("x\nUNIT 3: Forces\ny"), "UNIT 3: Forces")
        self.assertIsNone(indexer.detect_heading("Chapters are fun"))
        self.assertTrue(indexer.looks_scanned([(1, " "), (2, "ab")], 50))
        self.assertFalse(indexer.looks_scanned([(1, "x" * 80)], 50))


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
