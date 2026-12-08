"""retry_call against a fake dependency that is rate-limited, then flaky, then fine.

Run:  python examples/flaky_dependency.py
"""

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from retrystorm import Backoff, CircuitBreaker, RetryBudget, RetryError, RetryPolicy, Retryable, retry_call

rng = random.Random(4)
state = {"n": 0}


def fetch_quote(ctx):
    state["n"] += 1
    remaining = ctx.remaining()
    # A real client would send this as e.g. `grpc-timeout` / `X-Request-Deadline`.
    print(f"  attempt {ctx.number}: {remaining:.2f}s of deadline left")
    if state["n"] == 1:
        raise Retryable("429 Too Many Requests", retry_after=0.3)
    if rng.random() < 0.5:
        raise ConnectionError("connection reset")
    return {"symbol": "XYZ", "price": 101.25}


policy = RetryPolicy(
    max_attempts=4,
    backoff=Backoff(base=0.05, cap=1.0, jitter="full", rng=random.Random(1)),
    budget=RetryBudget(ratio=0.1, min_per_sec=1.0, cap=10.0),
    breaker=CircuitBreaker(failure_threshold=0.5, window=20, min_calls=10, open_seconds=5.0),
    deadline=3.0,
)

for i in range(3):
    print(f"call {i + 1}")
    try:
        print("  ->", retry_call(fetch_quote, policy))
    except RetryError as e:
        print("  -> gave up:", e.reason, "after", e.attempts, "attempts")
print("budget tokens left:", round(policy.budget.tokens, 2), "| breaker:", policy.breaker.state)
