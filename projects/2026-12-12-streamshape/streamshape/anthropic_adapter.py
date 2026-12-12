"""Optional live backend: stream a Claude tool call through StreamGuard.

Only imported when used; the ``anthropic`` package and credentials are not
needed for anything else in this project (tests use fake event objects).

Why this matters: with ``eager_input_streaming: true`` the API streams tool
input fragments as they are generated and no longer validates them, so
validation becomes the client's job.  ``AnthropicToolModel`` sets that flag
and yields the raw ``input_json_delta.partial_json`` text, which StreamGuard
checks character by character; on a violation ``run_tool_call`` closes the
stream (generation stops) and retries with feedback.
"""
from __future__ import annotations

from typing import Any, Iterable, Iterator

DEFAULT_MODEL = "claude-opus-5-5"


def _get(obj: Any, name: str, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def partial_json_deltas(events: Iterable[Any], tool_name: str | None = None) -> Iterator[str]:
    """Extract tool-input text from raw stream events (SDK objects or dicts).

    Only the first tool_use block (optionally the one named ``tool_name``) is
    followed; text blocks and thinking blocks are ignored."""
    active_index = None
    for ev in events:
        t = _get(ev, "type")
        if t == "content_block_start":
            block = _get(ev, "content_block")
            if active_index is None and _get(block, "type") == "tool_use" and (
                    tool_name is None or _get(block, "name") == tool_name):
                active_index = _get(ev, "index")
        elif t == "content_block_delta" and active_index is not None and _get(ev, "index") == active_index:
            delta = _get(ev, "delta")
            if _get(delta, "type") == "input_json_delta":
                yield _get(delta, "partial_json", "")
        elif t == "content_block_stop" and active_index is not None and _get(ev, "index") == active_index:
            return


class AnthropicToolModel:
    """StreamingToolModel backed by the Messages API (streaming, one tool)."""

    def __init__(self, tool_name: str, description: str, input_schema: dict, *,
                 client: Any = None, model: str = DEFAULT_MODEL, max_tokens: int = 4096,
                 system: str = "You fill in tool arguments exactly as the schema requires."):
        if client is None:
            import anthropic  # optional dependency

            client = anthropic.Anthropic()
        self.client = client
        self.model = model
        self.max_tokens = max_tokens
        self.system = system
        self.tool = {"name": tool_name, "description": description, "input_schema": input_schema,
                     "eager_input_streaming": True}
        self.last_stop_reason = None

    def stream(self, prompt: str, feedback: list[str]) -> Iterator[str]:
        text = prompt
        if feedback:
            text += "\n\nA previous attempt was rejected:\n- " + "\n- ".join(feedback)
        text += f"\n\nUse the {self.tool['name']} tool."
        return self._gen(text)

    def _gen(self, text: str) -> Iterator[str]:
        # tool_choice "auto": current models reject forced tool choice; the
        # prompt names the tool instead.  If no tool_use block arrives the
        # generator yields nothing and StreamGuard reports an empty document.
        with self.client.messages.stream(
            model=self.model,
            max_tokens=self.max_tokens,
            system=self.system,
            tools=[self.tool],
            tool_choice={"type": "auto"},
            messages=[{"role": "user", "content": text}],
        ) as stream:
            try:
                yield from partial_json_deltas(stream, self.tool["name"])
            except ValueError:
                # the SDK's own accumulator could not parse the input; the
                # guard has already seen the raw text and reports why.
                return
            final = stream.get_final_message()
            self.last_stop_reason = final.stop_reason
