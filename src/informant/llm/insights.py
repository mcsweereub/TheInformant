"""Insights on a saved profile, written by the LLM on request (never during a lookup).

The model sees a compact brief built from the profile (facts only, no free page text) and
answers with a short summary, a handful of insights tied to a topic, and questions worth
checking next. Answers are checked before they are kept:
- organisation facts only: an insight or question naming an individual (an officer or a
  person with significant control) is dropped;
- figures must come from the brief: a number of three or more digits that isn't in it is
  treated as made up, and that insight is dropped.
"""

from __future__ import annotations

import re
from typing import Annotated, Any

from pydantic import BaseModel, Field

from ..schema import CompanyProfile, Insight, Insights, InsightTopic, utcnow
from .backends.base import CompleteFn

MAX_INSIGHTS = 8
MAX_QUESTIONS = 5
MAX_LIST = 8  # items per list in the brief

INSIGHTS_SYSTEM_PROMPT = """You are an analyst writing insights for a personal research database about UK companies. You reply with JSON only.

You are given a brief of facts about one company, gathered from public records and its website. Write:
summary: two or three plain sentences on what the company is and the most important things the facts show.
insights: up to 8 observations a reader would not get from skimming the facts: trends in the accounts, how ownership and group links fit together, risks, concentration, public-sector or political exposure, what the property, hiring or contracts suggest, and gaps or doubts in the data. Each has a topic (overview, financials, ownership, relationships, risk, market, public_records or data_quality), a short title, a detail of one to three sentences, and a tone (positive, neutral or concern).
questions: up to 5 specific things worth checking next.

Rules:
- Use only the facts in the brief. If something is not in the brief, do not state it. Say when data is missing rather than guessing.
- Quote figures exactly as they appear in the brief.
- Never name an individual person (no directors, officers, shareholders or politicians by name). Refer to roles instead ("a director", "the majority shareholder").
- Be concrete and brief. No generic advice."""


class DraftInsight(BaseModel):
    topic: InsightTopic
    title: str
    detail: str
    tone: str = "neutral"


class InsightsDraft(BaseModel):
    summary: str
    insights: Annotated[list[DraftInsight], Field(max_length=MAX_INSIGHTS)]
    questions: Annotated[list[str], Field(max_length=MAX_QUESTIONS)] = []


# --- the brief ------------------------------------------------------------------------------

def _money(v: float | None) -> str | None:
    return None if v is None else f"GBP {v:,.0f}"


def _line(label: str, value: Any) -> str | None:
    if value in (None, "", [], {}):
        return None
    if isinstance(value, list):
        value = "; ".join(str(x) for x in value[:MAX_LIST])
    return f"{label}: {value}"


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
    if fin.periods:
        out.append("== Accounts (newest first)")
        for per in fin.periods[:5]:
            figs = [f"{k} {_money(getattr(per, k))}" for k in ("turnover", "profit_loss", "net_assets", "cash", "total_assets")
                    if getattr(per, k) is not None]
            if per.employees is not None:
                figs.append(f"employees {per.employees}")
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
    out.append(_line("Parent chain (top last)", [f"{x.name} ({x.country_registered or 'UK'})" for x in p.ownership.parents]))
    corporate = [s.name for s in p.people.significant_control if not s.ceased_on and "corporate" in (s.kind or "")]
    individuals = sum(1 for s in p.people.significant_control if not s.ceased_on and "individual" in (s.kind or ""))
    out += [_line("Corporate owners", corporate),
            _line("Individuals with significant control (current)", individuals or None),
            _line("Officers (current)", sum(1 for o in p.people.officers if not o.resigned_on) or None),
            _line("Companies sharing officers", [f"{c.name} ({c.status or '?'}, {len(c.shared_officers)} shared)"
                                                 for c in p.related_companies.companies]),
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

def _individual_names(p: CompanyProfile) -> list[tuple[str, str]]:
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


def _names_individual(text: str, names: list[tuple[str, str]]) -> bool:
    words = set(re.findall(r"[a-z]+", text.lower()))
    return any(f in words and s in words for f, s in names)


def _ungrounded_number(text: str, brief_digits: set[str]) -> str | None:
    for raw in re.findall(r"\d[\d,]{2,}", text):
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
    names = _individual_names(profile)
    brief_digits = {d.replace(",", "") for d in re.findall(r"\d[\d,]*", brief)}

    def keep(text: str, what: str) -> bool:
        if _names_individual(text, names):
            result.notes.append(f"dropped {what} naming an individual")
            return False
        if (n := _ungrounded_number(text, brief_digits)) is not None:
            result.notes.append(f"dropped {what} with a figure not in the data ({n})")
            return False
        return True

    draft: InsightsDraft = c.data
    if keep(draft.summary, "the summary"):
        result.summary = draft.summary.strip()
    for d in draft.insights:
        if keep(f"{d.title} {d.detail}", f"insight '{d.title}'"):
            tone = d.tone if d.tone in ("positive", "neutral", "concern") else "neutral"
            result.items.append(Insight(topic=d.topic, title=d.title.strip(), detail=d.detail.strip(), tone=tone))
    result.questions = [q.strip() for q in draft.questions if q.strip() and keep(q, "a question")]
    return result
