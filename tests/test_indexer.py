# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import os
import tempfile
import unittest
from unittest.mock import patch

import config
from indexer import build_index, chunk, load_excluded, read_file, save_excluded, save_upload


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

    def test_build_index_skips_removed_files_and_drops_their_chunks(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("keep.md", "removed.md"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as file:
                    file.write(name)
            stored = {"removed.md::0": {"source": "removed.md"}}
            deleted, added = [], []

            class Store:
                def get(self, include=None):
                    return {"ids": list(stored), "metadatas": list(stored.values())}

                def delete(self, ids):
                    deleted.extend(ids)

                def add_documents(self, documents, ids):
                    added.extend(document.metadata["source"] for document in documents)

            with patch.object(config, "PROJECT_DIR", folder), patch.object(
                config, "INDEX_STATUS_PATH", os.path.join(folder, ".localrag", "status.json")
            ), patch.object(
                config, "EXCLUDED_SOURCES_PATH", os.path.join(folder, ".localrag", "excluded.json")
            ):
                save_excluded({"removed.md"})
                self.assertEqual(load_excluded(), {"removed.md"})
                build_index(Store())

            self.assertEqual(added, ["keep.md"])
            self.assertEqual(deleted, ["removed.md::0"])
            self.assertTrue(os.path.exists(os.path.join(folder, "removed.md")))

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


class ReadFileFormatTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def path(self, name):
        return os.path.join(self.folder.name, name)

    def write(self, name, text):
        with open(self.path(name), "w", encoding="utf-8") as file:
            file.write(text)
        return self.path(name)

    def test_code_and_data_files_are_read_as_text(self):
        for name in ("settings.json", "deploy.yaml", "main.py", "query.sql"):
            self.assertEqual(read_file(self.write(name, "content of " + name)), "content of " + name)

    def test_csv_and_tsv_rows_become_lines(self):
        self.assertEqual(read_file(self.write("a.csv", "name,role\nAda,engineer\n,\n")),
                         "name | role\nAda | engineer")
        self.assertEqual(read_file(self.write("a.tsv", "name\trole\nAda\tengineer\n")),
                         "name | role\nAda | engineer")

    def test_docx_reads_paragraphs_and_tables_in_order(self):
        import docx
        document = docx.Document()
        document.add_paragraph("Before the table")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text, table.cell(0, 1).text = "Budget", "1200"
        document.add_paragraph("After the table")
        document.save(self.path("a.docx"))

        self.assertEqual(read_file(self.path("a.docx")),
                         "Before the table\n\nBudget | 1200\n\nAfter the table")

    def test_xlsx_reads_every_sheet_with_its_name(self):
        import openpyxl
        workbook = openpyxl.Workbook()
        workbook.active.title = "Costs"
        workbook.active.append(["Item", "Price"])
        workbook.active.append(["Laptop", 950])
        workbook.create_sheet("Empty")
        workbook.create_sheet("Notes").append(["Ship in March"])
        workbook.save(self.path("a.xlsx"))

        self.assertEqual(read_file(self.path("a.xlsx")),
                         "Sheet: Costs\nItem | Price\nLaptop | 950\n\nSheet: Notes\nShip in March")

    def test_pptx_reads_slide_text_and_notes(self):
        import pptx
        presentation = pptx.Presentation()
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = "Roadmap"
        slide.placeholders[1].text = "Offline mode"
        slide.notes_slide.notes_text_frame.text = "Mention the March date"
        presentation.save(self.path("a.pptx"))

        content = read_file(self.path("a.pptx"))
        self.assertTrue(content.startswith("Slide 1\n"))
        for text in ("Roadmap", "Offline mode", "Notes: Mention the March date"):
            self.assertIn(text, content)

    def test_rtf_is_converted_to_plain_text(self):
        path = self.write("a.rtf", r"{\rtf1\ansi{\fonttbl\f0 Helvetica;}\f0 Hello \b bold\b0  world\par}")
        self.assertEqual(read_file(path).strip(), "Hello bold world")

    def test_odt_reads_headings_and_paragraphs(self):
        import zipfile
        content = (
            '<office:document-content'
            ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
            "<office:body><office:text>"
            "<text:h>Minutes</text:h><text:p>Agreed the <text:span>budget</text:span></text:p>"
            "</office:text></office:body></office:document-content>"
        )
        with zipfile.ZipFile(self.path("a.odt"), "w") as archive:
            archive.writestr("content.xml", content)

        self.assertEqual(read_file(self.path("a.odt")), "Minutes\nAgreed the budget")

    def test_build_index_skips_a_damaged_file_and_keeps_going(self):
        self.write("broken.xlsx", "not really a spreadsheet")
        self.write("notes.md", "fine")
        added = []

        class Store:
            def get(self, include=None):
                return {"ids": [], "metadatas": []}

            def delete(self, ids):
                pass

            def add_documents(self, documents, ids):
                added.extend(document.metadata["source"] for document in documents)

        with patch.object(config, "PROJECT_DIR", self.folder.name), patch.object(
            config, "INDEX_STATUS_PATH", self.path("status.json")
        ), patch("builtins.print"):
            build_index(Store())

        self.assertEqual(added, ["notes.md"])


if __name__ == "__main__":
    unittest.main()
