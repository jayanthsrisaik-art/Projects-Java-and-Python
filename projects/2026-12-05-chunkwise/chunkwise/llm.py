"""Answer a question from packed chunks: offline extractive reader (default) or Claude.

Claude mode is optional. It needs the `anthropic` package and credentials
(`ANTHROPIC_API_KEY`, or a profile from `ant auth login`). Nothing else in the project needs it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .chunkers import Chunk
from .reader import read

MODEL = "claude-opus-5-5"
SYSTEM = (
    "Answer the question using only the numbered context chunks. "
    "Reply with the answer value only, then a space and the chunk number in brackets, e.g. `250ms [2]`. "
    "If the chunks do not contain the answer, reply `NOT FOUND`."
)


@dataclass
class Answer:
    text: str
    chunk_id: str | None
    mode: str


def format_context(packed: list[Chunk]) -> str:
    return "\n\n".join(f"[{i}] ({c.chunk_id})\n{c.text}" for i, c in enumerate(packed, 1))


def answer_mock(question: str, packed: list[Chunk], docs: dict[str, str]) -> Answer:
    cand = read(question, packed, docs)
    if cand is None:
        return Answer("NOT FOUND", None, "mock")
    return Answer(cand.text, cand.chunk.chunk_id, "mock")


def answer_claude(question: str, packed: list[Chunk], client=None) -> Answer:  # pragma: no cover - needs network
    import anthropic

    client = client or anthropic.Anthropic()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=1024,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "low"},
        system=SYSTEM,
        messages=[{
            "role": "user",
            "content": f"Context:\n{format_context(packed)}\n\nQuestion: {question}",
        }],
    )
    if response.stop_reason == "refusal":
        return Answer("REFUSED", None, "claude")
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    chunk_id = None
    if "[" in text and "]" in text:
        ref = text[text.rfind("[") + 1:text.rfind("]")]
        if ref.isdigit() and 1 <= int(ref) <= len(packed):
            chunk_id = packed[int(ref) - 1].chunk_id
    return Answer(text, chunk_id, "claude")
