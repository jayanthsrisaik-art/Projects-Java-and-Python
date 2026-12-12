"""The Anthropic adapter, exercised with fake SDK objects (no network)."""
import json
from types import SimpleNamespace as NS

from streamshape import run_tool_call
from streamshape.anthropic_adapter import AnthropicToolModel, partial_json_deltas
from streamshape.mock import anthropic_events

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["city"],
          "properties": {"city": {"type": "string"}, "unit": {"enum": ["c", "f"]}}}


def as_objects(events):
    def conv(x):
        return NS(**{k: conv(v) for k, v in x.items()}) if isinstance(x, dict) else x
    return [conv(e) for e in events]


def test_extracts_partial_json_from_dicts_and_objects():
    text = '{"city": "Paris", "unit": "c"}'
    assert "".join(partial_json_deltas(anthropic_events(text, seed=3))) == text
    assert "".join(partial_json_deltas(as_objects(anthropic_events(text, seed=4)))) == text


def test_ignores_text_blocks_and_other_tools():
    events = [
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Let me check."}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "name": "other"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        {"type": "content_block_stop", "index": 1},
    ] + [dict(e, index=2) for e in anthropic_events('{"city": "Oslo"}', name="weather")]
    assert "".join(partial_json_deltas(events, tool_name="weather")) == '{"city": "Oslo"}'


class FakeStream:
    def __init__(self, events, client):
        self.events = events
        self.client = client

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.client.closed += 1
        return False

    def __iter__(self):
        for e in self.events:
            self.client.delivered += 1
            yield e

    def get_final_message(self):
        return NS(stop_reason="tool_use")


class FakeClient:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.requests = []
        self.closed = 0
        self.delivered = 0
        self.messages = NS(stream=self._stream)

    def _stream(self, **kw):
        self.requests.append(kw)
        text = self.outputs[min(len(self.requests) - 1, len(self.outputs) - 1)]
        return FakeStream(as_objects(anthropic_events(text, seed=len(self.requests), name=kw["tools"][0]["name"])), self)


def test_model_aborts_bad_stream_and_retries_with_feedback():
    bad = '{"unit": "kelvin", "city": "' + "x" * 300 + '"}'
    client = FakeClient([bad, '{"city": "Paris", "unit": "c"}'])
    model = AnthropicToolModel("weather", "Get weather", SCHEMA, client=client)
    out = run_tool_call(model, SCHEMA, "Weather in Paris?")
    assert out.ok and out.value == {"city": "Paris", "unit": "c"}
    req = client.requests[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["tools"][0]["eager_input_streaming"] is True
    assert req["tool_choice"] == {"type": "auto"}
    assert "rejected" in client.requests[1]["messages"][0]["content"]
    assert client.closed == 2  # the aborted stream was closed, not drained
    assert client.delivered < len(anthropic_events(bad, seed=1)) + 10


def test_no_tool_call_is_an_empty_document():
    client = FakeClient(["{}"])
    client.messages = NS(stream=lambda **kw: FakeStream([], client))
    model = AnthropicToolModel("weather", "Get weather", SCHEMA, client=client)
    out = run_tool_call(model, SCHEMA, "hi", max_attempts=1)
    assert not out.ok and out.attempts[0].result.status == "truncated"
    assert "did not call the tool" in out.attempts[0].result.feedback()
