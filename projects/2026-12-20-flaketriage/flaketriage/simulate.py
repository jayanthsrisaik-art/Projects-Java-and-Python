"""Synthetic CI history with known failure causes.

Each repo is a branch of commits. Every commit gets one CI run (attempt 1);
tests that fail are retried once (attempt 2) on a random runner. Failures
come from three causes, and the generator records which one produced each
attempt-1 failure:

* ``regression`` - a commit broke the test; it stays broken until a later
  commit fixes it. 20% of regressions are intermittent (a race or ordering
  bug introduced by the change), so they can pass on retry.
* ``flake`` - a flaky test failed by chance (timeouts, network, or an
  order-dependent assertion that looks like a real assertion failure).
* ``infra`` - a runner had an outage window (disk full, docker daemon,
  network) and random tests on it failed.

``flake`` and ``infra`` are both "not caused by the code"; the model's
positive class is ``regression``.

Half of each suite exists at the first commit; the rest is added over
time (the adding commit changes the test's module), so a short history does
not by itself mean anything about the cause of a failure.

Tests cover their own module and, 30% of the time, a second module that is
not visible from the test's name, so a commit can break a test whose file
name does not match the changed paths.
"""

from __future__ import annotations

import csv
import hashlib
import random
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

MODULE_NAMES = (
    "billing", "auth", "search", "cart", "orders", "profile", "export", "notify",
    "ledger", "reports", "sync", "media", "pricing", "inventory", "shipping", "audit",
)
VERBS = ("create", "update", "delete", "list", "get", "refund", "merge", "parse",
         "render", "retry", "validate", "export")


@dataclass(frozen=True)
class WorldConfig:
    n_repos: int = 10
    n_commits: int = 300
    n_modules: int = 10
    tests_per_module: int = 12
    flaky_frac: float = 0.12
    regression_rate: float = 0.07
    intermittent_regression_frac: float = 0.2
    fix_prob: float = 0.35
    n_runners: int = 6
    outages_per_repo: int = 3
    outage_fail_prob: float = 0.04
    timeout_s: float = 30.0


@dataclass
class _Test:
    test_id: str
    module: str
    covers: tuple[str, ...]
    base_duration: float
    flake_p: float
    flake_style: str | None
    added_at: int = 0


@dataclass
class _Regression:
    test_id: str
    fail_p: float
    style: str
    detail: str


def _sha(*parts: object) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12]


def _message(rng: random.Random, style: str, detail: str = "") -> tuple[str, str]:
    """(status, message) for a failure of the given style."""
    if style == "timeout":
        return "fail", f"Failed: Timeout >{30.0:.1f}s"
    if style == "network":
        port = rng.choice((5432, 6379, 8080, 9200))
        return "error", (f"requests.exceptions.ConnectionError: HTTPConnectionPool(host='localhost', "
                         f"port={port}): Max retries exceeded")
    if style == "order":
        a, b = rng.randint(1, 9), rng.randint(10, 20)
        return "fail", f"AssertionError: assert {a} == {b}"
    if style == "resource":
        return "error", rng.choice((
            "OSError: [Errno 28] No space left on device",
            "docker: Error response from daemon: container killed (OOMKilled)",
            "OSError: [Errno 24] Too many open files",
        ))
    if style == "assertion":
        return "fail", detail
    if style == "exception":
        return "error", detail
    raise ValueError(style)


def _regression_detail(rng: random.Random, style: str) -> str:
    if style == "assertion":
        return rng.choice((
            f"AssertionError: expected status 200, got {rng.choice((400, 409, 422, 500))}",
            f"AssertionError: assert {rng.randint(1, 99)} == {rng.randint(100, 999)}",
            "AssertionError: assert 'pending' == 'settled'",
            f"AssertionError: Lists differ: first differing element {rng.randint(0, 9)}",
        ))
    if style == "exception":
        return rng.choice((
            "AttributeError: 'NoneType' object has no attribute 'amount'",
            f"KeyError: 'field_{rng.randint(1, 30)}'",
            "TypeError: unsupported operand type(s) for +: 'int' and 'str'",
            "ValueError: invalid literal for int() with base 10: ''",
        ))
    return ""


