"""Random schemas, near-valid instances and text mutations for differential tests."""
from __future__ import annotations

import json
import random
import string

KEYS = ["id", "name", "nam", "names", "priority", "qty", "tags", "meta", "a", "ab", "é", "x y"]
ENUM_STRS = ["low", "lowest", "high", "", "a\"b", "ü", "😀", "line\nbreak"]


def rand_schema(rng: random.Random, depth: int = 0) -> dict:
    kinds = ["string", "integer", "number", "boolean", "null", "enum"]
    if depth < 3:
        kinds += ["object", "object", "array"]
    k = rng.choice(kinds)
    s: dict = {}
    if k == "enum":
        pool = ENUM_STRS + [1, 1.0, 2, True, False, None, [1, 2], {"a": 1}]
        s["enum"] = rng.sample(pool, rng.randint(1, 4))
        return s
    if rng.random() < 0.15:
        s["type"] = [k, "null"] if k != "null" else ["null", "string"]
    else:
        s["type"] = k
    if k == "string":
        if rng.random() < 0.4:
            s["maxLength"] = rng.randint(0, 6)
        if rng.random() < 0.3:
            s["minLength"] = rng.randint(0, 3)
        if rng.random() < 0.2:
            s["pattern"] = rng.choice(["^[a-z]+$", "\\d", "^C\\d{3}$"])
    elif k in ("integer", "number"):
        if rng.random() < 0.4:
            s["minimum"] = rng.choice([0, 1, -5, 0.5])
        if rng.random() < 0.3:
            s["maximum"] = rng.choice([10, 100, 2.5])
        if rng.random() < 0.15:
            s["exclusiveMinimum"] = 0
        if rng.random() < 0.15:
            s["exclusiveMaximum"] = 50
    elif k == "object":
        keys = rng.sample(KEYS, rng.randint(0, 4))
        s["properties"] = {key: rand_schema(rng, depth + 1) for key in keys}
        if keys and rng.random() < 0.6:
            s["required"] = rng.sample(keys, rng.randint(1, len(keys)))
        r = rng.random()
        if r < 0.5:
            s["additionalProperties"] = False
        elif r < 0.65:
            s["additionalProperties"] = rand_schema(rng, depth + 1)
    elif k == "array":
        s["items"] = rand_schema(rng, depth + 1)
        if rng.random() < 0.3:
            s["maxItems"] = rng.randint(0, 3)
        if rng.random() < 0.3:
            s["minItems"] = rng.randint(0, 2)
    return s


def rand_value(rng: random.Random, schema, depth: int = 0):
    """Mostly-conforming instance with occasional wrong turns."""
    if rng.random() < 0.08 or depth > 5:
        return rand_any(rng, depth)
    if "enum" in schema:
        return rng.choice(schema["enum"]) if rng.random() < 0.8 else rng.choice(["lo", "highest", 3, "low "])
    t = schema.get("type")
    if isinstance(t, list):
        t = rng.choice(t)
    if t == "string":
        n = rng.randint(0, 8)
        return "".join(rng.choice(string.ascii_lowercase + "0123456789\"\\\n é😀") for _ in range(n))
    if t == "integer":
        return rng.choice([rng.randint(-10, 120), 3.0, 2.5, 0, 1e2])
    if t == "number":
        return rng.choice([rng.uniform(-10, 120), rng.randint(-3, 60), 0.5, 1e-7, -0.0])
    if t == "boolean":
        return rng.random() < 0.5
    if t == "null":
        return None
    if t == "object":
        props = schema.get("properties", {})
        out = {}
        for key, sub in props.items():
            if rng.random() < 0.85:
                out[key] = rand_value(rng, sub, depth + 1)
        if rng.random() < 0.2:
            out[rng.choice(["extra", "nam", "namez", "x"])] = rand_any(rng, depth + 1)
        items = list(out.items())
        rng.shuffle(items)
        return dict(items)
    if t == "array":
        return [rand_value(rng, schema.get("items", {}), depth + 1) for _ in range(rng.randint(0, 4))]
    return rand_any(rng, depth)


def rand_any(rng: random.Random, depth: int = 0):
    c = rng.randint(0, 7 if depth < 3 else 4)
    if c == 0:
        return None
    if c == 1:
        return rng.random() < 0.5
    if c == 2:
        return rng.randint(-1000, 1000)
    if c == 3:
        return rng.uniform(-1e6, 1e6)
    if c == 4:
        return "".join(rng.choice("abc\"\\\u0001é😀 ") for _ in range(rng.randint(0, 5)))
    if c == 5:
        return [rand_any(rng, depth + 1) for _ in range(rng.randint(0, 3))]
    return {rng.choice(KEYS): rand_any(rng, depth + 1) for _ in range(rng.randint(0, 3))}


def dumps_random(rng: random.Random, value) -> str:
    return json.dumps(value, ensure_ascii=rng.random() < 0.5, indent=rng.choice([None, None, 1, 2]),
                      separators=rng.choice([None, (",", ":"), (" , ", " : ")]))


MUTATION_TOKENS = ['"', ",", "}", "]", "{", "[", ":", "\\", "\\u", "\\ud83d", "\\udc00", "0", "-", ".", "e",
                   "+", "1", "t", "nul", "true", "NaN", "Infinity", " ", "\n", "\t", "\x00", "\x1f", "'", "01",
                   "1.", "-0", "1e", "1e+", ".5", "é"]


def mutate_text(rng: random.Random, text: str) -> str:
    for _ in range(rng.randint(1, 3)):
        op = rng.randint(0, 3)
        i = rng.randint(0, len(text))
        if op == 0:
            text = text[:i] + rng.choice(MUTATION_TOKENS) + text[i:]
        elif op == 1 and text:
            j = min(len(text), i + rng.randint(1, 3))
            text = text[:i] + text[j:]
        elif op == 2 and text:
            j = min(len(text), i + rng.randint(1, 3))
            text = text[:i] + rng.choice(MUTATION_TOKENS) + text[j:]
        else:
            text = text[:i]
    return text


def random_chunks(rng: random.Random, text: str) -> list[str]:
    out, i = [], 0
    while i < len(text):
        n = rng.choice([1, 1, 2, 3, 5, 8, 13, 100])
        out.append(text[i:i + n])
        i += n
    return out
