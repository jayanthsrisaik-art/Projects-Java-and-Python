"""Parse JUnit XML reports into run metadata plus per-test results.

Run metadata travels as ``<properties>`` on the root element (``<testsuites>``
or a lone ``<testsuite>``). Most CI systems can add properties to the report
(pytest: ``record_testsuite_property``; or a small post-processing step).

Required properties: ``run_id``, ``repo``, ``commit``, ``seq`` (the commit's
position on the branch, an integer), ``runner``.
Optional: ``attempt`` (default 1; retries of failed tests use 2, 3, ...),
``changed_paths`` (comma or newline separated), ``started_at``.
"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

REQUIRED_PROPS = ("run_id", "repo", "commit", "seq", "runner")
STATUSES = ("pass", "fail", "error", "skip")


class JUnitError(ValueError):
    """Raised for reports that cannot be ingested."""


@dataclass(frozen=True)
class TestResult:
    __test__ = False  # not a pytest test class

    test_id: str
    status: str  # pass | fail | error | skip
    duration: float
    message: str


@dataclass
class Run:
    run_id: str
    attempt: int
    repo: str
    commit: str
    seq: int
    runner: str
    changed_paths: list[str] = field(default_factory=list)
    started_at: str = ""
    results: list[TestResult] = field(default_factory=list)
    content_hash: str = ""


def _properties(elem: ET.Element) -> dict[str, str]:
    props: dict[str, str] = {}
    container = elem.find("properties")
    if container is None:
        return props
    for p in container.findall("property"):
        name = p.get("name")
        if name:
            props[name] = p.get("value") if p.get("value") is not None else (p.text or "")
    return props


def _test_id(case: ET.Element) -> str:
    name = case.get("name")
    if not name:
        raise JUnitError("testcase without a name attribute")
    file_ = case.get("file")
    if file_:
        return f"{file_}::{name}"
    classname = case.get("classname", "")
    if not classname:
        return name
    # pytest classname style "tests.test_billing" or "tests.test_billing.TestX"
    parts = classname.split(".")
    cls = [p for p in parts if p[:1].isupper()]
    mods = [p for p in parts if not p[:1].isupper()]
    path = "/".join(mods) + ".py"
    return "::".join([path, *cls, name])


def _first_line(text: str | None) -> str:
    if not text:
        return ""
    for line in text.strip().splitlines():
        if line.strip():
            return line.strip()
    return ""


def _case_result(case: ET.Element) -> TestResult:
    status, message = "pass", ""
    for tag, st in (("failure", "fail"), ("error", "error"), ("skipped", "skip")):
        node = case.find(tag)
        if node is not None:
            status = st
            message = node.get("message") or _first_line(node.text)
            break
    try:
        duration = float(case.get("time", "0") or 0)
    except ValueError as exc:
        raise JUnitError(f"bad time attribute on {case.get('name')!r}") from exc
    return TestResult(_test_id(case), status, max(duration, 0.0), message[:500])


def parse_junit(xml_text: str | bytes) -> Run:
    """Parse one report. Raises :class:`JUnitError` on malformed input."""
    raw = xml_text.encode() if isinstance(xml_text, str) else xml_text
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise JUnitError(f"not well-formed XML: {exc}") from exc
    if root.tag == "testsuites":
        suites = root.findall("testsuite")
    elif root.tag == "testsuite":
        suites = [root]
    else:
        raise JUnitError(f"unexpected root element <{root.tag}>")

    props = _properties(root)
    if not props and suites:
        props = _properties(suites[0])
    missing = [k for k in REQUIRED_PROPS if not props.get(k)]
    if missing:
        raise JUnitError(f"missing run properties: {', '.join(missing)}")
    try:
        seq = int(props["seq"])
        attempt = int(props.get("attempt", "1") or 1)
    except ValueError as exc:
        raise JUnitError("seq and attempt must be integers") from exc
    if attempt < 1:
        raise JUnitError("attempt must be >= 1")

    changed = [
        p.strip()
        for p in props.get("changed_paths", "").replace("\n", ",").split(",")
        if p.strip()
    ]
    results: dict[str, TestResult] = {}
    for suite in suites:
        for case in suite.iter("testcase"):
            r = _case_result(case)
            if r.test_id in results:
                raise JUnitError(f"duplicate testcase {r.test_id!r}")
            results[r.test_id] = r
    return Run(
        run_id=props["run_id"],
        attempt=attempt,
        repo=props["repo"],
        commit=props["commit"],
        seq=seq,
        runner=props["runner"],
        changed_paths=changed,
        started_at=props.get("started_at", ""),
        results=sorted(results.values(), key=lambda r: r.test_id),
        content_hash=hashlib.sha256(raw).hexdigest(),
    )


def module_of_test(test_id: str) -> str:
    """``tests/billing/test_refund.py::test_x`` -> ``refund``; ``tests/test_cart.py::t`` -> ``cart``."""
    path = test_id.split("::", 1)[0]
    stem = path.rsplit("/", 1)[-1]
    if stem.endswith(".py"):
        stem = stem[:-3]
    if stem.startswith("test_"):
        stem = stem[5:]
    elif stem.endswith("_test"):
        stem = stem[:-5]
    return stem


def module_of_path(path: str) -> str:
    """``src/billing/refunds.py`` -> ``billing``; ``billing.py`` -> ``billing``."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return ""
    if parts[0] in ("src", "lib", "app", "pkg") and len(parts) > 1:
        parts = parts[1:]
    head = parts[0]
    return head[:-3] if head.endswith(".py") else head
