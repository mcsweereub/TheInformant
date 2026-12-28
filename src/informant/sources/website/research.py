"""Website stage: discover -> crawl -> extract -> merge into a CompanyProfile."""

from __future__ import annotations

import re
from collections.abc import Callable

from ...cache import LlmCache
from ...llm import ExtractionResult, current_model, extract_with_llm
from ...llm.insights import person_checker
from ...progress import ProgressFn, emit
from ...questions import detail_id
from ...schema import (
    CompanyProfile,
    Customer,
    Finding,
    Funding,
    FundingRound,
    KeyFact,
    Location,
    Measure,
    Milestone,
    OpenQuestion,
    Product,
    Shareholder,
    Source,
    StructuredData,
    WebPage,
    Website,
)
from .discovery import Discovery, discover_website
from .extract import (
    detect_tech,
    extract_analytics_ids,
    extract_contacts,
    extract_social_links,
    merge_structured_contacts,
    verify_ownership,
)
from .fetch import Crawler
from .parse import CrawlResult, Page
from .structured import extract_structured


def summary_sentences(text: str | None, n: int = 2) -> str | None:
    """The first `n` sentences of a summary, for use as a short description."""
    if not text:
        return None
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip())
    return " ".join(parts[:n]) or None

_RANK = {"low": 0, "medium": 1, "high": 2}
_POSTCODE = re.compile(r"[A-Z]{1,2}[0-9][0-9A-Z]? ?[0-9][A-Z]{2}")  # UK postcode


