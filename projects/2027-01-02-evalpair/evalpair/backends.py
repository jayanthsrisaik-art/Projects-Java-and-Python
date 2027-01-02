"""Model backends that turn (variant, case, sample index) into an output string.

* ``MockBackend`` needs no network. It simulates an LLM whose chance of answering a case
  correctly depends on a shared per-case difficulty, the variant's skill (overall and per tag)
  and a per-variant, per-case interaction term. It then writes a real text answer, right or
  wrong, with formatting noise, so the graders are exercised on actual strings.
* ``AnthropicBackend`` calls the Claude Messages API (optional ``anthropic`` package).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .io import Case


@dataclass
class Variant:
    name: str
    prompt_template: str = "{input}"
    system: str | None = None
    model: str = "claude-opus-5-6"
    effort: str = "medium"
    max_tokens: int = 2048
    mock: dict = field(default_factory=dict)


def load_variant(path: str | Path) -> Variant:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "name" not in data:
        raise ValueError(f"{path}: variant needs a 'name'")
    known = {f for f in Variant.__dataclass_fields__}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown variant keys {sorted(unknown)}")
    return Variant(**data)


def render_prompt(variant: Variant, case: Case) -> str:
    return variant.prompt_template.replace("{input}", case.input)


# ---------------------------------------------------------------- mock backend


def _unit(*parts: Any) -> float:
    """Deterministic uniform number in [0, 1) from the given parts."""
    h = hashlib.blake2b("\x1f".join(map(str, parts)).encode(), digest_size=8).digest()
    return int.from_bytes(h, "big") / 2**64


def _normal(*parts: Any) -> float:
    """Deterministic standard normal (Box-Muller on two hashed uniforms)."""
    u1 = max(_unit("n1", *parts), 1e-12)
    u2 = _unit("n2", *parts)
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2 * math.pi * u2)


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


class MockBackend:
    """Simulated model. Config lives in the variant's ``mock`` block:

    ``skill`` (logit, default 1.0), ``tag_skill`` {tag: logit shift}, ``interaction_sd``
    (spread of per-case variant-specific luck, default 0.6), ``format_noise`` (share of correct
    answers wrapped in extra prose/markup, default 0.3) and ``seed``.
    """

    name = "mock"

    def __init__(self, case_seed: int = 0):
        self.case_seed = case_seed  # shared by all variants so they see the same difficulties

    def difficulty(self, case: Case) -> float:
        return 1.2 * _normal("difficulty", self.case_seed, case.id)

    def p_correct(self, variant: Variant, case: Case) -> float:
        m = variant.mock
        logit = float(m.get("skill", 1.0))
        for tag in case.tags:
            logit += float(m.get("tag_skill", {}).get(tag, 0.0))
        logit += float(m.get("interaction_sd", 0.6)) * _normal("inter", m.get("seed", 0), variant.name, case.id)
        return _sigmoid(logit - self.difficulty(case))

    def generate(self, variant: Variant, case: Case, sample: int) -> tuple[str, str | None]:
        m = variant.mock
        seed = m.get("seed", 0)
        correct = _unit("draw", seed, variant.name, case.id, sample) < self.p_correct(variant, case)
        noisy = _unit("fmt", seed, variant.name, case.id, sample) < float(m.get("format_noise", 0.3))
        pick = _unit("pick", seed, variant.name, case.id, sample)
        text = _answer(case, correct, noisy, pick)
        return text, "mock"


def _answer(case: Case, correct: bool, noisy: bool, pick: float) -> str:
    kind = case.grader["type"]
    exp = case.expected
    if kind == "numeric":
        val = float(exp)
        if not correct:
            val = val + (1 if pick < 0.5 else -1) * max(1.0, round(abs(val) * 0.1))
        s = f"{val:,.2f}".rstrip("0").rstrip(".") if noisy else (str(int(val)) if val == int(val) else str(val))
        return f"Working through it step by step, the total comes to {s}." if noisy else s
    if kind == "exact":
        val = str(exp)
        if not correct:
            m = _ISO_RE.match(val)
            if m:
                y, mo, d = m.groups()
                val = f"{y}-{d}-{mo}" if d != mo and int(d) <= 12 else f"{y}-{mo}-{int(d) % 28 + 1:02d}"
            else:
                val = val[::-1] if len(val) > 1 else val + "x"
        return f"The answer is {val}." if noisy else val
    if kind == "choice":
        choices = list(case.grader["choices"])
        val = str(exp)
        if not correct:
            others = [c for c in choices if c != val]
            val = others[int(pick * len(others))]
        return f"Category: {val.upper()}" if noisy else val
    if kind == "contains_all":
        items = [str(x) for x in exp]
        if not correct:
            items = items[:-1] + (["unknown"] if len(items) == 1 else [])
        body = ", ".join(items)
        return f"Here are the items mentioned: {body}." if noisy else body
    if kind == "json_fields":
        obj = dict(exp)
        if not correct:
            keys = sorted(obj)
            k = keys[int(pick * len(keys))]
            v = obj[k]
            obj[k] = v + 1 if isinstance(v, (int, float)) and not isinstance(v, bool) else f"{v} Holdings"
        body = json.dumps(obj)
        return f"Sure, here is the extraction:\n```json\n{body}\n```" if noisy else body
    if kind == "regex":
        return case.grader.get("example", "") if correct else "I am not sure."
    raise ValueError(f"mock backend cannot answer grader type {kind!r}")


# ----------------------------------------------------------- anthropic backend


class AnthropicBackend:
    """Calls Claude through the official SDK. Needs ``pip install anthropic`` and credentials
    (``ant auth login`` or ``ANTHROPIC_API_KEY``).

    Server-side refusal fallbacks are on, so a declined request can be answered by another model.
    That would confound an A/B comparison, so the serving model is recorded per sample in
    ``served_by`` and the compare report flags samples that were not served by the variant's model.
    """

    name = "anthropic"

    def __init__(self, client: Any | None = None):
        if client is None:
            try:
                import anthropic  # type: ignore
            except ImportError as exc:  # pragma: no cover - depends on environment
                raise RuntimeError("backend 'anthropic' needs: pip install anthropic") from exc
            client = anthropic.Anthropic()
        self.client = client

    def generate(self, variant: Variant, case: Case, sample: int) -> tuple[str, str | None]:
        kwargs: dict[str, Any] = dict(
            model=variant.model,
            max_tokens=variant.max_tokens,
            output_config={"effort": variant.effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": render_prompt(variant, case)}],
        )
        if variant.system:
            kwargs["system"] = variant.system
        resp = self.client.beta.messages.create(**kwargs)
        if resp.stop_reason == "refusal":
            return "", getattr(resp, "model", None)
        text = "".join(b.text for b in resp.content if getattr(b, "type", None) == "text")
        return text, getattr(resp, "model", None)


def make_backend(name: str, case_seed: int = 0) -> Any:
    if name == "mock":
        return MockBackend(case_seed=case_seed)
    if name == "anthropic":
        return AnthropicBackend()
    raise ValueError(f"unknown backend {name!r} (use 'mock' or 'anthropic')")


def default_backend() -> str:
    return os.environ.get("EVALPAIR_BACKEND", "mock")
