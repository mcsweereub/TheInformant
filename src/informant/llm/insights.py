"""Insights on a saved profile, written by the LLM on request (never during a lookup).

The model sees a compact brief built from the profile (facts only, no free page text) and
answers with a short summary, a handful of insights tied to a topic, and questions worth
checking next. Answers are checked before they are kept:
- organisation facts only: an insight or question naming an individual (an officer or a
  person with significant control) is dropped;
- figures must come from the brief, or be worked out from it in a calculation the model shows
  and code repeats: any other number of three or more digits is treated as made up, and that
  insight is dropped.
"""

from __future__ import annotations

import ast
import operator
import re
from collections.abc import Callable
from typing import Annotated, Any, get_args

from pydantic import BaseModel, BeforeValidator, Field

from ..schema import CompanyProfile, Insight, Insights, InsightTopic, utcnow
from .backends.base import CompleteFn
from .evidence import at_most

MAX_INSIGHTS = 10
MAX_QUESTIONS = 5
MAX_CALCULATIONS = 20
MAX_LIST = 20  # items per list in the brief

INSIGHTS_SYSTEM_PROMPT = """You are an analyst writing insights for a personal research database about UK companies. You reply with JSON only.

You are given a brief of facts about one company, gathered from public records and its website. Write:
summary: two or three plain sentences on what the company is and the most important things the facts show.
insights: up to 10 observations a reader would not get from skimming the facts: trends in the accounts, how ownership and group links fit together, risks, concentration, public-sector or political exposure, what the property, hiring or contracts suggest, and gaps or doubts in the data. Look hardest at what is particular to this company: its own findings and measures, in its own words, set against the accounts and the public records (for example a claim of growth beside falling turnover, or its own measure of size per employee). Each has a topic (overview, financials, ownership, relationships, risk, market, public_records, distinctive for what sets this company apart, or data_quality), a short title, a detail of one to three sentences, and a tone (positive, neutral or concern).
questions: up to 5 specific things worth checking next.
calculations: every figure you worked out yourself (a difference, total, ratio or percentage) and used above, one per line as plain arithmetic using figures from the brief in full, for example "28,026 + 3,889 + 853 = 32,768" or "(2,148,700,000 - 2,014,400,000) / 2,014,400,000 * 100 = 6.7". Each is checked, and an insight with a figure that isn't in the brief or shown here is thrown away.

Rules:
- Use only the facts in the brief. If something is not in the brief, do not state it. Say when data is missing rather than guessing.
- Quote figures exactly as they appear in the brief, or as worked out in calculations.
- "What the user says" is first-hand knowledge: prefer it when a source disagrees, and say that they disagree.
- The company's own claims are claims: write "it says" unless a public record confirms them.
- Never name an individual person (no directors, officers, shareholders or politicians by name). Refer to roles instead ("a director", "the majority shareholder").
- Be concrete and brief. No generic advice."""


def _known_topic(value: Any) -> Any:
    """A topic the model made up is still an insight: file it under "distinctive"."""
    if isinstance(value, str):
        v = value.strip().lower().replace(" ", "_")
        return v if v in get_args(InsightTopic) else "distinctive"
    return value


class DraftInsight(BaseModel):
    topic: Annotated[InsightTopic, BeforeValidator(_known_topic)]
    title: str
    detail: str
    tone: str = "neutral"


class InsightsDraft(BaseModel):
    summary: str
    insights: Annotated[list[DraftInsight], at_most(MAX_INSIGHTS), Field(max_length=MAX_INSIGHTS)]
    calculations: Annotated[list[str], at_most(MAX_CALCULATIONS), Field(max_length=MAX_CALCULATIONS)] = []
    questions: Annotated[list[str], at_most(MAX_QUESTIONS), Field(max_length=MAX_QUESTIONS)] = []


# --- the brief ------------------------------------------------------------------------------

def _money(v: float | None) -> str | None:
    return None if v is None else f"GBP {v:,.0f}"


def _line(label: str, value: Any) -> str | None:
    if value in (None, "", [], {}):
        return None
    if isinstance(value, list):
        value = "; ".join(str(x) for x in value[:MAX_LIST])
    return f"{label}: {value}"


MAX_YEARS = 11  # ten filings, each with its year before

CHARITY_NOTE = ("This is a charity: charity_income is everything it received, donations and "
                "grants included, not turnover; charity_net_income is income less "
                "expenditure, not profit.")
