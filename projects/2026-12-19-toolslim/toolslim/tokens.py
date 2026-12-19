"""Deterministic token estimate and canonical JSON serialisation.

The estimate counts runs of word characters and single punctuation characters.
It is not a real BPE tokenizer, but it is deterministic, needs no download, and is
additive over JSON fragments (fragments join at punctuation), which the packer uses.
"""

from __future__ import annotations

import json
import re
from typing import Any

_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def count_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


def dumps(obj: Any) -> str:
    """Compact JSON used by every strategy, so token counts are comparable."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
