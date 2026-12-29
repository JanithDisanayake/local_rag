# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import unittest

from langchain_core.documents import Document

from vectorstore import mentioned_sources, search

DECKS = [
    "GAIv1-EN-M01-Welcome_InstructorDeck.pptx",
    "GAIv1-EN-M03-IntroducingGenerativeAI_InstructorDeck.pptx",
    "GAIv1-EN-M08-ImplementingGenerativeAI_InstructorDeck.pptx",
]


class FakeVectorStore:
    """Ranks every chunk by a fixed score, ignoring the question, like a
    similarity search that knows nothing about file names."""

    def __init__(self, chunks):
        self.chunks = chunks  # (source, chunk_index, score), best score first

    def _document(self, source, index):
        return Document(page_content=f"{source} #{index}",
                        metadata={"source": source, "chunk_index": index})

    def get(self, include=None):
        return {"metadatas": [{"source": source, "chunk_index": index}
                              for source, index, _ in self.chunks]}

    def similarity_search(self, question, k, filter=None):
        ranked = sorted(self.chunks, key=lambda chunk: -chunk[2])
        if filter:
            ranked = [chunk for chunk in ranked if chunk[0] == filter["source"]]
        return [self._document(source, index) for source, index, _ in ranked[:k]]


class MentionedSourcesTests(unittest.TestCase):
    def test_full_file_name_ignoring_case(self):
        question = "What does gaiv1-en-m01-welcome_instructordeck.PPTX contain?"
        self.assertEqual(mentioned_sources(question, DECKS), [DECKS[0]])

    def test_file_name_without_extension(self):
        question = "Summarize GAIv1-EN-M03-IntroducingGenerativeAI_InstructorDeck"
        self.assertEqual(mentioned_sources(question, DECKS), [DECKS[1]])

    def test_path_and_bare_name_in_a_subfolder(self):
        sources = ["Papers/AWS_AI_Practitioner_Practice_Exam.docx", "notes.md"]
        self.assertEqual(
            mentioned_sources("Open Papers/AWS_AI_Practitioner_Practice_Exam.docx", sources),
            [sources[0]],
        )
        self.assertEqual(
            mentioned_sources("What's in AWS_AI_Practitioner_Practice_Exam?", sources),
            [sources[0]],
        )

    def test_name_inside_a_longer_name_does_not_count(self):
        sources = ["exam.docx", "Practice_Exam.docx"]
        self.assertEqual(mentioned_sources("What's in Practice_Exam.docx?", sources),
                         ["Practice_Exam.docx"])

    def test_short_stems_and_unnamed_questions_match_nothing(self):
        self.assertEqual(mentioned_sources("What is an io error?", ["io.py"]), [])
        self.assertEqual(mentioned_sources("What is prompt engineering?", DECKS), [])

    def test_longest_matches_first_and_capped(self):
        sources = ["a/notes.md", "b/notes.md", "c/notes.md", "d/notes.md", "b/notes.md.bak"]
        found = mentioned_sources("Compare b/notes.md with notes.md", sources)
        self.assertEqual(found[0], "b/notes.md")
        self.assertEqual(len(found), 3)


class SearchTests(unittest.TestCase):
    def setUp(self):
        # Without a file name, M08 and M03 outrank the Welcome deck.
        self.store = FakeVectorStore(
            [(DECKS[2], i, 0.9) for i in range(4)]
            + [(DECKS[1], i, 0.8) for i in range(4)]
            + [(DECKS[0], i, 0.1) for i in range(8)]
        )

    def test_named_file_comes_first(self):
        docs = search(f"What does {DECKS[0]} contain?", 5, store=self.store)
        self.assertEqual([d.metadata["source"] for d in docs], [DECKS[0]] * 5)

    def test_plain_question_uses_similarity_only(self):
        docs = search("What is generative AI?", 5, store=self.store)
        self.assertEqual([d.metadata["source"] for d in docs], [DECKS[2]] * 4 + [DECKS[1]])

    def test_small_named_file_is_topped_up_without_duplicates(self):
        store = FakeVectorStore([(DECKS[2], i, 0.9) for i in range(5)] + [(DECKS[0], 0, 0.1)])
        docs = search(f"Summarize {DECKS[0]}", 5, store=store)
        self.assertEqual([d.metadata["source"] for d in docs], [DECKS[0]] + [DECKS[2]] * 4)
        self.assertEqual(len({(d.metadata["source"], d.metadata["chunk_index"]) for d in docs}), 5)

    def test_two_named_files_share_the_slots(self):
        docs = search(f"Compare {DECKS[0]} and {DECKS[1]}", 5, store=self.store)
        sources = [d.metadata["source"] for d in docs]
        self.assertEqual(sources.count(DECKS[0]) + sources.count(DECKS[1]), 5)
        self.assertGreaterEqual(sources.count(DECKS[0]), 2)
        self.assertGreaterEqual(sources.count(DECKS[1]), 2)

    def test_empty_index(self):
        self.assertEqual(search("anything", 5, store=FakeVectorStore([])), [])


if __name__ == "__main__":
    unittest.main()
