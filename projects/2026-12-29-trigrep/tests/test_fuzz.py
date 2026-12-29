"""Differential fuzzing: the trigram plan must never reject a document that
``re`` matches.  Random patterns cover literals, classes, alternation,
repetition, groups, anchors, escapes and case folding; documents use a tiny
alphabet (plus the special Unicode case-folding characters) so matches are
frequent."""

import random
import re

from trigrep.index import doc_trigrams
from trigrep.plan import plan

ALPHA = "abcAB"
DOC_ALPHA = "abcAB\n \u0131\u017f\u0130\u212a"


def rand_pattern(rng: random.Random, depth: int = 0) -> str:
    r = rng.random()
    if depth > 3 or r < 0.35:
        return rng.choice(
            list(ALPHA) + ["[ab]", "[^a]", ".", r"\w", r"\s", "[a-c]", r"\x61", "k", "s", "i"]
        )
    if r < 0.6:
        return "".join(rand_pattern(rng, depth + 1) for _ in range(rng.randint(2, 4)))
    if r < 0.72:
        return "(" + "|".join(rand_pattern(rng, depth + 1) for _ in range(rng.randint(2, 3))) + ")"
    if r < 0.88:
        inner = rand_pattern(rng, depth + 1)
        q = rng.choice(["*", "+", "?", "{2}", "{1,3}", "{2,}", "{0,2}", "+?", "*+"])
        return "(?:" + inner + ")" + q
    if r < 0.94:
        return rng.choice(["^", "$", r"\b", "(?=a)", "(?<!b)"]) + rand_pattern(rng, depth + 1)
    return "(?i:" + rand_pattern(rng, depth + 1) + ")"


def rand_doc(rng: random.Random) -> str:
    return "".join(rng.choice(DOC_ALPHA) for _ in range(rng.randint(0, 24)))


def test_plan_is_sound_on_random_patterns():
    rng = random.Random(20261229)
    docs = [rand_doc(rng) for _ in range(60)]
    tri_sets = [doc_trigrams(d) for d in docs]
    pairs = matches = rejected = 0
    for _ in range(1500):
        pattern = rand_pattern(rng)
        icase = rng.random() < 0.3
        rx = re.compile(pattern, re.MULTILINE | (re.IGNORECASE if icase else 0))
        query = plan(pattern, icase).query
        for doc, tris in zip(docs, tri_sets):
            pairs += 1
            accepted = query.eval(tris.__contains__)
            if rx.search(doc):
                matches += 1
                assert accepted, (pattern, icase, doc, str(query))
            elif not accepted:
                rejected += 1
    # The test is only meaningful if both outcomes actually happen often.
    assert matches > 5000 and rejected > 5000, (pairs, matches, rejected)
