"""The full lookup as one reusable function.

    from informant.pipeline import research_company
    result = research_company("00502851", progress=print)
    result.profile  # CompanyProfile

Used by the CLI, and importable by other Python programs (e.g. a GUI backend).
Raises InformantError subclasses (see errors.py) on failure.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import partial

from .cache import AccountsCache, LlmCache, PageCache, cache_enabled
from .errors import ConfigError, InformantError, NotFoundError
from .group import group_companies as group_companies  # re-exported: library API
from .group import overseas_group_companies as overseas_group_companies
from .llm import judge_headlines, make_complete, write_insights
from .llm.accounts import CLAUDE_MAX_CHARS, MAX_CHARS, extract_accounts, extract_group_parents
from .llm.insights import person_checker
from .llm.models import CLAUDE_BACKENDS
from .llm.news import SENTIMENT_SCORES
from .progress import ProgressFn, emit
from .public_records import (
    research_contracts,
    research_domain,
    research_donations,
    research_jobs,
    research_lei,
    research_overseas_parent,
    research_overseas_reasons,
    research_property,
    research_site_feeds,
    research_ultimate_parent,
)
from .questions import AskFn, Option, Question, merge_answers, put, record
from .schema import (
    CompanyProfile,
    FinancialPeriod,
    Insights,
    News,
    NewsItem,
    Shareholder,
    Source,
    WebMention,
    WebMentions,
)
from .sources.accounts_pdf import get_accounts_document, tesseract_path
from .sources.companies_house import (
    CompaniesHouseClient,
    SearchHit,
    fetch_company,
    normalise_company_number,
)
from .sources.companies_house.accounts import PERIOD_FIGURES, merge_period
from .sources.companies_house.client import MAX_SCAN_BYTES
from .sources.companies_house.customers import resolve_customers
from .sources.companies_house.details import STAGE as REGISTRY_STAGE
from .sources.companies_house.details import add_registry_details, add_risk_flags
from .sources.esef import load_document, load_zip
from .sources.news import DEFAULT_DAYS as DEFAULT_NEWS_DAYS
from .sources.news import fetch_news, mentions, search_names
from .sources.reasons import MAX_PARENT_FILINGS, read_parent_reasons, read_reasons
from .sources.scan_backfill import Filing, backfill
from .sources.web_search import PEOPLE_AND_SOCIAL_DOMAINS, WebSearch
from .sources.website.discovery import Discovery
from .sources.website.extract import site_host
from .sources.website.fetch import Crawler
from .sources.website.parse import CrawlResult, Page
from .sources.website.research import (
    add_evidence,
    extract_from_material,
    is_person,
    research_website,
    summary_sentences,
)
from .sources.wikipedia import fetch_wikipedia

REGISTRY_DEPTHS = ("full", "basic")
# Public-data sources that can be skipped (--skip / INFORMANT_SKIP, comma-separated):
#   gleif      Legal Entity Identifier record: parents, subsidiaries, securities
#   overseas   an overseas parent's group accounts (SEC EDGAR, filings.xbrl.org, Norway)
#   contracts  UK public-sector contracts awarded to the company (Contracts Finder,
#              Find a Tender)
#   jobs       open roles from its job board (Greenhouse, Lever, Workable...)
#   feeds      the site's WordPress posts / Shopify catalogue
#   domain     DNS records, certificate logs and the Wayback Machine
#   donations  political donations it made (Electoral Commission register)
#   property   land and buildings it owns in England and Wales (HM Land Registry; local copy)
OPTIONAL_SOURCES = ("gleif", "overseas", "contracts", "donations", "property", "jobs", "feeds", "domain")
_OFF = {"0", "off", "false", "no"}


def skipped_sources(skip: Iterable[str] | None = None) -> set[str]:
    """The optional sources to leave out: `skip`, else INFORMANT_SKIP."""
    raw = list(skip) if skip is not None else (os.environ.get("INFORMANT_SKIP") or "").split(",")
    names = {part.strip().lower() for item in raw for part in item.split(",") if part.strip()}
    if "all" in names:
        return set(OPTIONAL_SOURCES)
    unknown = names - set(OPTIONAL_SOURCES)
    if unknown:
        raise ConfigError(f"unknown source(s) to skip: {', '.join(sorted(unknown))}; "
                          f"choose from {', '.join(OPTIONAL_SOURCES)} or all.")
    return names


@dataclass
class LookupResult:
    profile: CompanyProfile
    matched_by: str  # "number" or "search"
    alternatives: list[SearchHit] = field(default_factory=list)  # other search matches


def _which_company(query: str, hits: list[SearchHit]) -> Question | None:
    """The question to ask when a name doesn't settle which company is meant: anything but one
    active company of exactly that name at the top of the list."""
    wanted = registered_phrase(query)
    same = [h for h in hits if registered_phrase(h.title) == wanted]
    if len(hits) < 2 or (same == hits[:1] and (same[0].status or "active") == "active"):
        return None
    return Question(
        id="company", text=f"Which company do you mean by \"{query}\"?",
        why=f"Several on the register fit. If you skip this, {hits[0].title} is used.",
        options=[Option(h.company_number, h.title,
                        ", ".join(x for x in (h.company_number, h.status,
                                              f"since {h.date_of_creation[:4]}" if h.date_of_creation else None,
                                              h.address) if x))
                 for h in hits],
        placeholder="or type a company number")


def resolve_company(ch: CompaniesHouseClient, query: str, progress: ProgressFn | None = None,
                    ask: AskFn | None = None) -> tuple[str, str, list[SearchHit]]:
    """Turn a name or number into a company number. Returns (number, matched_by, alternatives).
    `ask` is used when the name fits several companies; otherwise the top search hit is taken."""
    emit(progress, "resolve", "started", f"Finding {query!r}")
    number = normalise_company_number(query)
    if number is not None:
        emit(progress, "resolve", "done", number, company_number=number, matched_by="number")
        return number, "number", []
    hits = ch.search(query, limit=5)
    if not hits:
        emit(progress, "resolve", "failed", "No match")
        raise NotFoundError(f"No Companies House match for {query!r}.")
    top = hits[0]
    question = _which_company(query, hits) if ask else None
    if question is not None and (answer := put(ask, question)) is not None:
        chosen = next((h for h in hits if h.company_number == answer), None)
        typed = normalise_company_number(answer)
        if chosen is None and typed is not None:
            emit(progress, "resolve", "done", typed, company_number=typed, matched_by="number")
            return typed, "number", []
        if chosen is not None:
            hits = [chosen] + [h for h in hits if h is not chosen]
            top = chosen
    emit(progress, "resolve", "done", f"{top.title} ({top.company_number})",
         company_number=top.company_number, name=top.title, matched_by="search")
    return top.company_number, "search", hits[1:]


_WEB_ADDRESS = re.compile(r"^(https?://)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?$", re.I)
NO_WEBSITE = "It has no website"


def _confirm_site(profile: CompanyProfile, ask: AskFn | None) -> Callable[[Discovery], Discovery]:
    """Settle a website that wasn't found, or that only looks right, with the user: from their
    earlier answer if there is one, else by asking."""

    def from_answer(answer: str, found: Discovery) -> Discovery | None:
        if answer == NO_WEBSITE:
            return Discovery(url=None, via=None, confidence=None,
                             notes=["you said this company has no website"])
        if not _WEB_ADDRESS.match(answer):
            found.notes.append("the website you typed wasn't a web address, so it was left out")
            return None
        url = answer if answer.lower().startswith(("http://", "https://")) else f"https://{answer}"
        return Discovery(url=url, via="user", confidence="high", reasons=["confirmed by you"])

    def confirm(found: Discovery) -> Discovery:
        if found.confidence == "high":
            return found
        earlier = next((a for a in profile.answers if a.id == "website"), None)
        if earlier is not None:
            return from_answer(earlier.answer, found) or found
        name = profile.identity.name
        if found.url:
            question = Question(
                id="website", text=f"Is {found.url} the website of {name}?",
                why="Its name matches but nothing on it proves it. If you skip this, it is used anyway.",
                options=[Option(found.url, "Yes, that's it"), Option(NO_WEBSITE, NO_WEBSITE)],
                placeholder="or type the right address")
        else:
            question = Question(
                id="website", text=f"What is the website of {name}?",
                why="None could be found. If you skip this, the lookup goes on without one.",
                options=[Option(NO_WEBSITE, NO_WEBSITE)], placeholder="for example acme.co.uk")
        answer = put(ask, question)
        settled = from_answer(answer, found) if answer else None
        if settled is None:
            return found
        kept = record(question, answer or "")
        kept.answer = settled.url or NO_WEBSITE  # the address itself, so a recheck can use it
        profile.answers = merge_answers(profile.answers, [kept])
        return settled

    return confirm


def _answers_material(profile: CompanyProfile) -> list[Page]:
    """What the user has said about the company, for the model to read with everything else."""
    said = [a for a in profile.answers if a.id != "website"]
    if not said:
        return []
    return [Page(url="answers from the user", kind="user", status_code=200,
                 title="What the user of this database says about the company",
                 text="\n".join(f"{a.question}\n{a.answer}" for a in said))]


def ask_open_questions(profile: CompanyProfile, ask: AskFn | None) -> None:
    """Put what the sources left unclear to the user. Unanswered ones stay in the profile."""
    if ask is None:
        return
    for q in list(profile.open_questions):
        question = Question(id=q.id, text=q.question, why=q.why,
                            options=[Option(o, o) for o in q.options],
                            placeholder="or answer in your own words" if q.options else "Your answer")
        answer = put(ask, question)
        if answer is not None:
            profile.answers = merge_answers(profile.answers, [record(question, answer)])
            profile.open_questions = [x for x in profile.open_questions if x.id != q.id]


def research_company(
    query: str,
    *,
    website: str | None = None,
    web: bool = True,
    llm: bool = True,
    max_pages: int = 8,
    filings: int = 25,
    browser: str | None = None,
    llm_strategy: str | None = None,
    use_cache: bool = True,
    refresh: bool = False,
    registry: str | None = None,
    news: bool | None = None,
    wikipedia: bool | None = None,
    pdf_accounts: bool | None = None,
    web_search: bool | None = None,
    news_days: int | None = None,
    skip: Iterable[str] | None = None,
    ask: AskFn | None = None,
    load_previous: Callable[[str], CompanyProfile | None] | None = None,
    progress: ProgressFn | None = None,
    ch_client: CompaniesHouseClient | None = None,
    crawler: Crawler | None = None,
) -> LookupResult:
    """Build a CompanyProfile for a company name or number (does not save it).

    news: search recent news (default: INFORMANT_NEWS, on); news_days: how far back
    (default: INFORMANT_NEWS_DAYS or 90).
    registry: "full" (also read filed accounts, share capital, charges, ownership
    and related companies) or "basic"; defaults to INFORMANT_REGISTRY or "full".
    browser: "auto" (headless browser only for JavaScript-built pages), "always" or
    "never"; defaults to INFORMANT_BROWSER or "auto".
    llm_strategy: "auto", "single" (one LLM call) or "staged" (notes per part, then
    a merge call); defaults to INFORMANT_LLM_STRATEGY or "auto".
    use_cache: reuse locally cached pages and LLM answers (see cache.py).
    refresh: re-download pages even if cached (unchanged pages still reuse LLM answers).
    skip: optional public-data sources to leave out (see OPTIONAL_SOURCES); defaults to
    INFORMANT_SKIP.
    ask: called with a Question when the lookup can't settle something itself (see questions.py).
    load_previous: given the company number, the profile saved last time (or None), so the user's
    earlier answers and insights carry over.
    """
    depth = (registry or os.environ.get("INFORMANT_REGISTRY") or "full").strip().lower()
    if depth not in REGISTRY_DEPTHS:
        raise ConfigError(f"registry depth must be full or basic, not {depth!r}.")
    caching = use_cache and cache_enabled()
    skipped = skipped_sources(skip)

    own_ch = ch_client is None
    ch = ch_client or CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", ""))
    try:
        number, matched_by, alternatives = resolve_company(ch, query, progress, ask)
        emit(progress, "companies_house", "started", "Registry data, officers and filings")
        ch_data = fetch_company(ch, number, filings_limit=filings)
        emit(progress, "companies_house", "done", ch_data.identity.name,
             officers=len(ch_data.people.officers), filings=len(ch_data.filings.recent))

        profile = CompanyProfile(
            query=query,
            identity=ch_data.identity,
            classification=ch_data.classification,
            locations=ch_data.locations,
            people=ch_data.people,
            filings=ch_data.filings,
        )
        previous = load_previous(number) if load_previous else None
        if previous is not None:
            profile.answers, profile.insights = previous.answers, previous.insights
        if depth == "full" and ch_data.raw is not None:
            add_registry_details(ch, profile, ch_data.raw, progress=progress,
                                 accounts_cache=AccountsCache() if caching else None)
        else:
            emit(progress, REGISTRY_STAGE, "skipped", "Basic registry data only")
        add_risk_flags(profile, ch_data.raw)
    finally:
        if own_ch:
            ch.close()

    if wikipedia is None:
        wikipedia = os.environ.get("INFORMANT_WIKIPEDIA", "on").strip().lower() not in _OFF
    wiki_material = None
    if wikipedia:
        wiki_material = research_wikipedia(
            profile, cache=PageCache(refresh=refresh) if caching else None, progress=progress)
    else:
        emit(progress, "wikipedia", "skipped", "Wikipedia disabled")

    # Web search fills gaps (mentions, a missing website, an unlinked annual report),
    # within a small per-lookup budget. Only if TAVILY_API_KEY is set.
    search = None
    if web_search is None or web_search:
        search = WebSearch.from_env(cache=PageCache(refresh=refresh) if caching else None)
    mentions_material = None
    if search is not None:
        mentions_material = research_web_mentions(profile, search, progress=progress)
    else:
        emit(progress, "web_search", "skipped",
             "Web search disabled" if web_search is False else "No TAVILY_API_KEY set")
    extra = [m for m in (wiki_material, mentions_material) if m is not None]

    extra += _answers_material(profile)

    api_cache = PageCache(refresh=refresh) if caching else None
    if "gleif" not in skipped:
        research_lei(profile, cache=api_cache, progress=progress)
    else:
        emit(progress, "lei", "skipped", "LEI lookup skipped")
    if "contracts" not in skipped:
        contracts_page = research_contracts(profile, cache=api_cache, progress=progress)
        if contracts_page is not None:
            extra.append(contracts_page)
    else:
        emit(progress, "contracts", "skipped", "Public contracts skipped")
    if "donations" not in skipped:
        research_donations(profile, cache=api_cache, progress=progress)
    else:
        emit(progress, "donations", "skipped", "Political donations skipped")
    if "property" not in skipped:
        property_page = research_property(profile, progress=progress)
        if property_page is not None:
            extra.append(property_page)
    else:
        emit(progress, "property", "skipped", "Property ownership skipped")

    if web:
        own_crawler = crawler is None
        crawler = crawler or Crawler(
            browser=browser, cache=PageCache(refresh=refresh) if caching else None)
        site_crawler = crawler

        def after_crawl(result: CrawlResult) -> list[Page]:
            found: list[Page] = []
            if "feeds" not in skipped and result.ok_pages:
                found += research_site_feeds(profile, site_crawler, progress=progress)
            if "jobs" not in skipped:
                found += research_jobs(profile, result, cache=api_cache, progress=progress)
            return found

        try:
            research_website(profile, crawler=crawler, user_url=website,
                             max_pages=max_pages, use_llm=llm, llm_strategy=llm_strategy,
                             llm_cache=LlmCache() if caching else None,
                             progress=progress,
                             extra_material=extra, search=search, after_crawl=after_crawl,
                             confirm_site=_confirm_site(profile, ask))
        finally:
            if own_crawler:
                crawler.close()
    else:
        for stage in ("website_discovery", "crawl", "extract"):
            emit(progress, stage, "skipped", "Website research disabled")
        if "jobs" not in skipped:
            extra += research_jobs(profile, None, cache=api_cache, progress=progress)
        if llm and extra:
            # No website, but the Wikipedia article and web mentions are still worth reading.
            extract_from_material(profile, extra, llm_strategy=llm_strategy,
                                  llm_cache=LlmCache() if caching else None, progress=progress)
        else:
            emit(progress, "llm", "skipped",
                 "Website research disabled" if llm else "LLM disabled")
        if not profile.identity.description:
            profile.identity.description = summary_sentences(profile.wikipedia.summary)

    if "domain" not in skipped:
        research_domain(profile, cache=api_cache, progress=progress)
    else:
        emit(progress, "domain", "skipped", "Domain signals skipped")

    if llm and depth == "full":
        research_ixbrl_parents(profile, llm_cache=LlmCache() if caching else None,
                               progress=progress)

    if pdf_accounts is None:
        pdf_accounts = os.environ.get("INFORMANT_PDF_ACCOUNTS", "on").strip().lower() not in _OFF
    if pdf_accounts and depth == "full":
        # Rules and OCR only: every scanned filing, so it runs even without an LLM.
        if research_scanned_accounts(profile, accounts_cache=AccountsCache() if caching else None,
                                     progress=progress):
            add_risk_flags(profile, ch_data.raw)
        if research_pdf_accounts(profile, use_llm=llm, use_web=web,
                                 page_cache=PageCache(refresh=refresh) if caching else None,
                                 accounts_cache=AccountsCache() if caching else None,
                                 llm_cache=LlmCache() if caching else None, progress=progress,
                                 search=search):
            add_risk_flags(profile, ch_data.raw)  # the new figures may change the flags
        # After the figures, which the reasons are checked against.
        research_reasons(profile, use_llm=llm,
                         accounts_cache=AccountsCache() if caching else None,
                         llm_cache=LlmCache() if caching else None, progress=progress)
        research_parent_reasons(profile, use_llm=llm,
                                accounts_cache=AccountsCache() if caching else None,
                                llm_cache=LlmCache() if caching else None, progress=progress)
    else:
        emit(progress, "accounts_scan", "skipped", "PDF accounts reading disabled")
        emit(progress, "accounts_pdf", "skipped", "PDF accounts reading disabled")
        emit(progress, "accounts_reasons", "skipped", "PDF accounts reading disabled")
        emit(progress, "parent_reasons", "skipped", "PDF accounts reading disabled")

    # After the accounts, whose notes name the parent.
    research_ultimate_parent(profile, cache=api_cache, ask_gleif="gleif" not in skipped,
                             progress=progress)
    if "overseas" not in skipped:
        research_overseas_parent(profile, cache=api_cache, progress=progress)
    else:
        emit(progress, "overseas_parent", "skipped", "Overseas parent accounts skipped")
    if depth == "full" and "overseas" not in skipped:
        research_overseas_reasons(profile, use_llm=llm,
                                  accounts_cache=AccountsCache() if caching else None,
                                  llm_cache=LlmCache() if caching else None, progress=progress)
    else:
        emit(progress, "overseas_reasons", "skipped", "Overseas parent reasons skipped")

    match_customers_on_register(profile, progress=progress)

    if news is None:
        news = os.environ.get("INFORMANT_NEWS", "on").strip().lower() not in _OFF
    if news:
        research_news(profile,
                      days=news_days or int(os.environ.get("INFORMANT_NEWS_DAYS", DEFAULT_NEWS_DAYS)),
                      use_llm=llm,
                      page_cache=PageCache(refresh=refresh) if caching else None,
                      llm_cache=LlmCache() if caching else None,
                      progress=progress)
    else:
        emit(progress, "news", "skipped", "News search disabled")

    ask_open_questions(profile, ask)  # last, so nothing else waits for the answers

    if search is not None:
        profile.web_mentions.searches_used = search.used
        profile.web_mentions.notes.extend(n for n in search.notes
                                          if n not in profile.web_mentions.notes)
    return LookupResult(profile=profile, matched_by=matched_by, alternatives=alternatives)


def match_customers_on_register(profile: CompanyProfile, *,
                                progress: ProgressFn | None = None) -> None:
    """Look up each named customer on Companies House (UK companies get a number)."""
    if not profile.customers:
        emit(progress, "customers", "skipped", "No customers named")
        return
    emit(progress, "customers", "started", f"Matching {len(profile.customers)} customer(s) "
                                           "on Companies House")
    try:
        with CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", "")) as ch:
            notes = resolve_customers(ch, profile.customers, profile.identity.company_number)
    except InformantError as e:
        notes = [f"customers not matched: {e}"]
    profile.website.notes.extend(notes)
    matched = sum(1 for c in profile.customers if c.company_number)
    emit(progress, "customers", "done", f"{matched} of {len(profile.customers)} matched",
         customers=len(profile.customers), matched=matched)


@dataclass
class CustomerResearch:
    """The outcome of researching one customer."""

    name: str
    company_number: str
    result: LookupResult | None = None
    error: str | None = None


def customers_to_research(profile: CompanyProfile, limit: int = 5) -> list:
    """Matched UK customers, exact matches first, active companies only, in list order."""
    matched = [c for c in profile.customers
               if c.company_number and c.match in ("exact", "likely") and (c.status or "") == "active"]
    matched.sort(key=lambda c: c.match != "exact")
    return matched[:max(0, limit)]


def research_customers(profile: CompanyProfile, *, limit: int = 5,
                       progress: ProgressFn | None = None, **lookup_options) -> list[CustomerResearch]:
    """Build a profile for each of the first `limit` matched customers, with the same
    options as the main lookup (`lookup_options` are passed to research_company). Not
    recursive: customers' own customers are listed but not researched. One failure
    doesn't stop the rest. Profiles aren't saved here; the caller saves them."""
    out: list[CustomerResearch] = []
    chosen = customers_to_research(profile, limit)
    for i, customer in enumerate(chosen, 1):
        emit(progress, "customer_research", "started",
             f"Researching customer {i} of {len(chosen)}: {customer.registered_name or customer.name}",
             company_number=customer.company_number, index=i, total=len(chosen))
        try:
            result = research_company(customer.company_number, progress=progress, **lookup_options)
            out.append(CustomerResearch(customer.name, customer.company_number, result=result))
            emit(progress, "customer_research", "done", customer.registered_name or customer.name,
                 company_number=customer.company_number)
        except InformantError as e:
            out.append(CustomerResearch(customer.name, customer.company_number, error=str(e)))
            emit(progress, "customer_research", "failed", str(e), company_number=customer.company_number)
    return out


LEGAL_SUFFIXES = {"limited", "ltd", "ltd.", "plc", "p.l.c.", "llp", "lp", "cic", "uk", "(uk)", "company", "co", "co."}


def registered_phrase(name: str | None) -> str:
    """The registered name without its legal suffix, lower case: 'STADIUM SUPPORT SERVICES
    LIMITED' -> 'stadium support services' (core_name also drops words like 'services')."""
    words = (name or "").lower().split()
    while words and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def research_web_mentions(profile: CompanyProfile, search: WebSearch, *,
                          progress: ProgressFn | None = None):
    """One search for what other sites say about the company. Fills profile.web_mentions
    and returns the snippets as LLM material (or None). Social networks, people-finder
    sites, the company's own site, Wikipedia and Companies House are left out."""
    ident = profile.identity
    names = search_names(ident.name, ident.website)
    emit(progress, "web_search", "started", "Searching the web for mentions")
    exclude = list(PEOPLE_AND_SOCIAL_DOMAINS) + ["wikipedia.org", "company-information.service.gov.uk"]
    if ident.website:
        exclude.append(site_host(ident.website))
    # The full registered name plus "UK": a brand word on its own ("stadium") finds unrelated
    # companies abroad, and only UK companies matter here.
    phrase = registered_phrase(ident.name)
    query = f'"{phrase}" UK' if phrase else (f'"{names[0]}" UK' if names else "")
    results = search.search(query or ident.name, max_results=10, exclude_domains=exclude)
    section = WebMentions(query=query, sources=[Source(name="other", url="https://tavily.com")])
    # A result must name the company properly: a multi-word name, the domain brand or the site
    # itself. The distinctive first word alone (kept for news headlines) isn't enough here.
    brand = site_host(ident.website).split(".")[0].replace("-", " ") if ident.website else None
    strict = [n for n in names if len(n.split()) > 1 or n == brand] or names
    host = site_host(ident.website) if ident.website else None
    for r in results:
        text = f"{r.title} {r.content}"
        named = mentions(text, strict) or (host is not None and host in f"{text} {r.url}".lower())
        if not named or any(d in r.url for d in PEOPLE_AND_SOCIAL_DOMAINS):
            continue
        section.items.append(WebMention(title=r.title, url=r.url, snippet=r.content[:600] or None))
    profile.web_mentions = section
    emit(progress, "web_search", "done", f"{len(section.items)} mention(s)", mentions=len(section.items))
    if not section.items:
        return None
    lines = [f"{m.title} ({m.url}): {m.snippet or ''}" for m in section.items]
    return Page(url=section.items[0].url, kind="web_search", status_code=200,
                title="What other websites say about the company (web search snippets)",
                text="\n".join(lines))


