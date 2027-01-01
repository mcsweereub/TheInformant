"""The sentence in a company's accounts that names its ultimate parent or controlling party.

Rules only, no model: a name is taken only from the accounts' own stock wordings ("the
ultimate parent company is X", "X, a company incorporated in Japan, is the ultimate parent
company"), and only when it is clearly an organisation's name (it ends in a legal form, or
the sentence goes on to say where it is incorporated). Anything else gives nothing, and the
caller falls back to the registers. The same goes for two different names: none is chosen.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .parent_match import country_code, name_parts

# Raise when the rules change, so cached accounts are read again.
VERSION = 1


@dataclass
class Statement:
    name: str
    country: str | None  # two-letter code, only if the sentence says it
    kind: str  # "parent" or "controlling" (party)
    sentence: str

    def as_dict(self) -> dict:
        return asdict(self)


# --- words ---------------------------------------------------------------------------------

# Words an organisation's name may end in (dots and slashes removed, lower case).
_FORMS = frozenset((
    "inc incorporated corp corporation co company ltd limited plc llc lp llp ag se kgaa kg gmbh "
    "sa sas sarl spa srl nv bv ab as asa aps oy oyj kk pty sca pjsc psc bhd berhad foundation "
    "stiftung group holding holdings trust cooperative").split())
# Lower-case words that can sit inside a name.
_JOINERS = frozenset("of and & de del der den van von und du la le y e für fur the pour".split())
# Words that show the run of capitals has left the name (a heading, or the next sentence).
_NOT_NAME = frozenset("ultimate parent controlling party the copies this these it its".split())
_PEOPLE = re.compile(r"\b(Mr|Mrs|Ms|Miss|Dr|Sir|Dame|Lord|Lady)\b\.?|\bfamily\b", re.I)
_TOKEN = re.compile(r"\S+")

_ADJECTIVES = {
    "american": "US", "us": "US", "japanese": "JP", "german": "DE", "french": "FR", "dutch": "NL",
    "swiss": "CH", "swedish": "SE", "danish": "DK", "norwegian": "NO", "finnish": "FI",
    "italian": "IT", "spanish": "ES", "chinese": "CN", "korean": "KR", "indian": "IN",
    "canadian": "CA", "australian": "AU", "irish": "IE", "belgian": "BE", "austrian": "AT",
}


def _bare(word: str) -> str:
    return re.sub(r"[./]", "", word.strip(",;:()'\"’“”")).lower()


def _is_form(word: str) -> bool:
    return _bare(word) in _FORMS


def _capital(word: str) -> bool:
    if _bare(word) in ("plc", "bv", "nv"):  # written in lower case too
        return True
    start = word.lstrip("(\"'“‘")
    return bool(start) and (start[0].isupper() or start[0].isdigit())


def _sentence_end(word: str) -> bool:
    """"Limited." ends a sentence; "Co.", "S.A." and "J." on their own might not."""
    return word.endswith((".", ";", ":"))


def _name_forward(text: str) -> tuple[str, str]:
    """The name at the start of `text`, and what follows it."""
    words = list(_TOKEN.finditer(text))
    taken: list[str] = []
    end = 0
    for i, m in enumerate(words):
        word = m.group(0)
        after = words[i + 1].group(0) if i + 1 < len(words) else ""
        if _bare(word) in _NOT_NAME and taken:
            break
        if word.lower() in _JOINERS:
            # Not "X Limited and Y": after a legal form, "and" starts something else.
            if not taken or not _capital(after) and after.lower() not in _JOINERS \
                    or (word.lower() == "and" and _is_form(taken[-1])):
                if not (not taken and word.lower() == "the"):
                    break
            taken.append(word)
            end = m.end()
            continue
        if not _capital(word) or (taken and word.startswith("(") and "incorporated" in word.lower()):
            break
        taken.append(word)
        end = m.end() - word.endswith(",")  # the comma belongs to what follows
        if word.endswith(","):
            if not _is_form(after):  # "Co., Ltd" and "Mars, Incorporated" go on
                break
        elif _sentence_end(word) and not (_is_form(after) or after == "&" or len(_bare(word)) == 1):
            break
        elif word.endswith(")") and "(" not in word:
            break
    return _tidy(taken), text[end:]


def _name_backward(text: str) -> str:
    """The name at the end of `text`."""
    taken: list[str] = []
    for word in reversed(text.split()):
        if _bare(word) in _NOT_NAME - {"the"}:
            break
        if word.lower() in _JOINERS:
            if not taken:
                break
        elif not _capital(word):
            break
        elif taken and word.endswith(",") and not _is_form(taken[-1]):
            break
        elif taken and _sentence_end(word) and not (_is_form(word) and _is_form(taken[-1])) \
                and len(_bare(word)) != 1:
            break
        taken.append(word)
    return _tidy(taken[::-1])


def _tidy(words: list[str]) -> str:
    while words and (words[0].lower() in _JOINERS or words[0].isdigit()
                     or _bare(words[0]) in ("company", "undertaking", "entity")):
        words = words[1:]
    while words and words[-1].lower() in _JOINERS:
        words = words[:-1]
    name = " ".join(words).strip(" ,;:\"'“”‘")
    if name.endswith(")") and "(" not in name:
        name = name[:-1]
    if name.endswith(".") and not re.search(r"(\b\w\.\w|\b(Inc|Co|Ltd|Corp))\.$", name):
        name = name[:-1]
    return name


# --- countries -----------------------------------------------------------------------------

_PLACE = r"(?:the\s+)?(?P<place>[A-Z][A-Za-z' ]*(?:\s(?:of|and)\s(?:the\s)?[A-Z][A-Za-z']*)*)"
_REGISTERED = (r"(?:incorporated|registered|domiciled|established|organi[sz]ed|headquartered|based)"
               r"(?:\s+and\s+[a-z]+)?\s+(?:in|under\s+the\s+laws?\s+of)\s+")
_CLAUSE = (r"(?:which\s+(?:is\s+)?|(?:a|an)\s+(?:[A-Za-z]+\s+){0,4}?)?(?:which\s+is\s+)?")
# Straight after the name: ", a company incorporated in Japan", " (registered in France)".
_AFTER = re.compile(rf"^\s*[,(]?\s*{_CLAUSE}{_REGISTERED}{_PLACE}")
_LATER = re.compile(rf"^\s*\.?\s*(?:It|This\s+company|which)\s+is\s+{_REGISTERED}{_PLACE}")
_ADJECTIVE = re.compile(r"^\s*,\s*(?:a|an)\s+(?P<word>[A-Z][a-zA-Z]+)\s+(?:listed\s+)?(?:company|corporation)\b")
_BARE_PLACE = re.compile(rf"^\s*,\s*{_PLACE}\s*(?=[.;)]|$)")


def _country(after: str) -> tuple[str | None, bool]:
    """(country code, whether the text says where the name is incorporated at all)."""
    for pattern in (_AFTER, _LATER):
        if m := pattern.match(after):
            return country_code(m.group("place")), True
    if (m := _ADJECTIVE.match(after)) and (code := _ADJECTIVES.get(m.group("word").lower())):
        return code, True
    if m := _BARE_PLACE.match(after):
        code = country_code(m.group("place"))
        return code, code is not None
    return None, False


# --- the wordings --------------------------------------------------------------------------

_PARTY = r"(?:company|undertaking|entity|party|corporation|organi[sz]ation)"
_WHAT = (r"(?P<what>(?i:ultimate\s+(?:parent|holding|controlling))"
         rf"(?:\s+(?i:{_PARTY}))?"
         r"(?:\s*(?:,\s*)?(?i:and|&)\s+(?:(?i:the)\s+)?(?:(?i:ultimate)\s+)?(?i:parent|holding|controlling)?"
         rf"\s*(?i:{_PARTY}))?"
         r"(?:\s+(?i:of\s+(?:the\s+(?:company|group)|this\s+company|which)))?)")
_IS = (r"(?i:is|was|being|(?:is\s+)?(?:considered|regarded|deemed)(?:\s+by\s+the\s+directors)?"
       r"(?:\s+to\s+be|\s+as))")
# "the ultimate parent company [, incorporated in Japan,] is X", or "..., X,"
_FORWARD = re.compile(
    rf"{_WHAT}(?:\s*,\s*{_REGISTERED}{_PLACE}\s*,)?(?:\s+{_IS}\s+|\s*(?P<comma>[,:])\s+)")
# "X [, a company incorporated in Japan,] is the ultimate parent company" / "regard X as the ..."
_BACKWARD = re.compile(
    r"(?:\s*,\s*which)?(?:\s+(?i:is|as|being|to\s+be)|\s*,)\s+(?i:the|its)\s+(?:(?i:company'?’?s)\s+)?"
    + _WHAT
    # The phrase must end there: in "Middle Ltd, the ultimate parent of which is Top Inc"
    # (or "..., the ultimate parent being Top Inc") the parent is not Middle.
    + r"(?=\s*(?:[.;)(]|$|,?\s*and\b|of\s+(?!which\b|whom\b)|,\s*(?:which|with)\b))")
_TRAILING_CLAUSE = re.compile(
    rf"(?:\s*[,(]\s*(?:{_CLAUSE}{_REGISTERED}{_PLACE}|(?:a|an)\s+(?P<word>[A-Z][a-zA-Z]+)\s+"
    r"(?:listed\s+)?(?:company|corporation))\s*\)?)\s*,?\s*$")
_PAST = re.compile(r"\b(until|previous(ly)?|prior\s+to|formerly|ceased|before\s+that)\b", re.I)
_BREAK = re.compile(r"(?<=[a-z0-9)])[.]\s+(?=[A-Z])")


def _sentence(text: str, start: int, end: int) -> str:
    before = [m.end() for m in _BREAK.finditer(text, max(0, start - 300), start)]
    after = _BREAK.search(text, end)
    first = before[-1] if before else max(0, start - 200)
    last = after.start() + 1 if after and after.start() - end < 300 else end + 200
    return text[first:last].strip()


def _acceptable(name: str, says_where: bool, own: str) -> bool:
    words = name.split()
    if not words or len(words) > 12 or _PEOPLE.search(name):
        return False
    if name_parts(name)[0] in ("", own) or _bare(words[0]) in ("company", "group"):
        return False
    return (len(words) > 1 and _is_form(words[-1])) or says_where


def find_statements(text: str, company_name: str = "") -> list[Statement]:
    """Every sentence in `text` that names an ultimate parent or controlling party."""
    text = " ".join(text.split())
    own = name_parts(company_name)[0]
    found: list[Statement] = []

    def add(name: str, country: str | None, says_where: bool, what: str, start: int, end: int) -> None:
        sentence = _sentence(text, start, end)
        # Only the words up to the name matter: a later sentence may talk of the past.
        lead = text[max(0, start - 120):end]
        lead = _BREAK.split(lead)[-1]
        if _acceptable(name, says_where, own) and not _PAST.search(lead) \
                and not re.search(r"\bwhose\s+$", text[:start][-12:]):
            kind = "controlling" if what.lower().startswith("ultimate controlling") else "parent"
            found.append(Statement(name, country, kind, sentence))

    for m in _FORWARD.finditer(text):
        rest = text[m.end():m.end() + 400]
        name, after = _name_forward(rest)
        country, says_where = _country(after)
        if m.group("place"):
            country, says_where = country or country_code(m.group("place")), True
        add(name, country, says_where, m.group("what"), m.start(), m.end() + len(rest) - len(after))
    for m in _BACKWARD.finditer(text):
        before = text[max(0, m.start() - 300):m.start()]
        country, says_where = None, False
        if clause := _TRAILING_CLAUSE.search(before):
            place, word = clause.group("place"), clause.group("word")
            country = country_code(place) if place else _ADJECTIVES.get((word or "").lower())
            says_where = bool(place or country)
            before = before[:clause.start()]
        name = _name_backward(before.rstrip(" ,"))
        if not country:
            later, said = _country(text[m.end():m.end() + 200])
            country, says_where = later, says_where or said
        add(name, country, says_where, m.group("what"), m.start(), m.end())
    return found


def choose(statements: list[Statement]) -> tuple[Statement | None, list[str]]:
    """The one parent the statements name, or None and the different names they give.
    "Ultimate parent" sentences count before "controlling party" ones."""
    pool = [s for s in statements if s.kind == "parent"] or statements
    by_name: dict[str, list[Statement]] = {}
    for s in pool:
        by_name.setdefault(name_parts(s.name)[0], []).append(s)
    if len(by_name) != 1:
        return None, [group[0].name for group in by_name.values()]
    group = next(iter(by_name.values()))
    countries = {s.country for s in statements
                 if s.country and name_parts(s.name)[0] == name_parts(group[0].name)[0]}
    best = max(group, key=lambda s: (s.country is not None, len(s.name)))
    country = countries.pop() if len(countries) == 1 else None
    return Statement(best.name, country, best.kind, best.sentence), []
