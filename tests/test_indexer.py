# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import os
import tempfile
import unittest
from unittest.mock import patch

import config
from indexer import build_index, chunk, read_file, save_upload


class IndexerTests(unittest.TestCase):
    def test_build_index_removes_deleted_files_and_skips_unchanged_files(self):
        class FakeVectorStore:
            def __init__(self):
                self.documents = {}
                self.add_calls = 0

            def get(self, include=None):
                return {
                    "ids": list(self.documents),
                    "metadatas": [item[1].metadata for item in self.documents.values()],
                }

            def delete(self, ids):
                for doc_id in ids:
                    self.documents.pop(doc_id, None)

            def add_documents(self, documents, ids):
                self.add_calls += 1
                self.documents.update(zip(ids, [(document, document) for document in documents]))

        with tempfile.TemporaryDirectory() as project_dir, tempfile.TemporaryDirectory() as status_dir:
            path = os.path.join(project_dir, "notes.txt")
            with open(path, "w", encoding="utf-8") as file:
                file.write("Keep this content")
            store = FakeVectorStore()
            with patch.object(config, "PROJECT_DIR", project_dir), patch.object(
                config, "INDEX_STATUS_PATH", os.path.join(status_dir, "status.json")
            ):
                build_index(store)
                self.assertEqual(store.add_calls, 1)
                build_index(store)
                self.assertEqual(store.add_calls, 1)
                os.unlink(path)
                build_index(store)

            self.assertEqual(store.documents, {})

    def test_build_index_skips_the_app_and_its_data(self):
        with tempfile.TemporaryDirectory() as folder:
            for relative in ("notes.md", "LocalRAG/_internal/LICENSE.txt",
                             "LocalRAG.app/Contents/readme.txt", ".localrag/x.txt"):
                path = os.path.join(folder, relative)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as file:
                    file.write("text")

            added = []

            class Store:
                def get(self, include=None):
                    return {"ids": [], "metadatas": []}

                def delete(self, ids):
                    pass

                def add_documents(self, documents, ids):
                    added.extend(document.metadata["source"] for document in documents)

            with patch.object(config, "PROJECT_DIR", folder), patch.object(
                config, "APP_DIR", os.path.join(folder, "LocalRAG")
            ), patch.object(config, "DATA_DIR", os.path.join(folder, ".localrag")), patch.object(
                config, "INDEX_STATUS_PATH", os.path.join(folder, ".localrag", "status.json")
            ):
                build_index(Store())

            self.assertEqual(set(added), {"notes.md"})

    def test_save_upload_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "PROJECT_DIR", folder):
            first = save_upload("report.pdf", b"one")
            second = save_upload("report.pdf", b"two")

            self.assertEqual(os.path.basename(first), "report.pdf")
            self.assertEqual(os.path.basename(second), "report (2).pdf")
            with open(first, "rb") as file:
                self.assertEqual(file.read(), b"one")

    def test_save_upload_rejects_unsupported_types(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "PROJECT_DIR", folder):
            with self.assertRaises(ValueError):
                save_upload("program.exe", b"x")

    def test_chunk_preserves_content_with_overlap(self):
        with patch.object(config, "CHUNK_SIZE", 6), patch.object(config, "CHUNK_OVERLAP", 2):
            pieces = chunk("abcdefghij")

        self.assertEqual(pieces, ["abcdef", "efghij", "ij"])

    def test_chunk_discards_empty_text(self):
        self.assertEqual(chunk("   "), [])

    def test_read_file_supports_text(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as file:
            file.write("Local documentation")
            path = file.name

        try:
            self.assertEqual(read_file(path), "Local documentation")
        finally:
            os.unlink(path)

    def test_read_file_extracts_html_text_and_inline_script(self):
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False) as file:
            file.write("<h1>Project</h1><script>const name = 'RAG';</script>")
            path = file.name

        try:
            content = read_file(path)
            self.assertIn("Project", content)
            self.assertIn("const name = 'RAG';", content)
        finally:
            os.unlink(path)

    def test_read_file_ignores_unsupported_extensions(self):
        with tempfile.NamedTemporaryFile("w", suffix=".bin", delete=False) as file:
            file.write("not indexed")
            path = file.name

        try:
            self.assertIsNone(read_file(path))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
