"""Optional live reader: ask Claude the natural-language question over compacted text.

Not needed for anything else in the project. Requires ``pip install anthropic`` and
credentials (``ant auth login`` or ``ANTHROPIC_API_KEY``).
"""

from __future__ import annotations

import re
from typing import Any

MODEL = "claude-opus-5-5"
SYSTEM = (
    "You answer questions about a JSON tool result. Use only the tool result. "
    "The result may have been compacted: a `_toolslim` object says how many records exist and how many are shown, "
    "`match` holds exact aggregates over the records the question names, `stats` and `by` hold exact aggregates over "
    "all records. If the tool result does not contain enough information, answer exactly UNKNOWN. "
    "Reply with only the answer: a number, an id, or a short value."
)


class ClaudeReader:
    def __init__(self, model: str = MODEL):
        import anthropic  # imported lazily so the offline project has no hard dependency

        self.client = anthropic.Anthropic()
        self.model = model

    def ask(self, question: str, tool_result: str) -> str:
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=1024,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM,
            messages=[{"role": "user", "content": f"<tool_result>\n{tool_result}\n</tool_result>\n\nQuestion: {question}"}],
        )
        if response.stop_reason == "refusal":
            return "UNKNOWN"
        return "".join(b.text for b in response.content if b.type == "text").strip()


def grade_text(reply: str, gold: Any) -> str:
    """Grade a free-text reply against the gold answer (correct / wrong / abstain)."""
    r = reply.strip().strip(".").strip()
    if not r or r.upper().startswith("UNKNOWN"):
        return "abstain"
    if isinstance(gold, (int, float)) and not isinstance(gold, bool):
        nums = re.findall(r"-?\d[\d,]*\.?\d*", r)
        for x in nums:
            try:
                if abs(float(x.replace(",", "")) - gold) <= 0.011:
                    return "correct"
            except ValueError:
                pass
        return "wrong"
    return "correct" if str(gold).lower() in r.lower() else "wrong"
