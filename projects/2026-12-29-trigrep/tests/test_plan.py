import re

import pytest

from trigrep.index import doc_trigrams
from trigrep.parse import Unsupported, parse
from trigrep.plan import plan
from trigrep.query import ALL


def q(pattern, icase=False):
    return str(plan(pattern, icase).query)


def sound(pattern, text, icase=False):
    """If the regex matches text, the plan must accept text's trigrams."""
    rx = re.compile(pattern, re.MULTILINE | (re.IGNORECASE if icase else 0))
    tris = doc_trigrams(text)
    if rx.search(text):
        assert plan(pattern, icase).query.eval(tris.__contains__), (pattern, text, q(pattern, icase))


def test_literal_and_alternation():
    assert q("hello") == "('ell' & 'hel' & 'llo')"
    assert q("TODO|FIXME") == "(('fix' & 'ixm' & 'xme') | ('odo' & 'tod'))"


def test_alternation_inside_concatenation_crosses_boundaries():
    assert q("(foo|bar)baz") == "(('arb' & 'bar' & 'baz' & 'rba') | ('baz' & 'foo' & 'oba' & 'oob'))"


def test_case_folding():
    assert q("Deadline") == q("deadline") == q("(?i)DEADLINE") == q("DEADLINE", icase=True)


def test_scoped_flags():
    assert q("(?i:ABC)def") == q("abcdef")


def test_classes_small_and_large():
    assert q("ab[cd]") == "('abc' | 'abd')"
    assert q("ab[a-z]") == "ALL"  # 26 chars: treated as any char
    assert q("[^x]yz") == "ALL"


def test_repetition():
    assert q("x{3}yz") == "('xxx' & 'xxy' & 'xyz')"
    assert q("(abc)+") == "'abc'"
    assert q("ab(c)?d") == "('abd' | ('abc' & 'bcd'))"
    assert q("a*") == "ALL"
    assert q("x{0}abc") == "'abc'"


def test_empty_matching_and_unsupported_patterns_scan_everything():
    assert plan("x?y*").reason == "matches empty string"
    assert plan("x?y*").query == ALL
    p = plan("(?x) a b c")
    assert p.query == ALL and p.reason.startswith("unsupported")
    p = plan("(?(1)a|b)")
    assert p.query == ALL


def test_zero_width_and_backrefs_are_over_approximated():
    assert q(r"\bimport\b") == q("import")
    assert q(r"(?<=x)abc") == "'abc'"
    assert q(r"(abc)\1") == "'abc'"
    assert q(r"(?P<n>abc)(?P=n)") == "'abc'"


def test_escapes():
    assert q(r"\x41BC") == "'abc'"
    assert q(r"\101BC") == "'abc'"
    assert q(r"\N{LATIN SMALL LETTER A}bc") == "'abc'"
    assert q(r"a\.b") == "'a.b'"


def test_non_ascii_literal_under_ignorecase_is_any_char():
    assert q("(?i)straße") == "('str' & 'tra')"
    assert q("straße") == "('aße' & 'raß' & 'str' & 'tra')"


def test_literal_brace_is_not_a_quantifier():
    assert q("a{x}") == "('a{x' & '{x}')"
    assert q("ab{,}") == "('ab{' & 'b{,' & '{,}')"


@pytest.mark.parametrize(
    "pattern,text,icase",
    [
        ("ab?c", "xx ac yy", False),
        ("a(b|)c", "ac", False),
        ("is", "\u0131\u017f", True),
        ("IS", "\u0130S", True),
        ("kelvin", "\u212aelvin", True),
        ("(abc){2,}", "abcabcabc", False),
        ("[^a]bc", "zbc", False),
        ("x\\b..", "x  y", False),
        ("^ab$", "q\nab\nz", False),
        ("(a|bc)(de|f)", "af", False),
        ("(?i:sigma)", "SIGMA", False),
        ("Σ", "Σ", False),
        ("σ", "ΣΑΣ", True),
    ],
)
def test_tricky_cases_are_sound(pattern, text, icase):
    sound(pattern, text, icase)


def test_parser_rejects_conditionals():
    with pytest.raises(Unsupported):
        parse("(a)?(?(1)b|c)")