def _page_meta_description(result: CrawlResult) -> str | None:
    from bs4 import BeautifulSoup

    home = next((p for p in result.ok_pages if p.kind == "home"), None)
    if not home:
        return None
    soup = BeautifulSoup(home.html, "html.parser")
    tag = soup.find("meta", attrs={"name": "description"}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    return tag.get("content", "").strip() or None if tag else None


def research_website(
    profile: CompanyProfile,
    *,
    crawler: Crawler,
    user_url: str | None = None,
    max_pages: int = 8,
    use_llm: bool = True,
    llm_strategy: str | None = None,
    llm_cache: LlmCache | None = None,
    progress: ProgressFn | None = None,
    extra_material: list[Page] | None = None,
    search=None,
    after_crawl: Callable[[CrawlResult], list[Page]] | None = None,
    confirm_site: Callable[[Discovery], Discovery] | None = None,
) -> CompanyProfile:
    """Fill the website-derived sections of `profile` in place and return it.

    `extra_material` (e.g. the Wikipedia article) is given to the LLM alongside the
    website's pages, and on its own if no website is found. `after_crawl` is called with
    the crawl result before the LLM runs (e.g. to read the site's job board or feeds);
    the pages it returns are added to the LLM material. `confirm_site` may replace the site
    that was found (or not found) before it is read, e.g. by asking the user."""
    ident = profile.identity
    extra = [p for p in (extra_material or []) if p.text.strip()]
    postcode = next(
        (l.postal_code for l in profile.locations if l.kind == "registered_office"), None
    )

    def run_llm(material: list[Page]) -> None:
        if not use_llm:
            emit(progress, "llm", "skipped", "LLM disabled")
            return
        extract_from_material(profile, material, llm_strategy=llm_strategy,
                              llm_cache=llm_cache, progress=progress)

    def more_material(result: CrawlResult) -> list[Page]:
        return [p for p in after_crawl(result) if p.text.strip()] if after_crawl else []

    def fallback_description(declared: str | None = None) -> None:
        # No LLM summary (disabled, or it failed)? Next best: the Wikipedia lead, then
        # what the site says about itself.
        if not ident.description:
            ident.description = (summary_sentences(profile.wikipedia.summary) or declared
                                 or profile.website.meta_description)

    emit(progress, "website_discovery", "started", "Finding the company website")
    found = discover_website(
        crawler,
        company_name=ident.name,
        company_number=ident.company_number,
        postcode=postcode,
        user_url=user_url,
        search=search,
    )
    if confirm_site is not None:
        found = confirm_site(found)
    site = Website(
        url=found.url,
        discovered_via=found.via,
        confidence=found.confidence,
        verification=list(found.reasons),
        notes=list(found.notes),
    )
    profile.website = site
    if not found.url:
        emit(progress, "website_discovery", "failed", "Website not found")
        for stage in ("crawl", "extract"):
            emit(progress, stage, "skipped", "No website")
        run_llm(extra + more_material(CrawlResult(start_url="")))
        fallback_description()
        return profile
    emit(progress, "website_discovery", "done", found.url,
         url=found.url, via=found.via, confidence=found.confidence)

    emit(progress, "crawl", "started", f"Reading up to {max_pages} pages")
    result = crawler.crawl(found.url, max_pages=max_pages)
    site.notes.extend(result.notes)
    site.url = result.final_url or found.url
    pages = result.ok_pages
    site.pages = [
        WebPage(url=p.url, kind=p.kind, status_code=p.status_code, title=p.title,
                text_chars=len(p.text), rendered=p.rendered,
                fetched_at=p.fetched_at, cached=p.from_cache)
        for p in result.pages
    ]
    if not pages:
        site.notes.append("no readable pages; nothing extracted")
        emit(progress, "crawl", "failed", "No readable pages")
        emit(progress, "extract", "skipped", "No readable pages")
        run_llm(extra + more_material(result))
        fallback_description()
        return profile
    rendered = sum(1 for p in pages if p.rendered)
    emit(progress, "crawl", "done",
         f"{len(pages)} pages read" + (f" ({rendered} with the headless browser)" if rendered else ""),
         pages=len(pages), rendered=rendered,
         cached=sum(1 for p in pages if p.from_cache))
    emit(progress, "extract", "started", "Contacts, social links and tech stack")

    # Provenance uses the real download time, which may be earlier for cached pages.
    fetched = [p.fetched_at for p in pages if p.fetched_at]
    web_source = Source(name="website", url=site.url)
    if fetched:
        web_source.retrieved_at = min(fetched)
    site.sources = [web_source]
    site.title = pages[0].title
    site.meta_description = _page_meta_description(result)

    # Re-check ownership with all pages (the footer on any page may hold the number).
    confidence, reasons = verify_ownership(
        pages, company_number=ident.company_number, company_name=ident.name, postcode=postcode
    )
    if found.via != "user" and _RANK[confidence] > _RANK.get(site.confidence or "low", 0):
        site.confidence = confidence
    for r in reasons:
        if r not in site.verification:
            site.verification.append(r)
    if site.confidence == "low":
        site.notes.append("low confidence this site belongs to the company: treat with care")

    site.emails, site.phones = extract_contacts(pages)
    site.social_links = extract_social_links(pages)
    site.analytics_ids = extract_analytics_ids(pages)
    profile.tech_stack = detect_tech(result)
    ident.website = site.url

    # Facts the site declares in machine-readable form: exact, and free.
    facts = extract_structured(pages)
    site.structured = StructuredData(
        name=facts.name, legal_name=facts.legal_name, description=facts.description,
        logo_url=facts.logo_url, founding_date=facts.founding_date, employees=facts.employees,
        vat_id=facts.vat_id, parent_organisation=facts.parent_organisation,
        schema_types=facts.schema_types)
    site.emails, site.phones, site.social_links = merge_structured_contacts(
        site.emails, site.phones, site.social_links,
        raw_emails=facts.emails, raw_phones=facts.telephones, same_as=facts.same_as)
    for a in facts.addresses:
        if _already_listed(profile.locations, a.get("postal_code"), a.get("street")):
            continue
        profile.locations.append(Location(
            kind="office", address_lines=[a["street"]] if a.get("street") else [],
            locality=a.get("locality"), region=a.get("region"),
            postal_code=a.get("postal_code"), country=a.get("country"), sources=[web_source]))
    emit(progress, "extract", "done", None, tech=len(profile.tech_stack),
         social=len(site.social_links), structured=not facts.is_empty())

    # Short, reliable facts first (what the site declares, then Wikipedia), then the pages.
    material: list[Page] = []
    if facts.as_text():
        material.append(Page(url=site.url, kind="structured", status_code=200,
                             title="Facts this site declares about itself (schema.org data)",
                             text=facts.as_text()))
    run_llm(material + extra + more_material(result) + list(pages))
    fallback_description(facts.description)
    return profile


def extract_from_material(profile: CompanyProfile, material: list[Page], *,
                          llm_strategy: str | None = None, llm_cache: LlmCache | None = None,
                          progress: ProgressFn | None = None) -> None:
    """Run the LLM over any material (website pages, a Wikipedia article...) and merge
    the result into the profile. Notes go to website.notes."""
    material = [p for p in material if p.text.strip()]
    if not material:
        emit(progress, "llm", "skipped", "Nothing to read")
        return
    backend, model = current_model()
    emit(progress, "llm", "started", f"Extracting with {backend}/{model}",
         backend=backend, model=model)
    llm = extract_with_llm(profile.identity.name, material, strategy=llm_strategy,
                           progress=progress, cache=llm_cache)
    profile.website.notes.extend(llm.notes)
    _merge_llm(profile, llm, [p.url for p in material if p.kind != "user"])
    if llm.data is None:
        emit(progress, "llm", "failed", llm.notes[-1] if llm.notes else "No result",
             strategy=llm.strategy)
    else:
        emit(progress, "llm", "done", None, model=llm.model, strategy=llm.strategy,
             products=len(profile.products))


def _already_listed(locations: list[Location], postal_code: str | None, street: str | None) -> bool:
    """True if a location with the same postcode (or the same street line) is already there."""
    def norm(s: str | None) -> str:
        return "".join((s or "").lower().split())

    for loc in locations:
        if postal_code and norm(loc.postal_code) == norm(postal_code):
            return True
        if street and any(norm(street) and norm(street) in norm(line) for line in loc.address_lines):
            return True
    return False


def _source_for(claimed: str, page_urls: list[str], site_url: str | None) -> list[Source]:
    """The single page an item came from. The model names it; we only accept a
    page we actually crawled, otherwise we fall back to the website itself."""
    def norm(u: str) -> str:
        return u.strip().rstrip("/").lower()

    by_norm = {norm(u): u for u in page_urls}
    url = by_norm.get(norm(claimed)) if claimed else None
    return [Source(name="llm_extraction", url=url or site_url)]


_ORGANISATION = re.compile(r"\b(ltd|limited|plc|llp|lp|inc|holdings?|group|trust|fund|capital|partners|"
                           r"nominees|gmbh)\b", re.I)


def is_person(holder: str, names_person: Callable[[str], bool]) -> bool:
    """A shareholder or investor who is an individual on the register. One that reads as an
    organisation ("Jane Baker Holdings Ltd") is kept."""
    return not _ORGANISATION.search(holder) and names_person(holder)


def add_evidence(profile: CompanyProfile, findings: list, measures: list,
                 sources: Callable[[str], list[Source]]) -> None:
    """Add checked findings and measures, leaving out repeats and any that name an individual on
    the register (this is a record of organisations)."""
    person = person_checker(profile)
    have = {f.text.lower() for f in profile.findings}
    for f in findings:
        if f.finding.lower() in have or person(f"{f.topic} {f.finding} {f.why_it_matters} {f.quote}"):
            continue
        have.add(f.finding.lower())
        profile.findings.append(Finding(topic=f.topic, text=f.finding, why_it_matters=f.why_it_matters or None,
                                        quote=f.quote, sources=sources(f.source_page)))
    known = {(m.name.lower(), m.value.lower(), (m.period or "").lower()) for m in profile.measures}
    for m in measures:
        key = (m.name.lower(), m.value.lower(), m.period.lower())
        if key in known or person(f"{m.name} {m.quote}"):
            continue
        known.add(key)
        profile.measures.append(Measure(name=m.name, value=m.value, period=m.period or None,
                                        quote=m.quote, sources=sources(m.source_page)))


def _open_questions(profile: CompanyProfile, unclear: list) -> list[OpenQuestion]:
    """What the model found unclear, less anything about an individual or already answered."""
    person, answered = person_checker(profile), {a.id for a in profile.answers}
    out: dict[str, OpenQuestion] = {}
    for u in unclear:
        text = " ".join(u.question.split())
        key = detail_id(text)
        if text and key not in answered and not person(" ".join([text, u.why, *u.options])):
            out.setdefault(key, OpenQuestion(id=key, question=text[:300], why=u.why.strip()[:300] or None,
                                             options=[o.strip()[:120] for o in u.options if o.strip()]))
    return list(out.values())


def _merge_llm(profile: CompanyProfile, llm: ExtractionResult, page_urls: list[str]) -> None:
    if llm.data is None:
        return
    d = llm.data
    # Fallback source when the model names no crawled page: the website, or (when there's
    # no website) the first piece of material, e.g. the Wikipedia article.
    site_url = profile.website.url or (page_urls[0] if page_urls else None)

    profile.website.llm_model = llm.model
    profile.identity.description = d.summary
    profile.website.business_model = d.business_model
    profile.website.target_markets = d.target_markets

    cls = profile.classification
    cls.sectors = list(dict.fromkeys(cls.sectors + d.sectors))
    cls.tags = sorted(set(cls.tags) | set(d.tags))
    cls.sources.append(Source(name="llm_extraction", url=site_url))

    profile.products = [
        Product(name=p.name, description=p.description, category=p.category,
                sources=_source_for(p.source_page, page_urls, site_url))
        for p in d.products
    ]
    profile.customers = [
        Customer(name=c.name, evidence=c.evidence or None,
                 sources=_source_for(c.source_page, page_urls, site_url))
        for c in d.customers
    ]
    for o in d.offices:
        postcode = _POSTCODE.search(f"{o.address} {o.label}".upper())
        if (o.address or postcode) and _already_listed(
                profile.locations, postcode.group(0) if postcode else None, o.address or None):
            continue  # the same address already came from the registry or structured data
        profile.locations.append(
            Location(kind="office", address_lines=[o.label, o.address] if o.address else [o.label],
                     locality=o.locality or None, country=o.country or None,
                     sources=_source_for(o.source_page, page_urls, site_url))
        )

    # The prompt forbids naming anyone; these are the check.
    person = person_checker(profile)
    profile.history = [
        Milestone(year=m.year, event=m.event, sources=_source_for(m.source_page, page_urls, site_url))
        for m in d.milestones if not person(m.event)
    ]
    profile.key_facts = [KeyFact(text=f, sources=[Source(name="llm_extraction", url=site_url)])
                         for f in d.key_facts if not person(f)]
    add_evidence(profile, d.findings, d.measures, lambda page: _source_for(page, page_urls, site_url))
    profile.open_questions = _open_questions(profile, d.unclear)
    profile.funding = Funding(
        rounds=[FundingRound(year=r.year or None, round=r.round or None, amount=r.amount or None,
                             investors=[i for i in r.investors if not is_person(i, person)],
                             sources=_source_for(r.source_page, page_urls, site_url))
                for r in d.funding_rounds],
        shareholders=[Shareholder(name=s.name, stake=s.stake or None,
                                  sources=_source_for(s.source_page, page_urls, site_url))
                      for s in d.shareholders if not is_person(s.name, person)],
    )
