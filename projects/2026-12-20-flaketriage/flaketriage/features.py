"""Point-in-time features for each first-attempt test failure.

The scan walks a repo's runs in commit order. For every failing test in an
attempt-1 run it computes features from state built *only* from earlier runs
(plus facts known when the run finishes: its own changed paths, other
failures in the same run, the failure message and duration). The retry
outcome of the current run is applied to state *after* its features are
emitted, so a model never sees the answer the rerun would give.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from .junit import Run, module_of_path, module_of_test

FAIL = ("fail", "error")

MSG_KINDS = ("timeout", "network", "resource", "assertion", "exception", "other")
_MSG_RULES = (
    ("timeout", re.compile(r"timeout|timed out|deadline exceeded", re.I)),
    ("network", re.compile(r"connection(error| refused| reset)|max retries|econnrefused|"
                           r"name or service not known|socket|broken pipe|503", re.I)),
    ("resource", re.compile(r"no space left|out of memory|memoryerror|oomkilled|"
                            r"too many open files|resource temporarily|daemon", re.I)),
    ("assertion", re.compile(r"assert", re.I)),
    ("exception", re.compile(r"\b\w+(error|exception)\b", re.I)),
)

FEATURES = (
    "log_hist_runs",
    "hist_fail_rate",
    "hist_flip_rate",
    "log_retry_pass",
    "retry_pass_frac",
    "prev_failed",
    "log_fail_streak",
    "touches_module",
    "log_commits_since_module_change",
    "log_other_failures",
    "same_module_failures",
    "runner_fail_ratio",
    "log_duration_ratio",
    "is_error_status",
    "log_sig_seen",
    "sig_retry_pass_frac",
    *(f"msg_{k}" for k in MSG_KINDS),
)

FEATURE_GROUPS = {
    "test_history": ("log_hist_runs", "hist_fail_rate", "hist_flip_rate", "prev_failed",
                     "log_fail_streak"),
    "retry_history": ("log_retry_pass", "retry_pass_frac", "log_sig_seen", "sig_retry_pass_frac"),
    "diff": ("touches_module", "log_commits_since_module_change"),
    "run_context": ("log_other_failures", "same_module_failures", "runner_fail_ratio"),
    "failure_text": ("log_duration_ratio", "is_error_status", *(f"msg_{k}" for k in MSG_KINDS)),
}


def message_kind(message: str) -> str:
    for kind, rx in _MSG_RULES:
        if rx.search(message):
            return kind
    return "other"


_SIG_SUBS = (
    (re.compile(r"'[^']*'|\"[^\"]*\""), "<s>"),
    (re.compile(r"0x[0-9a-f]+", re.I), "<hex>"),
    (re.compile(r"\d+(\.\d+)?"), "<n>"),
    (re.compile(r"\s+"), " "),
)


def signature(message: str) -> str:
    """Normalise a failure message so repeats of the same failure compare equal."""
    s = message.lower()
    for rx, rep in _SIG_SUBS:
        s = rx.sub(rep, s)
    return s.strip()[:120]


@dataclass
class _TestState:
    n_exec: int = 0
    n_fail: int = 0
    n_flips: int = 0
    last_failed: bool | None = None
    streak: int = 0
    retry_pass: int = 0
    retry_fail: int = 0
    pass_durations: deque = field(default_factory=lambda: deque(maxlen=20))


@dataclass
class FailureRow:
    repo: str
    run_id: str
    seq: int
    commit: str
    runner: str
    test_id: str
    status: str
    message: str
    duration: float
    features: dict[str, float]
    evidence: dict[str, object]
    retry_status: str | None = None  # filled in after the scan; never a feature


class FeatureBuilder:
    """Incremental state for one repo. Feed runs in (seq, attempt) order."""

    HIST_CAP = 50  # history length saturates; beyond 50 runs it says nothing new
    RUNNER_WINDOW = 300
    GLOBAL_WINDOW = 3000

    def __init__(self, repo: str):
        self.repo = repo
        self.tests: dict[str, _TestState] = defaultdict(_TestState)
        self.sig_seen: Counter = Counter()        # (test_id, sig) -> failures seen
        self.sig_retry_pass: Counter = Counter()  # (test_id, sig) -> of those, passed on retry
        self.module_last_change: dict[str, int] = {}
        self.runner_hist: dict[str, deque] = defaultdict(lambda: deque(maxlen=self.RUNNER_WINDOW))
        self.global_hist: deque = deque(maxlen=self.GLOBAL_WINDOW)
        self.pending: dict[tuple[str, str], tuple[str, FailureRow | None]] = {}
        self.last_seq: int | None = None

    # -- feature computation --------------------------------------------
    def _features_for_run(self, run: Run) -> list[FailureRow]:
        changed_modules = {module_of_path(p) for p in run.changed_paths}
        failures = [r for r in run.results if r.status in FAIL]
        fail_modules = Counter(module_of_test(r.test_id) for r in failures)
        rh = self.runner_hist[run.runner]
        runner_rate = (sum(rh) + 1) / (len(rh) + 50)
        global_rate = (sum(self.global_hist) + 1) / (len(self.global_hist) + 50)
        runner_ratio = runner_rate / global_rate

        rows = []
        for r in failures:
            st = self.tests[r.test_id]
            mod = module_of_test(r.test_id)
            touches = mod in changed_modules
            if touches:
                since = 0
            elif mod in self.module_last_change:
                since = run.seq - self.module_last_change[mod]
            else:
                since = 100
            since = min(since, 100)
            med = statistics.median(st.pass_durations) if st.pass_durations else None
            dur_ratio = (r.duration + 0.01) / (med + 0.01) if med is not None else 1.0
            kind = message_kind(r.message)
            sig = signature(r.message)
            seen = self.sig_seen[(r.test_id, sig)]
            sig_rp = self.sig_retry_pass[(r.test_id, sig)]
            retried = st.retry_pass + st.retry_fail
            f = {
                "log_hist_runs": math.log1p(min(st.n_exec, self.HIST_CAP)),
                "hist_fail_rate": st.n_fail / st.n_exec if st.n_exec else 0.0,
                "hist_flip_rate": st.n_flips / (st.n_exec - 1) if st.n_exec > 1 else 0.0,
                "log_retry_pass": math.log1p(st.retry_pass),
                "retry_pass_frac": st.retry_pass / retried if retried else 0.0,
                "prev_failed": 1.0 if st.last_failed else 0.0,
                "log_fail_streak": math.log1p(st.streak if st.last_failed else 0),
                "touches_module": 1.0 if touches else 0.0,
                "log_commits_since_module_change": math.log1p(since),
                "log_other_failures": math.log1p(len(failures) - 1),
                "same_module_failures": float(fail_modules[mod] - 1),
                "runner_fail_ratio": runner_ratio,
                "log_duration_ratio": math.log(dur_ratio),
                "is_error_status": 1.0 if r.status == "error" else 0.0,
                "log_sig_seen": math.log1p(seen),
                "sig_retry_pass_frac": sig_rp / seen if seen else 0.0,
            }
            for k in MSG_KINDS:
                f[f"msg_{k}"] = 1.0 if kind == k else 0.0
            evidence = {
                "module": mod,
                "commit_touches_module": touches,
                "commits_since_module_change": since,
                "prior_runs": st.n_exec,
                "prior_failures": st.n_fail,
                "prior_retry_passes": st.retry_pass,
                "prior_retry_failures": st.retry_fail,
                "failed_on_previous_run": bool(st.last_failed),
                "other_failures_in_run": len(failures) - 1,
                "same_module_failures_in_run": fail_modules[mod] - 1,
                "runner_fail_ratio": round(runner_ratio, 3),
                "duration_ratio": round(dur_ratio, 3),
                "message_kind": kind,
                "same_signature_seen": seen,
                "same_signature_passed_on_retry": sig_rp,
            }
            rows.append(FailureRow(
                repo=run.repo, run_id=run.run_id, seq=run.seq, commit=run.commit,
                runner=run.runner, test_id=r.test_id, status=r.status, message=r.message,
                duration=r.duration, features=f, evidence=evidence,
            ))
        return rows

    # -- state updates ----------------------------------------------------
    def _update_first_attempt(self, run: Run, rows: list[FailureRow]) -> None:
        by_test = {row.test_id: row for row in rows}
        for r in run.results:
            if r.status == "skip":
                continue
            failed = r.status in FAIL
            st = self.tests[r.test_id]
            if st.last_failed is not None and st.last_failed != failed:
                st.n_flips += 1
            st.streak = st.streak + 1 if (failed and st.last_failed) else (1 if failed else 0)
            st.last_failed = failed
            st.n_exec += 1
            st.n_fail += failed
            if not failed:
                st.pass_durations.append(r.duration)
            else:
                self.pending[(run.run_id, r.test_id)] = (signature(r.message), by_test.get(r.test_id))
                self.sig_seen[(r.test_id, signature(r.message))] += 1
            self.runner_hist[run.runner].append(1 if failed else 0)
            self.global_hist.append(1 if failed else 0)
        for p in run.changed_paths:
            self.module_last_change[module_of_path(p)] = run.seq

    def _update_retry(self, run: Run) -> None:
        for r in run.results:
            key = (run.run_id, r.test_id)
            if key not in self.pending or r.status == "skip":
                continue
            sig, row = self.pending.pop(key)
            st = self.tests[r.test_id]
            if r.status in FAIL:
                st.retry_fail += 1
            else:
                st.retry_pass += 1
                self.sig_retry_pass[(r.test_id, sig)] += 1
            if row is not None:
                row.retry_status = r.status
            self.runner_hist[run.runner].append(1 if r.status in FAIL else 0)

    def feed(self, run: Run) -> list[FailureRow]:
        """Process one run; returns failure rows for attempt-1 runs (else [])."""
        if run.repo != self.repo:
            raise ValueError("run belongs to another repo")
        if self.last_seq is not None and run.seq < self.last_seq:
            raise ValueError("runs must be fed in seq order")
        self.last_seq = run.seq
        if run.attempt == 1:
            rows = self._features_for_run(run)
            self._update_first_attempt(run, rows)
            return rows
        self._update_retry(run)
        return []


def build_features(runs: list[Run]) -> list[FailureRow]:
    """Feature rows for every attempt-1 failure across the given runs (any repos)."""
    by_repo: dict[str, list[Run]] = defaultdict(list)
    for run in runs:
        by_repo[run.repo].append(run)
    out: list[FailureRow] = []
    for repo in sorted(by_repo):
        fb = FeatureBuilder(repo)
        for run in sorted(by_repo[repo], key=lambda r: (r.seq, r.attempt, r.run_id)):
            out.extend(fb.feed(run))
    return out


def feature_matrix(rows: list[FailureRow]) -> list[list[float]]:
    return [[row.features[name] for name in FEATURES] for row in rows]