SECTOR_NOTES = {
    "bank": "This is a bank: it has no turnover. total_income is after interest paid; net_assets "
            "is total equity. Profit is statutory, before tax.",
    "insurer": "This is an insurer: it has no turnover. insurance_revenue and gross_written_premiums "
               "are different measures: never compare one with the other or treat them as one trend. "
               "net_assets is total equity. Profit is statutory, before tax.",
}


def build_brief(p: CompanyProfile) -> str:
    """Facts from the profile as short labelled lines. Individuals appear only as roles."""
    ident, fin = p.identity, p.financials
    out: list[str | None] = [
        "== Company",
        _line("Name", ident.name), _line("Number", ident.company_number), _line("Status", ident.status),
        _line("Type", ident.company_type), _line("Incorporated", ident.incorporated_on),
        _line("Previous names", [n.name for n in ident.previous_names]),
        _line("Description", ident.description), _line("Wikipedia", p.wikipedia.summary or p.wikipedia.description),
        _line("Principal activities", fin.principal_activities),
        _line("Sectors", p.classification.sectors),
        _line("SIC codes", [f"{s.code} {s.description or ''}".strip() for s in p.classification.sic_codes]),
        _line("Business model", p.website.business_model), _line("Target markets", p.website.target_markets),
        _line("Products", [f"{x.name}: {x.description}" if x.description else x.name for x in p.products]),
        _line("Key facts", [k.text for k in p.key_facts]),
        _line("Milestones", [f"{m.year} {m.event}" for m in p.history]),
    ]
    if p.findings or p.measures:
        out.append("== In its own words")
        out += [f"- {f.topic}: {f.text}" + (f" ({f.why_it_matters})" if f.why_it_matters else "")
                for f in p.findings]
        out += [f"- its measure \"{m.name}\": {m.value}" + (f" ({m.period})" if m.period else "")
                for m in p.measures]
    if p.answers:
        out.append("== What the user says")
        out += [f"- {a.question} {a.answer}" for a in p.answers]
    if p.open_questions:
        out.append(_line("Unclear in its sources", [q.question for q in p.open_questions]))
    if fin.periods:
        out.append("== Accounts (newest first)")
        if any(per.unverified for per in fin.periods[:MAX_YEARS]):
            out.append("Figures marked (unverified) may be misread from a PDF: draw no conclusion from them.")
        if p.sector:
            out.append(SECTOR_NOTES[p.sector])
        if p.charity:
            out.append(CHARITY_NOTE)
        # net_assets is total equity; for a bank or insurer "turnover" and "cash" are always empty.
        names = ("turnover", "charity_income", "charity_net_income", "total_income", "insurance_revenue", "gross_written_premiums",
                 "profit_before_tax" if p.sector else "profit_loss", "net_assets",
                 "customer_deposits", "cash", "total_assets")
        for per in fin.periods[:MAX_YEARS]:
            doubt = {k: " (unverified)" for k in per.unverified}
            summed = {k: " (calculated)" for k in per.calculated}
            figs = [f"{k} {_money(getattr(per, k))}{summed.get(k, '')}{doubt.get(k, '')}"
                    for k in names
                    if getattr(per, k) is not None]
            if per.employees is not None:
                figs.append(f"employees {per.employees}{doubt.get('employees', '')}")
            out.append(f"Year to {per.period_end}: " + ", ".join(figs))
    comp = p.filings.compliance
    out += [_line("Accounts type", comp.last_accounts_type), _line("Accounts overdue", comp.accounts_overdue or None),
            _line("Auditor", fin.auditor)]
    if p.charges.total:
        out.append(f"Charges: {p.charges.total} total, {p.charges.outstanding} outstanding; lenders: "
                   + "; ".join(sorted({lender for c in p.charges.items for lender in c.lenders})[:MAX_LIST]))
    if p.capital.events:
        out.append(_line("Share capital events", [f"{e.event_date or e.filed_on} {e.kind}" for e in p.capital.events]))
    out.append("== Ownership and group")
    out.append(_line("Parent chain (direct owner first)", [
        f"{x.name} ({x.country_registered or ('country not stated' if x.uk_trail_ends else 'UK')})"
        + (" - the UK register trail ends here; who owns it is not known from the register"
           if x.uk_trail_ends else "")
        for x in p.ownership.parents]))
    for label, g in (("Smallest group accounts drawn up by", fin.smallest_group_parent),
                     ("Largest group accounts drawn up by", fin.largest_group_parent)):
        if g:
            out.append(_line(label, g.name + (f" ({g.registered_office})" if g.registered_office else "")))
    corporate = [s.name for s in p.people.significant_control if not s.ceased_on and "corporate" in (s.kind or "")]
    individuals = sum(1 for s in p.people.significant_control if not s.ceased_on and "individual" in (s.kind or ""))
    out += [_line("Corporate owners", corporate),
            _line("Individuals with significant control (current)", individuals or None),
            _line("Officers (current)", sum(1 for o in p.people.officers if not o.resigned_on) or None),
            _line("Companies sharing officers", [f"{c.name} ({c.status or '?'}, {len(c.shared_officers)} shared)"
                                                 for c in p.related_companies.companies]),
            _line("Ultimate parent", f"{p.ultimate_parent.name} ({p.ultimate_parent.country or 'country not stated'}, "
                  f"from {p.ultimate_parent.found_in})" if p.ultimate_parent.name else None),
            _line("LEI parent", p.lei.ultimate_parent.name if p.lei.ultimate_parent else None),
            _line("LEI subsidiaries", p.lei.subsidiaries_total or None),
            _line("Funding rounds", [f"{r.year} {r.round} {r.amount or ''}".strip() for r in p.funding.rounds]),
            _line("Customers named", [c.name for c in p.customers])]
    out.append("== Public records")
    pc, pd, pr = p.public_contracts, p.political_donations, p.property
    out += [_line("Public contracts", f"{pc.found} awards; top buyers: " + "; ".join(list(pc.top_buyers)[:5]) if pc.found else None),
            _line("Political donations", f"{pd.found} totalling {_money(pd.total_value)}; recipients: "
                  + "; ".join(r for r in pd.by_recipient if not _is_person_recipient(p, r))[:400] if pd.found else None),
            _line("Property titles", f"{pr.found} ({pr.freehold} freehold, {pr.leasehold} leasehold), regions: "
                  + "; ".join(list(pr.regions)[:5]) if pr.found else None),
            _line("Open job roles", p.hiring.total or None),
            _line("Email provider", p.domain.email_provider)]
    news = [n for n in p.news.items if n.relevant is not False]
    if news:
        out.append(_line("Recent headlines", [f"{(n.published_at or '')!s:.10} {n.title}" for n in news]))
    if p.risk.flags:
        out.append(_line("Risk flags", [f"{f.severity}: {f.message}" for f in p.risk.flags]))
    gaps = [n for n in p.website.notes if re.search(r"fail|error|timed out", n, re.I)]
    out.append(_line("Data gaps", gaps))
    return "\n".join(x for x in out if x)


