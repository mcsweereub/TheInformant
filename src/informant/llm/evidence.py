"""Findings and measures: whatever is particular to a company, in its own words.

The rest of the extraction fills fixed fields, so anything a company says that has no field
(an unusual pricing model, "covers" or "aircraft on lease" as its measure of size, a target it
has set itself) would be lost. These two lists are open: the model names the topic or measure
itself. In return each must carry a word-for-word quote, and code keeps it only if that quote
really is in the text and holds the figures claimed.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field

MAX_FINDINGS, MAX_MEASURES, MAX_UNCLEAR = 12, 20, 3
MIN_QUOTE_WORDS = 3

FINDINGS_GUIDE = f"""List up to {MAX_FINDINGS} findings: anything particular to this company that the other lists have no place for and that would interest someone studying it. Examples of the kind of thing, not a checklist: how it charges, what it depends on, what it says sets it apart, a target or promise with a date, a change of direction, an unusual structure or policy, a problem it admits, terms it has coined and what they mean. Name the topic yourself in one to four words. Give the finding in one sentence, why it matters in one short sentence, and a quote: up to 40 words copied exactly from the text that shows it, naming no individual. Leave out slogans, routine governance and claims any company could make: a few telling ones are better than a full list.
List up to {MAX_MEASURES} measures: figures the company gives about itself other than those in statutory accounts, whatever it calls them (for example customers, sites, orders, tonnes, uptime, homes, retention). Use the company's own name for each measure, copy the value exactly as written with its unit, give the period or date if stated, and a quote: the exact words around the figure."""

UNCLEAR_GUIDE = f"""List up to {MAX_UNCLEAR} things that are unclear: places where the text contradicts itself, or where an important point can be read in two ways, and someone who knows the company could settle it with a short answer. Write each as one plain question about the company, say why it matters in one short sentence, and give two to four likely answers as options if there are any. Don't ask about individual people, and don't ask what the text or the user's own answers already settle. An empty list is the usual answer."""


def at_most(n: int) -> BeforeValidator:
    return BeforeValidator(lambda v: v[:n] if isinstance(v, list) else v)


class ExtractedFinding(BaseModel):
    topic: str  # the model's own words
    finding: str
    why_it_matters: str = ""
    quote: str
    source_page: str = ""


class ExtractedMeasure(BaseModel):
    name: str  # what the company calls it
    value: str  # as written, with its unit
    period: str = ""
    quote: str
    source_page: str = ""


class ExtractedUnclear(BaseModel):
    question: str
    why: str = ""
    options: Annotated[list[str], at_most(4), Field(max_length=4)] = []


FindingList = Annotated[list[ExtractedFinding], at_most(MAX_FINDINGS), Field(max_length=MAX_FINDINGS)]
MeasureList = Annotated[list[ExtractedMeasure], at_most(MAX_MEASURES), Field(max_length=MAX_MEASURES)]
UnclearList = Annotated[list[ExtractedUnclear], at_most(MAX_UNCLEAR), Field(max_length=MAX_UNCLEAR)]


# --- checks ------------------------------------------------------------------------------

_WORDS = re.compile(r"[^\W_]+")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def words_of(text: str) -> str:
    """Just the words and digits, lower case, one space apart (and at each end), so quotes match
    whatever the line breaks, quotation marks and dashes."""
    return f" {' '.join(_WORDS.findall(text.lower()))} "


def quoted(quote: str, source_words: str) -> bool:
    """True if the quote is in the source word for word. Cuts marked "..." are allowed: each
    piece must be there."""
    pieces = [words_of(p) for p in re.split(r"\.{3,}|…|\[[^\]]*\]", quote)]
    pieces = [p for p in pieces if p.strip()]
    return (sum(len(p.split()) for p in pieces) >= MIN_QUOTE_WORDS
            and all(p in source_words for p in pieces))


def numbers_in(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}


def check_evidence(findings: list[ExtractedFinding], measures: list[ExtractedMeasure],
                   source_text: str, notes: list[str],
                   ) -> tuple[list[ExtractedFinding], list[ExtractedMeasure]]:
    """Keep what its quote proves: the quote is in the source; a finding uses no figure the
    source doesn't have; a measure's figure is inside its quote."""
    source_words = words_of(source_text)
    source_numbers = numbers_in(source_text)
    kept_findings, seen = [], set()
    for f in findings:
        key = words_of(f.finding)
        if (key.strip() and key not in seen and quoted(f.quote, source_words)
                and numbers_in(f"{f.finding} {f.why_it_matters}") <= source_numbers):
            seen.add(key)
            kept_findings.append(f)
    kept_measures, seen = [], set()
    for m in measures:
        key = words_of(f"{m.name} {m.value} {m.period}")
        figures = numbers_in(m.value)
        if (figures and m.name.strip() and key not in seen and quoted(m.quote, source_words)
                and figures <= numbers_in(m.quote)):
            seen.add(key)
            kept_measures.append(m)
    lost = len(findings) + len(measures) - len(kept_findings) - len(kept_measures)
    if lost:
        notes.append(f"dropped {lost} finding(s) or measure(s) whose quote isn't in the source text")
    return kept_findings, kept_measures
