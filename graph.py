# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""
The retrieve-then-generate flow, built as a LangGraph graph so conversation
history persists across turns (per thread_id) without any manual list-
juggling in chat.py or app.py.

Same behavior as before: retrieve top-K chunks, answer grounded in them.
The graph adds one thing on top - each thread_id keeps its own running
conversation, and every answer is generated with that full history in view.
"""

from typing import Annotated, Sequence, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import MemorySaver

import config
import providers
from vectorstore import get_vectorstore


class RAGState(TypedDict):
    messages: Annotated[Sequence[BaseMessage], add_messages]
    context: str
    sources: list[str]
    cite: bool             # number the passages and ask for [1], [2] in the answer
    passages: list[dict]   # what was retrieved, in the order it is numbered


def retrieve(state: RAGState):
    """Look up the latest question in the vector store."""
    question = state["messages"][-1].content
    docs = get_vectorstore().similarity_search(question, k=config.TOP_K)

    if not docs:
        return {
            "context": "No relevant information found in this project.",
            "sources": [],
            "passages": [],
        }

    context = "\n\n".join(
        (f"[{number}] " if state.get("cite") else "")
        + f"[{d.metadata['source']}]\n{d.page_content}"
        for number, d in enumerate(docs, 1)
    )
    sources = sorted({d.metadata["source"] for d in docs})
    passages = [
        {
            "source": d.metadata["source"],
            "chunk_index": d.metadata.get("chunk_index"),
            "text": d.page_content,
        }
        for d in docs
    ]
    return {"context": context, "sources": sources, "passages": passages}


NAME_SOURCES = "Mention which source file information came from when you use the context. "
CITE_PASSAGES = (
    "The passages in the context are numbered. After each statement that uses one, "
    "cite it by its number in square brackets, like [1] or [2][3]. Cite only "
    "numbers in the context below; numbers in earlier answers meant other "
    "passages. Don't add a list of sources at the end. "
)


# Small local models forget the instruction above by the end of the context.
CITE_REMINDER = (
    "\n\nEnd every sentence that uses a passage with its number, for example: "
    "The office opens at nine [2]. If the passages don't have the answer, say so "
    "and cite nothing."
)


def _prompt(state):
    """The system prompt and the ``(role, text)`` turns to send to the model."""
    cite = state.get("cite") and state.get("passages")
    system = (
        "Answer the user's question using the context below when it's relevant. "
        "If the context doesn't contain the answer, say you don't know rather "
        "than guessing. "
        + (CITE_PASSAGES if cite else NAME_SOURCES)
        + "You also have the ongoing conversation history - "
        "use it to understand follow-up questions.\n\n"
        f"Context:\n{state['context']}"
        + (CITE_REMINDER if cite else "")
    )
    turns = [
        ("assistant" if message.type == "ai" else "user", _extract_text(message.content))
        for message in state["messages"]
    ]
    return system, turns


def generate(state: RAGState):
    """Answer the question, grounded in the retrieved context and the
    conversation so far. The context is injected fresh each turn as a
    system message - it is NOT persisted into the conversation history,
    only the new answer is."""
    answer = providers.ask_model(providers.load_settings(), *_prompt(state))
    return {"messages": [AIMessage(content=answer)]}


_builder = StateGraph(RAGState)
_builder.add_node("retrieve", retrieve)
_builder.add_node("generate", generate)
_builder.add_edge(START, "retrieve")
_builder.add_edge("retrieve", "generate")
_builder.add_edge("generate", END)

_memory = MemorySaver()
graph = _builder.compile(checkpointer=_memory)


def _extract_text(content):
    """AIMessage.content is a plain string normally, but becomes a list of
    content blocks (e.g. a reasoning block plus a text block) when the model
    does extended reasoning. Pull out just the text either way."""
    if isinstance(content, str):
        return content

    parts = [
        block.get("text", "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    return "\n".join(parts).strip()


def _messages(question, history):
    messages = []
    for message in history or []:
        message_type = AIMessage if message["role"] == "assistant" else HumanMessage
        messages.append(message_type(content=message["content"]))
    return [*messages, HumanMessage(content=question)]


def answer_with_citations(question: str, history=None):
    """Answer with [1], [2] marks, in pieces. Returns ``(passages, pieces)``.

    ``passages`` are numbered from 1. ``pieces`` is ``providers.stream_model``'s
    generator: the model is asked when it is first read, and closing it ends
    the request.

    ``history`` is the whole conversation so far. Nothing is remembered between
    calls, so a question can be edited or asked again without its old version
    staying in the model's view.
    """
    state = {"messages": _messages(question, history), "cite": True}
    state.update(retrieve(state))
    return state["passages"], providers.stream_model(providers.load_settings(), *_prompt(state))


def ask(thread_id: str, question: str, history=None):
    """Ask a question within a given conversation thread. Returns (answer, sources)."""
    result = graph.invoke(
        {"messages": _messages(question, history)},
        config={"configurable": {"thread_id": thread_id}},
    )
    answer = _extract_text(result["messages"][-1].content)
    sources = result.get("sources", [])
    return answer, sources