def _is_person_recipient(p: CompanyProfile, recipient: str) -> bool:
    return any(d.to_individual and d.recipient == recipient for d in p.political_donations.items)


# --- checks -----------------------------------------------------------------------------------

def individual_names(p: CompanyProfile) -> list[tuple[str, str]]:
    """(forename, surname) of every individual in the profile, lower case."""
    names: list[tuple[str, str]] = []
    people = [o.name for o in p.people.officers]
    people += [s.name for s in p.people.significant_control if "individual" in (s.kind or "")]
    people += [d.recipient for d in p.political_donations.items if d.to_individual]
    for raw in people:
        if "," in raw:  # register order: "SURNAME, Forenames"
            surname, forenames = raw.split(",", 1)
        else:
            parts = raw.split()
            if len(parts) < 2:
                continue
            forenames, surname = " ".join(parts[:-1]), parts[-1]
        fore = [w for w in re.findall(r"[a-z]+", forenames.lower()) if w not in {"mr", "mrs", "ms", "miss", "dr", "sir"}]
        sur = re.findall(r"[a-z]+", surname.lower())
        if fore and sur:
            names.append((fore[0], sur[-1]))
    return names


def names_individual(text: str, names: list[tuple[str, str]]) -> bool:
    words = set(re.findall(r"[a-z]+", text.lower()))
    return any(f in words and s in words for f, s in names)