def _make_repo_tests(rng: random.Random, cfg: WorldConfig) -> tuple[list[str], list[_Test]]:
    modules = rng.sample(MODULE_NAMES, cfg.n_modules)
    tests = []
    for m in modules:
        for j in range(cfg.tests_per_module):
            covers = (m,)
            if rng.random() < 0.3:
                covers = (m, rng.choice([x for x in modules if x != m]))
            flaky = rng.random() < cfg.flaky_frac
            tests.append(_Test(
                test_id=f"tests/test_{m}.py::test_{rng.choice(VERBS)}_{j}",
                module=m,
                covers=covers,
                base_duration=round(rng.lognormvariate(-1.0, 1.0), 4),
                flake_p=rng.uniform(0.02, 0.2) if flaky else 0.0,
                flake_style=rng.choices(("timeout", "network", "order"), (0.45, 0.25, 0.3))[0]
                if flaky else None,
                # half the suite exists from the start; the rest is added over time
                added_at=0 if rng.random() < 0.5 else rng.randrange(int(cfg.n_commits * 0.8)),
            ))
    return modules, tests


def _execute(rng, test: _Test, reg: _Regression | None, runner_down: bool, cfg: WorldConfig):
    """One execution -> (status, duration, message, cause or None)."""
    if reg is not None and rng.random() < reg.fail_p:
        status, msg = _message(rng, reg.style, reg.detail)
        cause = "regression"
        style = reg.style
    elif test.flake_style and rng.random() < test.flake_p:
        status, msg = _message(rng, test.flake_style)
        cause, style = "flake", test.flake_style
    elif runner_down and rng.random() < cfg.outage_fail_prob:
        style = rng.choice(("resource", "network"))
        status, msg = _message(rng, style)
        cause = "infra"
    else:
        return "pass", round(test.base_duration * rng.lognormvariate(0, 0.15), 4), "", None
    if style == "timeout":
        duration = round(cfg.timeout_s + rng.uniform(0, 0.5), 4)
    elif style in ("network", "resource"):
        duration = round(rng.uniform(0.01, 5.0), 4)
    else:
        duration = round(test.base_duration * rng.lognormvariate(0, 0.2), 4)
    return status, duration, msg, cause


