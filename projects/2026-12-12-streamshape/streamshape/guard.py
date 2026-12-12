"""StreamGuard: parse + validate a streamed tool call, deliver fields as they
become final, and stop the stream at the first certain violation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, Protocol

from .parser import (BOOLEAN, NULL, NUMBER, STRING, IncompleteJSON, IncrementalParser, JSONSyntaxError,
                     Listener, Repair, format_path)
from .schema import CompiledSchema, StreamValidator, Violation

VALID, INVALID, SYNTAX_ERROR, TRUNCATED = "valid", "invalid", "syntax_error", "truncated"
SCALARS = (STRING, NUMBER, BOOLEAN, NULL)


@dataclass
class FieldEvent:
    path: tuple
    value: Any
    offset: int
    valid: bool  # no violation found inside this value


@dataclass
class GuardResult:
    status: str  # valid | invalid | syntax_error | truncated
    value: Any = None  # parsed value (valid/invalid) or repaired value (truncated)
    violations: list = field(default_factory=list)
    error: str | None = None
    detected_at: int | None = None  # char offset that made the problem certain
    chars_received: int = 0
    aborted: bool = False
    repair: Repair | None = None
    missing_required: list = field(default_factory=list)  # truncated: required keys never seen

    @property
    def ok(self) -> bool:
        return self.status == VALID

    @property
    def chars_to_detection(self) -> int | None:
        return None if self.detected_at is None else self.detected_at + 1

    def to_dict(self) -> dict:
        d = {"status": self.status, "detected_at_char": self.chars_to_detection,
             "chars_received": self.chars_received, "aborted": self.aborted,
             "violations": [v.to_dict() for v in self.violations]}
        if self.error:
            d["error"] = self.error
        if self.status == TRUNCATED and self.repair is not None:
            d["repaired_value"] = self.repair.value
            d["incomplete_paths"] = [format_path(p) for p in self.repair.incomplete]
            d["missing_required"] = self.missing_required
        elif self.value is not None:
            d["value"] = self.value
        return d

    def feedback(self) -> str:
        """One-paragraph correction message suitable for a retry prompt."""
        if self.status == SYNTAX_ERROR:
            return f"Your tool input was not valid JSON: {self.error}. Return only the JSON arguments."
        if self.status == TRUNCATED and self.chars_received == 0:
            return "You did not call the tool. Call it with JSON arguments."
        if self.status == TRUNCATED:
            return "Your tool input was cut off before it was complete. Keep it shorter."
        if self.violations:
            parts = [f"{format_path(v.path)} {v.message}" for v in self.violations[:3]]
            return "Your tool input violated the schema: " + "; ".join(parts) + ". Fix these fields."
        return ""


class _FieldWatcher(Listener):
    def __init__(self, guard: "StreamGuard", max_depth: int, on_field, on_text):
        self.guard = guard
        self.max_depth = max_depth
        self.on_field = on_field
        self.on_text = on_text

    def on_string_delta(self, path, ch, offset):
        if self.on_text is not None and 0 < len(path) <= self.max_depth:
            self.on_text(path, ch)

    def on_value(self, path, kind, value, offset):
        if self.on_field is not None and 0 < len(path) <= self.max_depth:
            n = len(path)
            valid = not any(v.path[:n] == path for v in self.guard.validator.violations)
            self.on_field(FieldEvent(path, value, offset, valid))


class StreamGuard:
    """Feed chunks; check ``should_abort`` after each; call ``finish()`` at the end.

    on_field(FieldEvent) fires once per value at depth <= ``field_depth`` when
    that value is complete -- never for a number that might still grow.
    on_text(path, ch) streams string characters for progressive display."""

    def __init__(self, schema: Any, *, on_field: Callable | None = None, on_text: Callable | None = None,
                 field_depth: int = 1, stop_on_violation: bool = True, reject_duplicate_keys: bool = True):
        self.compiled = schema if isinstance(schema, CompiledSchema) else CompiledSchema(schema)
        self.validator = StreamValidator(self.compiled)
        listeners: list[Listener] = [self.validator]
        if on_field is not None or on_text is not None:
            listeners.append(_FieldWatcher(self, field_depth, on_field, on_text))
        self.parser = IncrementalParser(listeners, reject_duplicate_keys=reject_duplicate_keys)
        self.stop_on_violation = stop_on_violation
        self.syntax_error: JSONSyntaxError | None = None
        self.chars_received = 0
        self.aborted = False

    @property
    def violations(self) -> list[Violation]:
        return self.validator.violations

    @property
    def should_abort(self) -> bool:
        return self.syntax_error is not None or (self.stop_on_violation and bool(self.violations))

    def feed(self, chunk: str) -> bool:
        """Returns True while it is worth reading more of the stream."""
        if self.should_abort:
            self.aborted = True
            return False
        self.chars_received += len(chunk)
        try:
            self.parser.feed(chunk)
        except JSONSyntaxError as e:
            self.syntax_error = e
        return not self.should_abort

    def finish(self) -> GuardResult:
        r = GuardResult(status=VALID, chars_received=self.chars_received, aborted=self.aborted)
        first_violation = min((v.offset for v in self.violations), default=None)
        if self.syntax_error is not None:
            r.status, r.error = SYNTAX_ERROR, self.syntax_error.message
            r.detected_at = self.syntax_error.offset
            if first_violation is not None and first_violation < r.detected_at:
                # the schema already failed before the text stopped being JSON
                r.status, r.detected_at = INVALID, first_violation
            r.violations = list(self.violations)
            return r
        if self.should_abort:  # stopped on a violation: do not wait for the end
            r.status, r.detected_at = INVALID, first_violation
            r.violations = list(self.violations)
            r.aborted = not self.parser.done
            return r
        try:
            r.value = self.parser.finish()
        except IncompleteJSON as e:
            r.violations = list(self.violations)
            if r.violations:
                r.status, r.detected_at = INVALID, first_violation
                return r
            r.status, r.error = TRUNCATED, e.message
            r.detected_at = max(e.offset - 1, 0)  # known only once the stream ends
            r.repair = self.parser.repair()
            r.missing_required = self._missing_required(r.repair)
            return r
        r.violations = list(self.violations)
        if r.violations:  # finish() may complete a top-level number and add one
            r.status = INVALID
            r.detected_at = min(v.offset for v in r.violations)
        return r

    def _missing_required(self, repair: Repair) -> list:
        """Required keys absent from objects that never closed (they may have
        been coming); reported as information, not as violations."""
        out = []
        val = repair.value
        for frame in self.validator._frames:
            if frame.kind != "object":
                continue
            obj = val
            try:
                for p in frame.path:
                    obj = obj[p]
            except (KeyError, IndexError, TypeError):
                continue
            for k in frame.node.required:
                if not isinstance(obj, dict) or k not in obj:
                    out.append(format_path(frame.path + (k,)))
        return out


def check_text(schema: Any, text: str, chunks: Iterable[str] | None = None, **kw) -> GuardResult:
    g = StreamGuard(schema, **kw)
    for c in (chunks if chunks is not None else [text]):
        if not g.feed(c):
            break
    return g.finish()


# --------------------------------------------------------------------------
# Retry loop around any streaming model
# --------------------------------------------------------------------------
class StreamingToolModel(Protocol):
    def stream(self, prompt: str, feedback: list[str]) -> Iterator[str]:
        """Yield the tool-call argument JSON as text fragments."""


@dataclass
class Attempt:
    result: GuardResult
    chars_streamed: int


@dataclass
class ToolCallOutcome:
    ok: bool
    value: Any
    attempts: list

    @property
    def total_chars_streamed(self) -> int:
        return sum(a.chars_streamed for a in self.attempts)


def run_tool_call(model: StreamingToolModel, schema: Any, prompt: str, max_attempts: int = 3,
                  **guard_kw) -> ToolCallOutcome:
    """Stream, abort at the first certain violation, retry with feedback."""
    compiled = schema if isinstance(schema, CompiledSchema) else CompiledSchema(schema)
    feedback: list[str] = []
    attempts = []
    for _ in range(max_attempts):
        g = StreamGuard(compiled, **guard_kw)
        stream = model.stream(prompt, list(feedback))
        try:
            for chunk in stream:
                if not g.feed(chunk):
                    break
        finally:
            close = getattr(stream, "close", None)
            if close is not None:
                close()  # stops generation (and billing) for real streams
        res = g.finish()
        attempts.append(Attempt(res, g.chars_received))
        if res.ok:
            return ToolCallOutcome(True, res.value, attempts)
        feedback.append(res.feedback())
    return ToolCallOutcome(False, None, attempts)
