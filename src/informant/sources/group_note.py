"""The passages of an iXBRL accounts document about who draws up the group accounts.

UK law makes a subsidiary's notes name the parent of the smallest and of the largest group
for which group accounts including it are drawn up. They are untagged running text.
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup
from bs4.element import PreformattedString

# Raise when PATTERN or the passages change, so cached accounts are read again.
VERSION = 2
# Also how the scanned-accounts reader finds the page with this note.
PATTERN = re.compile(
    # Not the impairment policy's "smallest identifiable group of assets".
    r"\b(smallest|largest)\b(?!\s+identifiable)[^.]{0,60}?\b(group|undertakings?)\b|"
    r"\b(group|consolidated)\s+(financial\s+statements|accounts)\b[^.]{0,120}?"
    r"\b(drawn\s+up|obtained|available|include[sd]?)\b|"
    r"\b(included|consolidated)\s+(with)?in\s+the\s+(group|consolidated)\s+"
    r"(financial\s+statements|accounts)\b|"
    # "consolidated into the financial statements of X", with no "group" before them.
    r"\b(included|consolidated)\s+((with)?in|into)\s+the\s+(financial\s+statements|accounts)\s+of\b|"
    r"\bparent\b[^.]{0,80}?\bprepare[sd]\s+(the\s+)?(consolidated|group)\s+"
    r"(financial\s+statements|accounts)\b", re.I)
_SMALLEST_LARGEST = re.compile(r"\b(smallest|largest)\b", re.I)
# Room around a match for the parent's name before it and the addresses after it.
BEFORE, AFTER = 600, 1200
MAX_CHARS = 8_000
_BLOCKS = ("p", "div", "tr", "li", "br", "table", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6")


def _readable_text(document: str) -> str:
    """The visible text, a line per block. Inline tags add nothing, so a name split
    across spans (common in iXBRL) stays whole."""
    soup = BeautifulSoup(document, "html.parser")
    for tag in soup.find_all(["head", "script", "style", "ix:header"]):
        tag.extract()
    for tag in soup.find_all(_BLOCKS):
        tag.insert_before("\n")
        tag.append("\n")
    text = "".join(s for s in soup.find_all(string=True) if not isinstance(s, PreformattedString))
    text = re.sub(r"[^\S\n]+", " ", text)
    return re.sub(r" ?\n[ \n]*", "\n", text).strip()


def group_note(document: str | bytes) -> str | None:
    """The passages about group accounts, in document order, or None if there are none."""
    if isinstance(document, bytes):
        document = document.decode("utf-8", errors="replace")
    text = _readable_text(document)
    # Match across line breaks: converted documents break lines mid-sentence.
    spans: list[list[int]] = []
    for m in PATTERN.finditer(text.replace("\n", " ")):
        start, end = max(0, m.start() - BEFORE), min(len(text), m.end() + AFTER)
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    if not spans:
        return None
    # If too long, keep passages saying "smallest" or "largest" first, then the later ones.
    ranked = sorted(spans, key=lambda s: (bool(_SMALLEST_LARGEST.search(text, *s)), s[0]),
                    reverse=True)
    kept, room = [], MAX_CHARS
    for start, end in ranked:
        if room <= 0:
            break
        kept.append((start, min(end, start + room)))
        room -= end - start
    return "\n\n[...]\n\n".join(text[a:b] for a, b in sorted(kept))
