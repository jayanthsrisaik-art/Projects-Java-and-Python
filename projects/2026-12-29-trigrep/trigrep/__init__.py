"""trigrep: regex search over a trigram index that is never wrong.

The index only narrows the candidate set; every candidate is verified with
Python's ``re``.  The analyzer is built to be *sound*: any document the regex
matches satisfies the trigram query, so filtering never drops a real match.
"""

__version__ = "0.1.0"
