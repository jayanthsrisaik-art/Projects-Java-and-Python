"""toolslim: query-aware compaction of large JSON tool results for LLM agents."""

from .compact import STRATEGIES, full, head, head_noted, slim, truncate
from .reader import answer
from .tokens import count_tokens, dumps

__all__ = [
    "STRATEGIES",
    "answer",
    "count_tokens",
    "dumps",
    "full",
    "head",
    "head_noted",
    "slim",
    "truncate",
]
__version__ = "0.1.0"
