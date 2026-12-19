"""Wrap agent tools so their results are compacted before they reach the model."""

from __future__ import annotations

import functools
import json
from typing import Any, Callable

from .compact import slim, truncate_text


def slim_tool(budget: int = 1000) -> Callable:
    """Decorator for a tool function returning JSON-able data (or a JSON string).

    The wrapped function takes an extra keyword-only ``_question`` argument: the user
    request or the model's stated intent for the call, used to decide what to keep.
    It returns a string ready to put into a ``tool_result`` block.
    """

    def deco(fn: Callable[..., Any]) -> Callable[..., str]:
        @functools.wraps(fn)
        def wrapper(*args, _question: str = "", **kwargs) -> str:
            result = fn(*args, **kwargs)
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except json.JSONDecodeError:
                    return truncate_text(result, budget)
            return slim(result, _question, budget)

        return wrapper

    return deco
