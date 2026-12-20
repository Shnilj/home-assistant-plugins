"""Comparing receipt lines, product names and shopping-list entries.

Receipt lines are shouted and shortened ("HALFV. MELK 1L"); list entries are
whatever someone typed ("melk"). Both are reduced to lower-case word stems
without sizes or numbers, and two words match when they are equal or one is a
prefix of the other of at least three letters ("halfv" ~ "halfvolle").
"""

from __future__ import annotations

import re
import unicodedata

_UNIT = r"(?:g|gr|kg|l|ml|cl|dl|st|stuks?|x|pk|pak|pcs|%)"
_SIZE = re.compile(r"\b\d+(?:[.,]\d+)?\s*" + _UNIT + r"?\b|\b\d+x\d+\w*\b", re.I)
_NON_WORD = re.compile(r"[^a-z0-9 ]+")
_STOP = {"de", "het", "een", "en", "met", "van", "bio", "lidl", "x"}


def key(raw):
    """The key an alias is stored under: the receipt text as printed, tidied."""
    return " ".join(str(raw or "").upper().split())


def words(text):
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    text = _SIZE.sub(" ", text.lower())
    text = _NON_WORD.sub(" ", text)
    return [w for w in text.split() if w not in _STOP and not w.isdigit()]


def _same(a, b):
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 3 and long_.startswith(short)


def score(raw, name):
    """0..1: how well the words of ``raw`` and ``name`` pair up."""
    left, right = words(raw), words(name)
    if not left or not right:
        return 0.0
    used = set()
    hits = 0
    for word in left:
        for i, other in enumerate(right):
            if i not in used and _same(word, other):
                used.add(i)
                hits += 1
                break
    return hits / max(len(left), len(right))


def best(raw, names):
    """(name, score) of the best of ``names`` for ``raw``, or (None, 0)."""
    top, top_score = None, 0.0
    for name in names:
        s = score(raw, name)
        if s > top_score:
            top, top_score = name, s
    return top, top_score


def list_entry_covers(entry, product_name):
    """Does the list entry ``entry`` ask for ``product_name``?

    Every word of the entry must find a word in the product: "melk" and
    "platte kaas" are covered by "Halfvolle melk" and "Magere platte kaas";
    "havermelk" is not covered by "Halfvolle melk".
    """
    asked, got = words(entry), words(product_name)
    if not asked or not got:
        return False
    return all(any(_same(a, g) for g in got) for a in asked)


def tidy_name(raw):
    """A readable product name from a receipt line, when nothing better exists."""
    text = _SIZE.sub(" ", str(raw or ""))
    text = " ".join(text.replace(".", ". ").split()).strip(" .-")
    return text[:1].upper() + text[1:].lower() if text else str(raw or "").strip()
