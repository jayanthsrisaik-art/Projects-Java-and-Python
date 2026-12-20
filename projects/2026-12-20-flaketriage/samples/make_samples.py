"""Regenerate samples/junit/: a small hand-designed history for repo 'shop'.

24 commits of 5 tests. tests/test_search.py::test_query_live_index times out at
commits 6, 12 and 18 and passes on retry each time (a flaky test). Commit 24
changes src/billing/models.py; test_refund fails with an assertion and the
flaky search test times out again.

    python samples/make_samples.py
"""

from pathlib import Path

OUT = Path(__file__).parent / "junit"
TESTS = [
    ("tests/test_billing.py", "test_refund", 0.12),
    ("tests/test_billing.py", "test_invoice_total", 0.08),
    ("tests/test_search.py", "test_query_live_index", 2.40),
    ("tests/test_search.py", "test_rank_order", 0.05),
    ("tests/test_cart.py", "test_add_item", 0.03),
]
CHANGES = ["src/cart/api.py", "src/billing/core.py", "src/search/api.py", "src/cart/models.py"]
TIMEOUT = ("failure", "Failed: Timeout &gt;30.0s", "30.12")
REGRESSION = ("failure", "AssertionError: expected status 200, got 500", "0.11")


def report(seq, attempt, runner, changed, fails, only=None):
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>', "<testsuites>", "  <properties>",
        '    <property name="repo" value="shop"/>',
        f'    <property name="run_id" value="shop-run-{seq:04d}"/>',
        f'    <property name="commit" value="c0ffee{seq:04d}"/>',
        f'    <property name="seq" value="{seq}"/>',
        f'    <property name="attempt" value="{attempt}"/>',
        f'    <property name="runner" value="{runner}"/>',
        f'    <property name="changed_paths" value="{changed}"/>',
        "  </properties>",
    ]
    files = {}
    for f, name, dur in TESTS:
        if only is None or name in only:
            files.setdefault(f, []).append((name, dur))
    for f, cases in files.items():
        lines.append(f'  <testsuite name="{f}" tests="{len(cases)}">')
        for name, dur in cases:
            if name in fails:
                kind, msg, fdur = fails[name]
                lines += [f'    <testcase name="{name}" file="{f}" time="{fdur}">',
                          f'      <{kind} message="{msg}">{msg}</{kind}>', "    </testcase>"]
            else:
                lines.append(f'    <testcase name="{name}" file="{f}" time="{dur}"/>')
        lines.append("  </testsuite>")
    lines.append("</testsuites>")
    (OUT / f"{seq:04d}-{attempt}.xml").write_text("\n".join(lines) + "\n")


def main():
    OUT.mkdir(exist_ok=True)
    for seq in range(1, 24):
        runner = f"runner-{seq % 4 + 1}"
        changed = CHANGES[seq % len(CHANGES)]
        if seq in (6, 12, 18):
            report(seq, 1, runner, changed, {"test_query_live_index": TIMEOUT})
            report(seq, 2, "runner-4", changed, {}, only={"test_query_live_index"})
        else:
            report(seq, 1, runner, changed, {})
    report(24, 1, "runner-3", "src/billing/models.py",
           {"test_refund": REGRESSION, "test_query_live_index": TIMEOUT})


if __name__ == "__main__":
    main()