def _write_report(path: Path, props: dict[str, str], results: list[tuple]) -> None:
    root = ET.Element("testsuites")
    pe = ET.SubElement(root, "properties")
    for k, v in props.items():
        ET.SubElement(pe, "property", name=k, value=v)
    by_file: dict[str, list[tuple]] = {}
    for res in results:
        by_file.setdefault(res[0].split("::")[0], []).append(res)
    for file_, cases in sorted(by_file.items()):
        suite = ET.SubElement(root, "testsuite", name=file_, tests=str(len(cases)))
        for test_id, status, duration, message in cases:
            case = ET.SubElement(suite, "testcase", name=test_id.split("::")[1], file=file_,
                                 time=f"{duration:.4f}")
            if status == "fail":
                ET.SubElement(case, "failure", message=message).text = message
            elif status == "error":
                ET.SubElement(case, "error", message=message).text = message
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def simulate_repo(cfg: WorldConfig, seed: int, repo_idx: int, out_dir: Path) -> list[dict]:
    """Write JUnit reports for one repo; return ground-truth rows for attempt-1 failures."""
    rng = random.Random(f"{seed}:{repo_idx}")
    repo = f"repo-{seed}-{repo_idx:02d}"
    modules, tests = _make_repo_tests(rng, cfg)
    covering: dict[str, list[_Test]] = {m: [] for m in modules}
    for t in tests:
        for m in t.covers:
            covering[m].append(t)
    runners = [f"runner-{i + 1}" for i in range(cfg.n_runners)]
    outages = []
    for _ in range(cfg.outages_per_repo):
        start = rng.randrange(cfg.n_commits)
        outages.append((rng.choice(runners), start, start + rng.randint(5, 15)))

    repo_dir = out_dir / repo
    repo_dir.mkdir(parents=True, exist_ok=True)
    active: dict[str, _Regression] = {}
    truth: list[dict] = []
    for seq in range(cfg.n_commits):
        n_changed = rng.choices((1, 2, 3), (0.5, 0.35, 0.15))[0]
        changed = set(rng.sample(modules, n_changed))
        # fixes: each open regression is fixed with prob fix_prob by a commit touching its module
        for tid in list(active):
            if rng.random() < cfg.fix_prob:
                del active[tid]
                changed.add(tid.split("::")[0][len("tests/test_"):-3])
        # tests added by this commit change their module too
        live = [t for t in tests if t.added_at <= seq]
        changed.update(t.module for t in live if t.added_at == seq and seq > 0)
        # new regressions in tests covering a changed module
        if seq > 0 and rng.random() < cfg.regression_rate:
            candidates = [t for m in sorted(changed) for t in covering[m]
                          if t.test_id not in active and t.added_at <= seq]
            for t in rng.sample(candidates, min(len(candidates), rng.randint(1, 3))):
                style = rng.choices(("assertion", "timeout", "exception"), (0.7, 0.15, 0.15))[0]
                fail_p = (rng.uniform(0.3, 0.7)
                          if rng.random() < cfg.intermittent_regression_frac else 1.0)
                active[t.test_id] = _Regression(t.test_id, fail_p, style,
                                                _regression_detail(rng, style))
        commit = _sha(repo, seq)
        run_id = f"{repo}-run-{seq:04d}"
        changed_paths = sorted(f"src/{m}/{rng.choice(('api', 'core', 'models', 'utils'))}.py"
                               for m in changed)
        base_props = {"repo": repo, "commit": commit, "seq": str(seq), "run_id": run_id,
                      "changed_paths": ",".join(changed_paths)}

        def down(runner: str) -> bool:
            return any(r == runner and a <= seq < b for r, a, b in outages)

        runner = rng.choice(runners)
        results, failed = [], []
        for t in live:
            status, dur, msg, cause = _execute(rng, t, active.get(t.test_id), down(runner), cfg)
            results.append((t.test_id, status, dur, msg))
            if cause:
                failed.append(t)
                truth.append({"repo": repo, "run_id": run_id, "test_id": t.test_id,
                              "cause": cause})
        _write_report(repo_dir / f"{seq:04d}-1.xml",
                      {**base_props, "attempt": "1", "runner": runner}, results)
        if failed:
            runner2 = rng.choice(runners)
            retry = []
            for t in failed:
                status, dur, msg, _ = _execute(rng, t, active.get(t.test_id), down(runner2), cfg)
                retry.append((t.test_id, status, dur, msg))
            _write_report(repo_dir / f"{seq:04d}-2.xml",
                          {**base_props, "attempt": "2", "runner": runner2}, retry)
    return truth


def simulate_world(cfg: WorldConfig, seed: int, out_dir: str | Path) -> Path:
    """Simulate ``cfg.n_repos`` repos under out_dir; writes truth.csv; returns its path."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    truth: list[dict] = []
    for i in range(cfg.n_repos):
        truth.extend(simulate_repo(cfg, seed, i, out))
    path = out / "truth.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["repo", "run_id", "test_id", "cause"])
        w.writeheader()
        w.writerows(truth)
    return path


def load_truth(path: str | Path) -> dict[tuple[str, str], str]:
    with Path(path).open() as fh:
        return {(r["run_id"], r["test_id"]): r["cause"] for r in csv.DictReader(fh)}
