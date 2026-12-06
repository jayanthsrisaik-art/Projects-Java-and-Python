"""Group reposts of the same job into one cluster.

Blocking key: (normalised company, location). Inside a block two postings are the same job
when their normalised titles match exactly (seniority included, so "Senior X" != "X") and
their descriptions share enough word 3-gram shingles once board boilerplate is removed
(containment = overlap / smaller set, so a truncated aggregator copy still matches).
Clusters are the connected components (union-find).
"""

from __future__ import annotations

import re
from collections import defaultdict

_ABBREV = [
    (r"\bsr\b\.?", "senior"),
    (r"\bjr\b\.?", "junior"),
    (r"\beng\b\.?", "engineer"),
    (r"\bmgr\b\.?", "manager"),
    (r"\bdev\b", "developer"),
]
_TITLE_NOISE = re.compile(r"\(m/w/d\)|\(f/m/d\)|\(h/f\)|[-|]\s*(remote|hybrid|on-?site)\b.*$")
_COMPANY_SUFFIX = re.compile(r"\b(inc|labs?|ltd|llc|gmbh|bv|sas|corp|pty|pvt|group|technologies)\b\.?")
# lines a job board adds around the employer's text
BOILERPLATE = [
    "posted via jobboard a.", "easy apply in one click.", "featured listing.",
    "report this job if it looks wrong.", "new!", "similar jobs are shown below.",
    "apply on our careers site.",
]


def norm_title(title: str) -> str:
    t = title.lower().strip()
    t = _TITLE_NOISE.sub(" ", t)
    for pat, rep in _ABBREV:
        t = re.sub(pat, rep, t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_company(name: str) -> str:
    t = name.lower()
    t = _COMPANY_SUFFIX.sub(" ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def strip_boilerplate(desc: str) -> str:
    t = desc.lower()
    for b in BOILERPLATE:
        t = t.replace(b, " ")
    t = t.replace("...", " ").replace("\u2026", " ")  # truncation marker of aggregator copies
    return re.sub(r"\s+", " ", t).strip()


def shingles(text: str, k: int = 3) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9/+#.]+", strip_boilerplate(text))
    return {tuple(words[i : i + k]) for i in range(max(len(words) - k + 1, 1))}


def jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def containment(a: set, b: set) -> float:
    """Share of the smaller shingle set found in the larger one; robust to truncated reposts."""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


class _UF:
    def __init__(self, items):
        self.p = {i: i for i in items}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def cluster_postings(postings: list[dict], threshold: float = 0.8, measure: str = "containment",
                     margin: float | None = 0.1) -> dict[str, str]:
    """Return posting_id -> cluster_id (the smallest posting_id in the cluster).

    With `margin`, a posting only links to the candidates whose similarity is within `margin`
    of its best match. A short truncated copy can clear the threshold against a sibling job
    (same opening sentence, different team); linking it to everything above the threshold
    would chain the two jobs together through it. `margin=None` links every pair above the
    threshold (plain single-linkage)."""
    blocks: dict[tuple, list[dict]] = defaultdict(list)
    for p in postings:
        blocks[(norm_company(p["company"]), p["location"].lower())].append(p)
    uf = _UF([p["posting_id"] for p in postings])
    sim = containment if measure == "containment" else jaccard
    for members in blocks.values():
        by_title: dict[str, list[dict]] = defaultdict(list)
        for p in members:
            by_title[norm_title(p["title"])].append(p)
        for group in by_title.values():
            sh = [shingles(p["description"]) for p in group]
            n = len(group)
            scores = [[sim(sh[i], sh[j]) if i != j else -1.0 for j in range(n)] for i in range(n)]
            for i in range(n):
                cands = [j for j in range(n) if scores[i][j] >= threshold]
                if not cands:
                    continue
                if margin is not None:
                    best = max(scores[i][j] for j in cands)
                    cands = [j for j in cands if scores[i][j] >= best - margin]
                for j in cands:
                    uf.union(group[i]["posting_id"], group[j]["posting_id"])
    return {pid: uf.find(pid) for pid in uf.p}


def exact_key_clusters(postings: list[dict]) -> dict[str, str]:
    """Baseline: same raw (company, title, location) string => same job."""
    first: dict[tuple, str] = {}
    out = {}
    for p in sorted(postings, key=lambda p: p["posting_id"]):
        key = (p["company"], p["title"], p["location"])
        first.setdefault(key, p["posting_id"])
        out[p["posting_id"]] = first[key]
    return out


def pairwise_scores(pred: dict[str, str], true: dict[str, str]) -> dict:
    """Pairwise precision / recall over all same-cluster pairs."""
    def pairs(assign):
        groups = defaultdict(list)
        for pid, c in assign.items():
            groups[c].append(pid)
        out = set()
        for g in groups.values():
            g = sorted(g)
            out.update((g[i], g[j]) for i in range(len(g)) for j in range(i + 1, len(g)))
        return out

    pp, tp = pairs(pred), pairs(true)
    hit = len(pp & tp)
    prec = hit / len(pp) if pp else 1.0
    rec = hit / len(tp) if tp else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4),
            "pred_clusters": len(set(pred.values())), "true_clusters": len(set(true.values()))}
