"""Questions a lookup may put to the user when it can't settle something itself.

`research_company(ask=...)` calls `ask(question)` and waits for the answer: the value of one
of the options, the user's own words, or None (skipped, or nobody there), in which case the
lookup carries on with its best guess. With no `ask`, nothing is ever asked.

What is asked, at most a handful per lookup:
- which company was meant, when a name fits several on the register;
- the website, when it wasn't found or can't be confirmed;
- up to three things the company's own material leaves unclear (written by the model).

Answers are kept in the profile (`answers`), aren't asked again on a recheck, and are given to
the model as facts from the user. What the model asked and nobody answered is kept in
`open_questions`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .schema import UserAnswer, utcnow

MAX_ANSWER = 500


@dataclass
class Option:
    value: str
    label: str
    detail: str | None = None


@dataclass
class Question:
    id: str  # "company", "website" or "detail-..."
    text: str
    why: str | None = None  # why it's being asked, or what happens if it's skipped
    options: list[Option] = field(default_factory=list)
    free_text: bool = True  # may be answered in the user's own words
    placeholder: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


AskFn = Callable[[Question], str | None]


def put(ask: AskFn | None, question: Question) -> str | None:
    """Ask and tidy the answer. None if there's nobody to ask or it was skipped."""
    if ask is None:
        return None
    answer = " ".join((ask(question) or "").split())[:MAX_ANSWER]
    if not answer:
        return None
    by_label = {o.label.lower(): o.value for o in question.options}
    value = by_label.get(answer.lower(), answer)
    if not question.free_text and value not in {o.value for o in question.options}:
        return None
    return value


def shown(question: Question, answer: str) -> str:
    """The answer as the user saw it (an option's label rather than its value)."""
    return next((o.label for o in question.options if o.value == answer), answer)


def record(question: Question, answer: str) -> UserAnswer:
    return UserAnswer(id=question.id, question=question.text, answer=shown(question, answer),
                      answered_at=utcnow())


def detail_id(text: str) -> str:
    return "detail-" + "-".join(re.findall(r"[a-z0-9]+", text.lower()))[:80]


def merge_answers(old: list[UserAnswer], new: list[UserAnswer]) -> list[UserAnswer]:
    """One answer per question, the newest winning."""
    by_id = {a.id: a for a in old}
    by_id.update({a.id: a for a in new})
    return list(by_id.values())
