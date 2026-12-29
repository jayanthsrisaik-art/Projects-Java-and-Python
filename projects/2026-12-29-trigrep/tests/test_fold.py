import re

from trigrep.fold import fold, fold_char


def test_fold_preserves_length_and_is_per_character():
    s = "İstanbul ſtraße KELVIN \u212a Σίσυφος ΣΑΣ"
    assert len(fold(s)) == len(s)
    assert fold(s) == "".join(fold_char(c) for c in s)
    assert fold("HeLLo") == "hello"


def test_every_char_equal_to_ascii_under_ignorecase_folds_like_it():
    # Python's IGNORECASE matches some non-ASCII characters against ASCII
    # characters (Kelvin sign, long s, dotted/dotless i).  The index folds text
    # and a case-insensitive ASCII literal must find all of them.
    any_ascii = re.compile(r"(?i)[\x00-\x7f]")
    checked = 0
    for cp in range(0x110000):
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        if not any_ascii.fullmatch(c):
            continue
        for a in map(chr, range(128)):
            if re.fullmatch("(?i)" + re.escape(a), c):
                assert fold_char(c) == fold_char(a), (hex(cp), a)
                checked += 1
    assert checked >= 128 + 26  # every ASCII char plus its other case at least
