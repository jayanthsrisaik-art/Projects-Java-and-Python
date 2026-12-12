"""Offline stand-ins for a streaming model.

``token_chunks`` splits text the way streamed tool-call deltas arrive: short,
irregular fragments that cut through keys, escapes and numbers.
``ScriptedModel`` replays one prepared output per attempt and records how
many characters it actually had to produce before the consumer hung up.
"""
from __future__ import annotations

import random
from typing import Iterator, Sequence


def token_chunks(text: str, seed: int = 0, min_len: int = 1, max_len: int = 8) -> list[str]:
    rng = random.Random(seed)
    out, i = [], 0
    while i < len(text):
        n = rng.randint(min_len, max_len)
        out.append(text[i:i + n])
        i += n
    return out


def anthropic_events(text: str, seed: int = 0, index: int = 0, name: str = "mock") -> list[dict]:
    """The event shapes of a streamed tool_use block (as plain dicts)."""
    ev = [{"type": "content_block_start", "index": index,
           "content_block": {"type": "tool_use", "id": "toolu_mock", "name": name, "input": {}}}]
    for c in token_chunks(text, seed):
        ev.append({"type": "content_block_delta", "index": index,
                   "delta": {"type": "input_json_delta", "partial_json": c}})
    ev.append({"type": "content_block_stop", "index": index})
    return ev


class ScriptedModel:
    """Attempt k streams ``outputs[min(k, len-1)]`` in token-sized chunks."""

    def __init__(self, outputs: Sequence[str], seed: int = 0):
        self.outputs = list(outputs)
        self.seed = seed
        self.calls: list[dict] = []

    def stream(self, prompt: str, feedback: list[str]) -> Iterator[str]:
        k = len(self.calls)
        text = self.outputs[min(k, len(self.outputs) - 1)]
        record = {"prompt": prompt, "feedback": list(feedback), "produced": 0, "length": len(text)}
        self.calls.append(record)
        return self._gen(text, record, self.seed + k)

    @staticmethod
    def _gen(text, record, seed):
        for c in token_chunks(text, seed):
            record["produced"] += len(c)
            yield c