MAX_SCAN_NOTES = 6
NO_SCAN_FIGURES = "no figures could be read from the scanned accounts"


def research_scanned_accounts(profile: CompanyProfile, *, accounts_cache=None,
                              progress: ProgressFn | None = None) -> bool:
    """Read the headline figures of every scanned (PDF-only) accounts filing with OCR and
    table rules (no LLM), and merge them into the financials. Returns True if anything was added."""
    fin = profile.financials
    stage = "accounts_scan"
    scans = [f for f in fin._scanned if not f.esef]  # ESEF figures are already read from tags
    if not scans:
        emit(progress, stage, "skipped", "No scanned accounts to read")
        return False
    if tesseract_path() is None:
        fin.notes.append("scanned accounts weren't read: Tesseract (OCR) isn't installed "
                         "(run `informant setup`)")
        emit(progress, stage, "failed", "Tesseract isn't installed")
        return False
    emit(progress, stage, "started", f"Reading {len(scans)} scanned accounts filing(s)")

    def step(message: str) -> None:
        emit(progress, stage, "progress", message)

    try:
        with CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", "")) as ch:
            filings = [Filing(f.made_up, f.filed_on, f.url, f.meta_url,
                              partial(ch.document_content, f.meta_url, "application/pdf",
                                      max_bytes=MAX_SCAN_BYTES), f.group)
                       for f in scans]
            periods, notes = backfill(filings, cache=accounts_cache, progress=step,
                                      sector=profile.sector)
    except InformantError as e:
        fin.notes.append(f"scanned accounts could not be read: {e}")
        emit(progress, stage, "failed", str(e))
        return False

    added = 0
    doubtful = 0
    for raw in periods:
        notes += raw.pop("notes", [])
        raw.pop("pages", None)
        try:
            period = FinancialPeriod(**raw, method="ocr")
        except ValueError:
            continue
        added += merge_period(fin.periods, period)
        doubtful += len(period.unverified)
    profile.drop_inapplicable_figures()
    if len(notes) > MAX_SCAN_NOTES:
        notes = notes[:MAX_SCAN_NOTES] + [f"and {len(notes) - MAX_SCAN_NOTES} more notes on the scans"]
    if added:
        fin.notes = [n for n in fin.notes if "PDF only" not in n]
        notes.insert(0, f"{added} year(s) of figures read by OCR from scanned accounts; "
                        f"{doubtful} figure(s) couldn't be checked and are marked unverified")
    else:
        notes.insert(0, NO_SCAN_FIGURES)
    fin.notes.extend(notes)
    emit(progress, stage, "done", f"{added} year(s) of figures", periods=added, unverified=doubtful)
    return bool(added)


