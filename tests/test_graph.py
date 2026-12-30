# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import unittest
from unittest.mock import patch

from langchain_core.documents import Document

import graph

DOCS = [
    Document(page_content="Revenue was 4.82M.", metadata={"source": "q3.pdf", "chunk_index": 1}),
    Document(page_content="Renewals moved.", metadata={"source": "board.docx", "chunk_index": 0}),
]


class GraphTests(unittest.TestCase):
    def setUp(self):
        for target, name in (
            ("get_vectorstore", "store"),
            ("providers.ask_model", "model"),
            ("providers.stream_model", "stream"),
        ):
            patcher = patch(f"graph.{target}")
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.store.return_value.similarity_search.return_value = DOCS
        self.model.return_value = "4.82M"
        self.stream.side_effect = lambda *_: iter(["4.82M ", "[1]"])

    def system(self, model=None):
        return (model or self.stream).call_args.args[1]

    def test_passages_are_numbered_in_the_order_they_are_returned(self):
        passages, pieces = graph.answer_with_citations("Revenue?")

        self.assertEqual(list(pieces), ["4.82M ", "[1]"])
        self.assertEqual([p["source"] for p in passages], ["q3.pdf", "board.docx"])
        self.assertIn("[1] [q3.pdf]\nRevenue was 4.82M.", self.system())
        self.assertIn("[2] [board.docx]\nRenewals moved.", self.system())
        self.assertIn("square brackets", self.system())
        self.assertTrue(self.system().endswith(graph.CITE_REMINDER))

    def test_nothing_is_remembered_between_calls(self):
        graph.answer_with_citations("Old wording")
        graph.answer_with_citations("New wording", [{"role": "user", "content": "Earlier"}])

        self.assertEqual(
            self.stream.call_args.args[2], [("user", "Earlier"), ("user", "New wording")]
        )

    def test_no_citations_are_asked_for_when_nothing_was_found(self):
        self.store.return_value.similarity_search.return_value = []

        self.assertEqual(graph.answer_with_citations("Revenue?")[0], [])
        self.assertNotIn("square brackets", self.system())
        self.assertNotIn(graph.CITE_REMINDER, self.system())

    def test_the_streamlit_app_and_command_line_get_what_they_got_before(self):
        answer, sources = graph.ask("thread-test", "Revenue?")

        self.assertEqual(sources, ["board.docx", "q3.pdf"])
        self.assertIn("\n[q3.pdf]\nRevenue was 4.82M.", self.system(self.model))
        self.assertNotIn("[1]", self.system(self.model))
        self.assertIn("Mention which source file", self.system(self.model))


if __name__ == "__main__":
    unittest.main()
