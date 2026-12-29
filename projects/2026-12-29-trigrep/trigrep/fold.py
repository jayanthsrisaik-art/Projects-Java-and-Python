"""Character folding shared by the indexer and the query planner.

The index stores trigrams of ``fold(text)``.  ``fold`` is applied one
character at a time (a homomorphism), so if ``s`` is a substring of ``t`` then
``fold(s)`` is a substring of ``fold(t)``.  That property is what lets a
case-sensitive literal and a case-insensitive ASCII literal both be looked up
in the same index.

Python's ``re.IGNORECASE`` treats a few non-ASCII characters as equal to ASCII
letters even though ``str.lower`` does not map them there (measured over every
code point on CPython 3.13 and checked by ``tests/test_fold.py``):

* U+0130 LATIN CAPITAL LETTER I WITH DOT ABOVE  ~ ``i`` (its lower() is 2 chars)
* U+0131 LATIN SMALL LETTER DOTLESS I            ~ ``i``
* U+017F LATIN SMALL LETTER LONG S               ~ ``s``

They are folded explicitly, otherwise ``(?i)is`` would miss ``ıſ``.
"""

from __future__ import annotations

_EXTRA = {"\u0130": "i", "\u0131": "i", "\u017f": "s"}


def fold_char(c: str) -> str:
    extra = _EXTRA.get(c)
    if extra is not None:
        return extra
    low = c.lower()
    return low if len(low) == 1 else c


_ASCII_TABLE = {i: chr(i).lower() for i in range(65, 91)}


def fold(text: str) -> str:
    """Fold ``text`` character by character; the result has the same length."""
    if text.isascii():
        return text.translate(_ASCII_TABLE)
    return "".join(fold_char(c) for c in text)