def research_pdf_accounts(profile: CompanyProfile, *, use_llm: bool = True, use_web: bool = True,
                          page_cache: PageCache | None = None, accounts_cache=None,
                          llm_cache: LlmCache | None = None,
                          progress: ProgressFn | None = None, search=None) -> bool:
    """When the newest accounts are PDF-only, read their figures and facts from the
    company's own annual report or, failing that, an OCR of the filed scan. For an ESEF
    ZIP, the filed report itself is read: tagged figures stay, this fills the rest.
    Returns True if anything was added."""
    fin = profile.financials
    if fin.latest_filing_format not in ("pdf", "esef"):
        emit(progress, "accounts_pdf", "skipped", "Accounts are machine-readable or absent")
        return False
    if not use_llm:
        emit(progress, "accounts_pdf", "skipped", "Reading PDF accounts needs an LLM")
        return False
    ident = profile.identity
    emit(progress, "accounts_pdf", "started", "Reading the accounts document")

    def step(message: str) -> None:
        emit(progress, "accounts_pdf", "progress", message)

    seeds = [(r.url, r.title or r.text) for r in profile.wikipedia.references if r.url]
    try:
        with Crawler(cache=page_cache) as crawler, \
                CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", "")) as ch:
            if use_web and profile.website.url:
                for page_meta in profile.website.pages[:12]:
                    page = crawler.fetch(page_meta.url, page_meta.kind, [])  # cached: no request
                    if page is not None:
                        seeds.extend(page.links)
            doc = get_accounts_document(ch, ident.company_number or "", ident.name,
                                        crawler=crawler if use_web else None,
                                        website=profile.website.url, seed_links=seeds,
                                        cache=accounts_cache, progress=step, search=search,
                                        owned=bool(profile.ownership.parents or fin.parent_accounts))
    except InformantError as e:
        fin.notes.append(f"PDF accounts could not be read: {e}")
        emit(progress, "accounts_pdf", "failed", str(e))
        return False
    if doc is not None and doc.parent_statements is not None and fin._parent_statements is None:
        fin._parent_statements = (doc.parent_statements, doc.url)
    if doc is None or not doc.pages:
        fin.notes.extend(doc.notes if doc else [])
        emit(progress, "accounts_pdf", "failed", doc.notes[-1] if doc and doc.notes else "Nothing to read")
        return False

    step(f"Reading figures from {len(doc.pages)} page(s) of the "
         + ("annual report" if doc.method == "annual_report" else "scanned filing"))
    complete, backend = make_complete(cache=llm_cache)
    result = extract_accounts(ident.name, doc.pages, doc.made_up, complete,
                              max_chars=CLAUDE_MAX_CHARS if backend in CLAUDE_BACKENDS else MAX_CHARS,
                              sector=profile.sector)

    added = 0
    for raw in result.periods:
        try:
            period = FinancialPeriod(**raw, filed_on=doc.filed_on, source_url=doc.url, method=doc.method)
        except ValueError:
            continue
        # The model can take the wrong row or column, so nothing it reads is verified. Exact
        # and checked figures stay; the company's text PDF beats an unverified OCR reading.
        period.unverified = [n for n in PERIOD_FIGURES if getattr(period, n) is not None]
        added += merge_period(fin.periods, period, replace_unverified=doc.method == "annual_report")
    profile.drop_inapplicable_figures()
    fin.principal_activities = fin.principal_activities or result.principal_activities
    fin.auditor = fin.auditor or result.auditor
    fin.ultimate_controlling_party = fin.ultimate_controlling_party or result.ultimate_controlling_party
    fin.smallest_group_parent = fin.smallest_group_parent or result.smallest_group_parent
    fin.largest_group_parent = fin.largest_group_parent or result.largest_group_parent
    fin.document_url = doc.url
    pd = profile.political_donations
    if doc.political_statement and not pd.accounts_statement:
        pd.accounts_statement, pd.accounts_statement_url = doc.political_statement, doc.url
    how = ("the company's annual report" if doc.method == "annual_report"
           else "an OCR of the scanned filing")
    fin.notes = [n for n in fin.notes if "PDF only" not in n]
    if added:  # the OCR rules may have found nothing where the model did
        fin.notes = [n for n in fin.notes if n != NO_SCAN_FIGURES]
    said_tesseract = any("Tesseract" in n for n in fin.notes)
    fin.notes.extend(n for n in doc.notes + result.notes if not (said_tesseract and "Tesseract" in n))
    if added:
        fin.notes.append(f"figures for {added} year(s) added (unverified) by the LLM from {how}, pages "
                         + ", ".join(str(p.number) for p in doc.pages))
    add_evidence(profile, result.findings, result.measures,
                 lambda page: [Source(name="other", url=doc.url)])
    holders = {s.name.lower() for s in profile.funding.shareholders}
    person = person_checker(profile)
    for name, stake in result.shareholders:
        if name.lower() not in holders and not is_person(name, person):
            profile.funding.shareholders.append(
                Shareholder(name=name, stake=stake, sources=[Source(name="other", url=doc.url)]))
            holders.add(name.lower())
    emit(progress, "accounts_pdf", "done", f"{added} year(s) of figures", method=doc.method,
         periods=added, url=doc.url)
    return bool(added or result.principal_activities or result.shareholders or result.findings
                or result.smallest_group_parent or result.largest_group_parent)