def person_checker(p: CompanyProfile) -> Callable[[str], bool]:
    """Whether a text names an individual on the register. The company's own names are taken
    out first: "Jane Baker Bakeries" is not a mention of its director Jane Baker. Where the
    name is nothing but a person's ("Jane Baker Limited"), only the full form with "Limited"
    is taken out."""
    names = individual_names(p)

    def flatten(text: str) -> str:
        flat = f" {' '.join(re.findall(r'[a-z]+', text.lower()))} "
        return flat.replace(" limited ", " ltd ")

    own = []
    for name in [p.identity.name, *(n.name for n in p.identity.previous_names)]:
        full = flatten(name)
        words = full.split()
        while words and words[-1] in {"ltd", "plc", "llp"}:
            words.pop()
        if not words:
            continue
        bare = " ".join(words)
        persons_name = len(words) == 2 and names_individual(bare, names)
        own.append(full if persons_name else f" {bare} ")

    def check(text: str) -> bool:
        flat = flatten(text)
        for phrase in own:
            flat = flat.replace(phrase, " ")
        return names_individual(flat, names)

    return check


_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _worked_out(calculation: str, brief_figures: set[float]) -> str | None:
    """The digits of a calculation's result, if its figures are all from the brief (or 100, for
    a percentage) and the arithmetic is right to within rounding. Otherwise None."""
    left, _, right = calculation.replace("×", "*").replace("÷", "/").replace("−", "-").partition("=")
    left, right = (re.sub(r"[£$€%,]|GBP", "", side).strip() for side in (left, right))
    result = re.match(r"-?\d+(?:\.\d+)?", right)
    if not result or len(left) > 200 or "**" in left or not re.fullmatch(r"[\d\s.()+*/-]+", left):
        return None

    def value(node: ast.AST) -> float:
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](value(node.left), value(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.Constant) and (node.value in brief_figures or node.value == 100):
            return float(node.value)
        raise ValueError

    try:
        got = value(ast.parse(left, mode="eval").body)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError):
        return None
    stated = float(result.group(0))
    if abs(abs(got) - abs(stated)) > max(0.06, abs(got) * 0.005):
        return None
    return result.group(0).lstrip("-").split(".")[0]


def _ungrounded_number(text: str, brief_digits: set[str]) -> str | None:
    for raw in re.findall(r"\d[\d,]*\d", text):
        digits = raw.replace(",", "")
        if len(digits) >= 3 and digits not in brief_digits:
            return raw
    return None


def write_insights(profile: CompanyProfile, complete: CompleteFn) -> Insights:
    """One LLM call. Failures and dropped answers are recorded in Insights.notes."""
    brief = build_brief(profile)
    result = Insights(generated_at=utcnow(), based_on=profile.generated_at)
    user = (f"Brief for {profile.identity.name}:\n\n{brief}\n\n=== END OF BRIEF\n\n"
            "Now write the summary, insights and questions as JSON.")
    c = complete(INSIGHTS_SYSTEM_PROMPT, user, InsightsDraft)
    result.model = c.model
    if c.data is None:
        result.notes.append(f"insights not written: {c.notes[-1] if c.notes else 'no result'}")
        return result
    result.notes += c.notes  # e.g. answered by another route than the one chosen
    names = individual_names(profile)
    brief_digits = {d.replace(",", "") for d in re.findall(r"\d[\d,]*", brief)}

    def keep(text: str, what: str) -> bool:
        if names_individual(text, names):
            result.notes.append(f"dropped {what} naming an individual")
            return False
        if (n := _ungrounded_number(text, brief_digits)) is not None:
            result.notes.append(f"dropped {what} with a figure not in the data ({n})")
            return False
        return True

    draft: InsightsDraft = c.data
    figures = {float(d.replace(",", "")) for d in re.findall(r"\d[\d,]*(?:\.\d+)?", brief)}
    brief_digits |= {d for d in (_worked_out(x, figures) for x in draft.calculations) if d}
    if keep(draft.summary, "the summary"):
        result.summary = draft.summary.strip()
    for d in draft.insights:
        if keep(f"{d.title} {d.detail}", f"insight '{d.title}'"):
            tone = d.tone if d.tone in ("positive", "neutral", "concern") else "neutral"
            result.items.append(Insight(topic=d.topic, title=d.title.strip(), detail=d.detail.strip(), tone=tone))
    result.questions = [q.strip() for q in draft.questions if q.strip() and keep(q, "a question")]
    return result
