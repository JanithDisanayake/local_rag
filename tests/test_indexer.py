import os
import tempfile
import unittest
from unittest.mock import patch

import config
from indexer import chunk, read_file


class IndexerTests(unittest.TestCase):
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