def research_ixbrl_parents(profile: CompanyProfile, *, llm_cache: LlmCache | None = None,
                           progress: ProgressFn | None = None) -> None:
    """When the latest accounts are iXBRL and their notes mention group accounts, name the
    parents that draw them up. Says nothing (no events, no model call) otherwise."""
    fin = profile.financials
    if not fin._group_note:
        return
    note, url = fin._group_note
    stage = "accounts_parents"
    emit(progress, stage, "started", "Reading the group accounts note")
    complete, _ = make_complete(cache=llm_cache)
    result = extract_group_parents(profile.identity.name, note, complete)
    fin.smallest_group_parent = result.smallest_group_parent
    fin.largest_group_parent = result.largest_group_parent
    fin.notes.extend(result.notes)
    found = [p.name for p in (fin.smallest_group_parent, fin.largest_group_parent) if p]
    if found:
        fin.notes.append(f"group accounts parent(s) read by the LLM from the accounts note: {url}")
    if result.notes:
        emit(progress, stage, "failed", result.notes[-1])
    else:
        emit(progress, stage, "done", ", ".join(dict.fromkeys(found)) or "No parent named")


def research_reasons(profile: CompanyProfile, *, use_llm: bool = True, accounts_cache=None,
                     llm_cache: LlmCache | None = None, progress: ProgressFn | None = None) -> None:
    """For every PDF-only accounts filing, record why the company says its results changed
    (one Claude call each, cached per document). INFORMANT_REASONS=off turns it off."""
    fin = profile.financials
    stage = "accounts_reasons"
    if not fin._scanned:
        emit(progress, stage, "skipped", "No PDF or ZIP accounts to read")
        return
    if os.environ.get("INFORMANT_REASONS", "on").strip().lower() in _OFF:
        emit(progress, stage, "skipped", "Reading reasons disabled")
        return
    if not use_llm:
        emit(progress, stage, "skipped", "Reading reasons needs an LLM")
        return
    complete, backend = make_complete(cache=llm_cache)
    if backend not in CLAUDE_BACKENDS:  # dozens of pages a filing is too much for a local model
        fin.notes.append("why results changed wasn't read: it needs Claude (Claude Code or the API)")
        emit(progress, stage, "skipped", "Reading reasons needs Claude")
        return
    emit(progress, stage, "started", f"Reading why results changed in {len(fin._scanned)} filing(s)")

    def step(message: str) -> None:
        emit(progress, stage, "progress", message)

    try:
        with CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", "")) as ch:
            filings = [Filing(f.made_up, f.filed_on, f.url, f.meta_url,
                              partial(load_zip if f.esef else load_document, ch, f.meta_url))
                       for f in fin._scanned]
            fin.drivers, fin.accounts_read, notes = read_reasons(
                filings, profile.identity.name, complete, cache=accounts_cache, periods=fin.periods,
                progress=step, names_person=person_checker(profile))
    except InformantError as e:
        fin.notes.append(f"why results changed could not be read: {e}")
        emit(progress, stage, "failed", str(e))
        return
    fin.notes.extend(notes)
    profile.drop_inapplicable_figures()  # a bank's or insurer's reasons lose inapplicable metrics
    emit(progress, stage, "done", f"{len(fin.drivers)} reason(s) from {len(fin.accounts_read)} filing(s)",
         reasons=len(fin.drivers), filings=len(fin.accounts_read))


def research_parent_reasons(profile: CompanyProfile, *, use_llm: bool = True, accounts_cache=None,
                            llm_cache: LlmCache | None = None,
                            progress: ProgressFn | None = None) -> None:
    """Where the parent's group accounts are filed on this company's record, record why the
    parent says the group's results changed, in `parent_drivers` only. INFORMANT_REASONS=off
    turns it off."""
    fin = profile.financials
    stage = "parent_reasons"
    dated = [p for p in fin.parent_accounts if p.period_end and p._meta_url and p.document_url]
    if not dated:
        emit(progress, stage, "skipped", "No parent group accounts to read")
        return
    if os.environ.get("INFORMANT_REASONS", "on").strip().lower() in _OFF:
        emit(progress, stage, "skipped", "Reading reasons disabled")
        return
    if not use_llm:
        emit(progress, stage, "skipped", "Reading reasons needs an LLM")
        return
    complete, backend = make_complete(cache=llm_cache)
    if backend not in CLAUDE_BACKENDS:
        fin.notes.append("the parent's reasons weren't read: that needs Claude (Claude Code or the API)")
        emit(progress, stage, "skipped", "Reading reasons needs Claude")
        return
    chosen = dated[:MAX_PARENT_FILINGS]
    if len(dated) > len(chosen):
        fin.notes.append(f"parent's reasons: only the newest {len(chosen)} of {len(dated)} "
                         "group accounts were read")
    emit(progress, stage, "started", f"Reading the parent's explanations in {len(chosen)} filing(s)")

    def step(message: str) -> None:
        emit(progress, stage, "progress", message)

    try:
        with CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", "")) as ch:
            filings = [Filing(p.period_end, str(p.filed_on or ""), p.document_url, p._meta_url,
                              partial(load_document, ch, p._meta_url))
                       for p in chosen]
            fin.parent_drivers, fin.parent_accounts_read, notes = read_parent_reasons(
                filings, profile.identity.name, complete, cache=accounts_cache, periods=fin.periods,
                previous_names=[n.name for n in profile.identity.previous_names], progress=step,
                names_person=person_checker(profile))
    except InformantError as e:
        fin.notes.append(f"the parent's reasons could not be read: {e}")
        emit(progress, stage, "failed", str(e))
        return
    fin.notes.extend(notes)
    emit(progress, stage, "done",
         f"{len(fin.parent_drivers)} group reason(s) from {len(fin.parent_accounts_read)} filing(s)",
         reasons=len(fin.parent_drivers), filings=len(fin.parent_accounts_read))


def research_wikipedia(profile: CompanyProfile, *, cache: PageCache | None = None,
                       progress: ProgressFn | None = None):
    """Fill profile.wikipedia and return the article as LLM material (or None).
    Wikidata's industries are added to the tags: they're curated facts."""
    ident = profile.identity
    emit(progress, "wikipedia", "started", "Looking up Wikipedia and Wikidata")
    result = fetch_wikipedia(ident.name, ident.company_number, cache=cache)
    profile.wikipedia = result.section
    industries = [i.lower() for i in result.section.industries if i]
    if industries:
        cls = profile.classification
        cls.tags = sorted(set(cls.tags) | set(industries))
        cls.sources.extend(result.section.sources[:1])
    if result.section.title or result.section.wikidata_id:
        emit(progress, "wikipedia", "done", result.section.title or result.section.wikidata_id,
             matched_by=result.section.matched_by, url=result.section.url)
    else:
        emit(progress, "wikipedia", "skipped",
             result.section.notes[-1] if result.section.notes else "Not found")
    return result.material


def research_news(profile: CompanyProfile, *, days: int = DEFAULT_NEWS_DAYS, limit: int = 20,
                  use_llm: bool = True, page_cache: PageCache | None = None,
                  llm_cache: LlmCache | None = None, progress: ProgressFn | None = None) -> None:
    """Fill profile.news: recent headlines naming the company, each judged by the
    LLM (if enabled) for relevance, tone and topic. Never raises for a provider or
    model failure: those become notes."""
    ident = profile.identity
    emit(progress, "news", "started", "Searching recent news")
    with Crawler(cache=page_cache) as robots:  # only used for its robots.txt check
        found = fetch_news(ident.name, ident.website, days=days, limit=limit,
                           cache=page_cache, allowed=robots.allowed)
    section = News(searched_for=found.names, window_days=days, providers=found.providers,
                   notes=list(found.notes), sources=[Source(name="news")])

    judged = {}
    if use_llm and found.articles:
        emit(progress, "news", "progress", f"Judging {len(found.articles)} headlines",
             headlines=len(found.articles))
        complete, _ = make_complete(cache=llm_cache)
        judged, notes = judge_headlines(ident.name, ident.description,
                                        [a.title for a in found.articles], complete)
        section.notes.extend(notes)

    doubtful = 0
    for i, article in enumerate(found.articles):
        verdict = judged.get(i)
        if verdict is not None and not verdict.about_company:
            doubtful += 1
        section.items.append(NewsItem(
            title=article.title, url=article.url, published_at=article.published_at,
            publisher=article.publisher, summary=article.summary,
            sentiment=SENTIMENT_SCORES[verdict.sentiment] if verdict else None,
            topic=verdict.topic if verdict else None,
            provider=article.provider, relevant=verdict.about_company if verdict else None,
            sources=[Source(name="news", url=article.url)]))
    if doubtful:
        section.notes.append(f"{doubtful} headline(s) marked relevant=false: the model judged "
                             "them not to be about this company (kept, as small models misjudge some)")
    profile.news = section
    relevant = sum(1 for n in section.items if n.relevant is not False)
    emit(progress, "news", "done", f"{relevant} article(s)",
         articles=len(section.items), relevant=relevant, providers=found.providers)


def generate_insights(profile: CompanyProfile, *, llm_cache: LlmCache | None = None,
                      progress: ProgressFn | None = None) -> Insights:
    """Insights on a saved profile, on request (one LLM call with the configured model).
    Returns them without saving; `storage.save_insights` writes them into the profile file."""
    emit(progress, "insights", "started", "Writing insights with the LLM")
    complete, _ = make_complete(cache=llm_cache)
    insights = write_insights(profile, complete)
    if insights.summary or insights.items:
        emit(progress, "insights", "done", f"{len(insights.items)} insight(s)", insights=len(insights.items))
    else:
        emit(progress, "insights", "failed", insights.notes[-1] if insights.notes else "no insights written")
    return insights
