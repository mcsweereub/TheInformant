"""Output schema: one CompanyProfile JSON document per company.

This file is the contract with downstream consumers (e.g. a visualisation
program). Rules:
  * Every section is always present, even when empty, so consumers never
    need to check whether a key exists.
  * Every section (and every list item that comes from a different place)
    carries `sources`, saying where and when the data was retrieved.
  * Bump SCHEMA_VERSION whenever a field is renamed/removed or its meaning
    changes. Adding optional fields is a minor bump.
"""

from __future__ import annotations

import builtins
import datetime as dt
from datetime import date, datetime
from typing import Literal, NamedTuple

from pydantic import BaseModel, Field, PrivateAttr, model_validator

from .sectors import NOT_APPLICABLE, Sector, sector_of

SCHEMA_VERSION = "0.28.0"

SourceName = Literal[
    "companies_house",
    "website",
    "news",
    "jobs",
    "llm_extraction",
    "gleif",
    "sec",
    "esef_index",
    "brreg",
    "contracts_finder",
    "find_a_tender",
    "dns",
    "certificates",
    "wayback",
    "electoral_commission",
    "land_registry",
    "other",
]


def utcnow() -> datetime:
    return datetime.now(dt.UTC).replace(microsecond=0)


class Source(BaseModel):
    """Provenance for a piece of data."""

    name: SourceName
    url: str | None = None
    retrieved_at: datetime = Field(default_factory=utcnow)


class Sourced(BaseModel):
    sources: list[Source] = Field(default_factory=list)


# --- identity -------------------------------------------------------------


class PreviousName(BaseModel):
    name: str
    effective_from: date | None = None
    ceased_on: date | None = None


class Identity(Sourced):
    name: str
    company_number: str | None = None
    status: str | None = None  # active, dissolved, liquidation, ...
    company_type: str | None = None  # ltd, plc, llp, ...
    jurisdiction: str | None = None
    incorporated_on: date | None = None
    dissolved_on: date | None = None
    website: str | None = None
    description: str | None = None  # short plain-English summary (LLM, from website)
    previous_names: list[PreviousName] = Field(default_factory=list)
    has_charges: bool | None = None
    has_insolvency_history: bool | None = None


# --- classification -------------------------------------------------------


class SicCode(BaseModel):
    code: str
    description: str | None = None


class Classification(Sourced):
    sic_codes: list[SicCode] = Field(default_factory=list)
    sectors: list[str] = Field(default_factory=list)  # broad, human-friendly
    tags: list[str] = Field(default_factory=list)  # free-form keywords


# --- locations ------------------------------------------------------------


class Location(Sourced):
    kind: Literal["registered_office", "office", "site", "other"] = "other"
    address_lines: list[str] = Field(default_factory=list)
    locality: str | None = None
    region: str | None = None
    postal_code: str | None = None
    country: str | None = None


# --- people (official registries only) ------------------------------------


class Officer(BaseModel):
    """A director/secretary/member from Companies House.

    Deliberately minimal: no addresses or dates of birth are stored.
    """

    name: str
    role: str
    appointed_on: date | None = None
    resigned_on: date | None = None
    occupation: str | None = None
    nationality: str | None = None
    country_of_residence: str | None = None

    @property
    def active(self) -> bool:
        return self.resigned_on is None


class SignificantControl(BaseModel):
    """A person or entity with significant control (PSC)."""

    name: str
    kind: str  # individual / corporate-entity / legal-person ...
    natures_of_control: list[str] = Field(default_factory=list)
    notified_on: date | None = None
    ceased_on: date | None = None
    nationality: str | None = None
    country_of_residence: str | None = None


class People(Sourced):
    officers: list[Officer] = Field(default_factory=list)
    significant_control: list[SignificantControl] = Field(default_factory=list)


# --- filings & financials -------------------------------------------------


class Filing(BaseModel):
    date: dt.date | None = None
    category: str | None = None  # accounts, confirmation-statement, officers...
    type: str | None = None  # form code, e.g. AA, CS01
    description: str | None = None
    document_url: str | None = None


class Compliance(BaseModel):
    accounts_next_due: date | None = None
    accounts_overdue: bool | None = None
    last_accounts_made_up_to: date | None = None
    last_accounts_type: str | None = None  # micro-entity, small, full, ...
    confirmation_statement_next_due: date | None = None
    confirmation_statement_overdue: bool | None = None


class Filings(Sourced):
    compliance: Compliance = Field(default_factory=Compliance)
    recent: list[Filing] = Field(default_factory=list)


PERIOD_FIGURES = ("turnover", "total_income", "insurance_revenue", "gross_written_premiums",
                  "customer_deposits", "gross_profit", "operating_profit", "profit_before_tax", "profit_loss",
                  "fixed_assets", "current_assets", "debtors", "cash", "net_current_assets",
                  "total_assets_less_current_liabilities", "net_assets", "equity", "total_assets",
                  "employees", "charity_income", "charity_net_income")
# What a charity's figures must never be shown as.
_TRADING_FIGURES = ("turnover", "gross_profit", "operating_profit", "profit_before_tax", "profit_loss")


class FinancialPeriod(BaseModel):
    """One accounting period, from the filed accounts or the company's annual report.

    Small companies often don't file a profit and loss account, so turnover and
    profit are frequently absent while the balance-sheet figures are present.
    Banks and insurers have no turnover or cash here; they have their own top lines
    (see sectors.py). All profit figures are statutory, never "adjusted" or "underlying".
    """

    period_end: date
    period_start: date | None = None
    currency: str = "GBP"
    # profit and loss
    turnover: float | None = None
    total_income: float | None = None  # banks: income after interest paid, not gross "revenue"
    insurance_revenue: float | None = None  # insurers reporting under IFRS 17 (from 2023)
    gross_written_premiums: float | None = None  # insurers: a different measure from the above
    # Charities, from the Total column of the Statement of Financial Activities. Income is all
    # that was received (donations and grants too): not turnover. Net income is income less
    # expenditure, negative when more was spent: not a profit before tax.
    charity_income: float | None = None
    charity_net_income: float | None = None
    gross_profit: float | None = None
    operating_profit: float | None = None
    profit_before_tax: float | None = None
    profit_loss: float | None = None  # profit (or loss) for the period, after tax
    # balance sheet
    fixed_assets: float | None = None
    current_assets: float | None = None
    debtors: float | None = None
    cash: float | None = None
    net_current_assets: float | None = None
    total_assets_less_current_liabilities: float | None = None
    net_assets: float | None = None
    equity: float | None = None
    total_assets: float | None = None
    customer_deposits: float | None = None  # banks
    employees: int | None = None  # average number during the period
    filed_on: date | None = None  # when the accounts these figures came from were filed
    source_url: str | None = None
    # How the figures were read: "ixbrl" (exact tagged figures), "annual_report" (the
    # company's own text PDF, read by the LLM) or "ocr" (a scanned filing, read by OCR;
    # digit errors are possible). Where a year combines sources, this is the main one.
    method: Literal["ixbrl", "annual_report", "ocr"] | None = None
    # Names of the figures above that no check confirmed: they may be wrong. Show them
    # marked, and don't draw conclusions from them.
    unverified: list[str] = Field(default_factory=list)
    # Names of the figures above that no line of the accounts prints: added up from the
    # statement's rows (a statutory bank's total income, or equity). Label them so.
    calculated: list[str] = Field(default_factory=list)
    # Names of the figures above that were read from pages (a scan or a PDF), not from
    # tagged data, whether or not they passed a check. A tagged ("ixbrl") year can hold some.
    from_pages: list[str] = Field(default_factory=list)

    def verified(self) -> FinancialPeriod:
        """A copy with the unverified figures removed, for anything that acts on figures."""
        return self.model_copy(update=dict.fromkeys(self.unverified))


class ScannedFiling(NamedTuple):
    made_up: date
    filed_on: str | None
    url: str  # public page for the source link
    meta_url: str  # document metadata URL: downloads it, and keys the cache
    # A ZIP (ESEF) filing, not a scan: listed for its text only, its figures come from tags.
    esef: bool = False
    group: bool = False  # Companies House lists it as group accounts


class Citation(BaseModel):
    source: str  # the accounts document's page on Companies House
    quote: str  # verbatim from the document
    page: int | None = None  # page of that PDF, set by code from where the quote matched
    verified: bool = False  # set by code, never by the model
    checked_against: Literal["source_text"] | None = None


class Driver(BaseModel):
    """Why a figure changed, as the company explains it, with a checked quote."""

    period_end: date  # the year explained
    metrics: list[str] = Field(default_factory=list)  # FinancialPeriod fields; empty: not one of them
    measure: str  # the company's own name for what it explains
    direction: Literal["up", "down", "mixed", "context"]
    from_value: str | None = None  # as printed
    to_value: str | None = None  # as printed
    explanation: str
    cause: Literal["company", "outside", "mixed", "perimeter", "calendar"]
    citations: list[Citation] = Field(default_factory=list)
    confidence: Literal["stated", "inferred"] = "stated"
    verified: bool = False


class AccountsRead(BaseModel):
    """A filing that was read for reasons. A year here with no Driver is one the accounts
    give no reason for (or, if `dropped`, none that could be checked)."""

    period_end: date
    url: str
    method: Literal["text", "ocr"]
    pages: int  # narrative pages read
    dropped: int = 0  # reasons that failed a check


class ParentAccounts(BaseModel):
    """A parent company's group accounts, filed on this company's own record (filing type
    PARENT_ACC, usually so that this company can skip its own audit). Everything in the
    document is about the parent's group: never treat it as this company's."""

    period_end: date | None = None  # None: the register's description gave no date
    filed_on: date | None = None
    description: str | None = None  # as the register words it
    pages: int | None = None
    document_url: str | None = None
    # Document metadata URL, to download it. Not part of the output.
    _meta_url: str | None = PrivateAttr(default=None)


class ParentDriver(BaseModel):
    """Why the parent says results changed, from its group accounts filed on this company's
    record. A separate type from Driver on purpose: it has no `metrics`, so it can never be
    attached to one of this company's figures."""

    # Who the words are about. subsidiary: they name this company. segment: a division the
    # report says this company is part of. group: everything else.
    scope: Literal["group", "segment", "subsidiary"]
    part: str | None = None  # the division, region or business the words are about, if not all of it
    parent_name: str | None = None  # None: not found in the text
    parent_number: str | None = None
    currency: str | None = None  # of the group accounts
    filing_period_end: date | None = None  # this company's year the filing was made for
    period_end: date  # the group's year explained
    measure: str
    direction: Literal["up", "down", "mixed", "context"]
    from_value: str | None = None  # the group's figures, as printed
    to_value: str | None = None
    explanation: str
    cause: Literal["company", "outside", "mixed", "perimeter", "calendar"]
    citations: list[Citation] = Field(default_factory=list)
    # For scope segment: the words that place this company in the division.
    membership: Citation | None = None
    # Which way this company's own figure of the same name moved in the same year, if held.
    own_direction: Literal["up", "down"] | None = None


class GroupParent(BaseModel):
    """A parent whose group accounts include the company, as its accounts notes name it."""

    name: str
    registered_office: str | None = None  # or just the country, whichever the note gives
    copies_from: str | None = None  # where its group accounts can be obtained


class Financials(Sourced):
    """Figures from filed accounts, newest period first. Apart from `parent_accounts`,
    `parent_drivers` and `parent_accounts_read`, everything here is the company's own."""

    periods: list[FinancialPeriod] = Field(default_factory=list)
    # How the newest accounts were filed. "esef": a listed company's ZIP, an annual report
    # with tagged figures.
    latest_filing_format: Literal["ixbrl", "pdf", "esef"] | None = None
    principal_activities: str | None = None  # as stated in the accounts
    auditor: str | None = None
    ultimate_controlling_party: str | None = None  # as stated in the accounts
    # Also as stated in the accounts: who draws up the group accounts that include the company.
    smallest_group_parent: GroupParent | None = None
    largest_group_parent: GroupParent | None = None
    document_url: str | None = None  # the document the PDF figures came from
    notes: list[str] = Field(default_factory=list)  # e.g. accounts filed as PDF only
    drivers: list[Driver] = Field(default_factory=list)  # newest year first
    accounts_read: list[AccountsRead] = Field(default_factory=list)  # filings read for reasons
    parent_accounts: list[ParentAccounts] = Field(default_factory=list)  # newest year first
    parent_drivers: list[ParentDriver] = Field(default_factory=list)  # the group's reasons
    parent_accounts_read: list[AccountsRead] = Field(default_factory=list)  # group year ends
    # (statement, document URL) about political donations, found while reading the
    # accounts; the pipeline moves it to political_donations. Not part of the output.
    _political_statement: tuple[str, str | None] | None = PrivateAttr(default=None)
    # (passages about group accounts, document URL) from the latest accounts when they are
    # iXBRL; the pipeline reads the group parents from them. Not part of the output.
    _group_note: tuple[str, str | None] | None = PrivateAttr(default=None)
    # (sentences naming an ultimate parent, document URL) from the latest accounts, for
    # sources/ultimate_parent.py; None when their text wasn't read. Not part of the output.
    _parent_statements: tuple[list[dict], str | None] | None = PrivateAttr(default=None)
    # The accounts filings whose text needs reading (scans, and ESEF ZIPs), newest first,
    # for the scanned-accounts and reasons readers. Not part of the output.
    _scanned: list[ScannedFiling] = PrivateAttr(default_factory=list)


# --- share capital, charges, ownership, related companies, risk ----------------


class CapitalEvent(BaseModel):
    """A share capital filing. An allotment (SH01) means new shares were issued,
    which usually signals a funding round or share scheme."""

    kind: str  # allotment, cancellation, buyback, reduction, subdivision, other
    form: str | None = None  # SH01, SH06, ...
    event_date: date | None = None  # when it happened
    filed_on: date | None = None
    description: str | None = None
    share_capital: float | None = None  # total nominal share capital afterwards
    currency: str | None = None
    document_url: str | None = None


class Capital(Sourced):
    events: list[CapitalEvent] = Field(default_factory=list)  # newest first
    notes: list[str] = Field(default_factory=list)


class Charge(BaseModel):
    """A mortgage or charge: security given to a lender."""

    charge_number: int | None = None
    status: str | None = None  # outstanding, fully-satisfied, part-satisfied
    classification: str | None = None
    created_on: date | None = None
    delivered_on: date | None = None
    satisfied_on: date | None = None
    lenders: list[str] = Field(default_factory=list)  # persons entitled
    particulars: str | None = None
    secured: str | None = None


class Charges(Sourced):
    total: int = 0
    outstanding: int = 0
    satisfied: int = 0
    part_satisfied: int = 0
    items: list[Charge] = Field(default_factory=list)  # newest first, capped
    notes: list[str] = Field(default_factory=list)


class ParentCompany(BaseModel):
    """A corporate owner, from the register of persons with significant control."""

    level: int  # 1 = direct owner, 2 = the owner's owner, ...
    name: str
    company_number: str | None = None  # if registered at Companies House
    controls: str | None = None  # the company one level down that it controls
    natures_of_control: list[str] = Field(default_factory=list)
    legal_form: str | None = None
    country_registered: str | None = None
    status: str | None = None
    notified_on: date | None = None
    is_ultimate: bool = False  # the UK register shows nothing further up (see uk_trail_ends)

    @property
    def uk_trail_ends(self) -> bool:
        """No UK register entry to follow, so who owns this parent is unknown (usually it
        is registered abroad). It is not known to be the top of the chain."""
        return self.is_ultimate and self.company_number is None


class Controller(BaseModel):
    """A person (or non-company body) at the top of an ownership chain, as
    recorded in the official PSC register."""

    name: str
    kind: str
    natures_of_control: list[str] = Field(default_factory=list)
    of_company: str | None = None
    of_company_number: str | None = None


class Ownership(Sourced):
    parents: list[ParentCompany] = Field(default_factory=list)  # ordered by level
    controllers: list[Controller] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RelatedCompany(BaseModel):
    """Another company that shares one or more current officers with this one."""

    company_number: str
    name: str
    status: str | None = None
    shared_officers: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)


class RelatedCompanies(Sourced):
    companies: list[RelatedCompany] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class RiskFlag(BaseModel):
    code: str  # stable identifier, e.g. accounts_overdue
    severity: Literal["info", "warning", "high"]
    message: str
    evidence: str | None = None


class Risk(BaseModel):
    """Signals computed from registry data (no LLM). A flag is a prompt to look
    closer, not a verdict."""

    flags: list[RiskFlag] = Field(default_factory=list)


# --- website --------------------------------------------------------------


class WebPage(BaseModel):
    url: str
    kind: str  # home, about, products, investors, customers, careers, contact, news, other
    status_code: int | None = None
    title: str | None = None
    text_chars: int = 0  # how much readable text the page had
    rendered: bool = False  # loaded with a headless browser (JavaScript-built page)
    fetched_at: datetime | None = None  # when the page was really downloaded
    cached: bool = False  # this run reused a locally cached copy


class StructuredData(BaseModel):
    """Facts the site publishes about itself in machine-readable form (schema.org
    JSON-LD and OpenGraph tags). Exact, and read without an LLM."""

    name: str | None = None
    legal_name: str | None = None
    description: str | None = None
    logo_url: str | None = None
    founding_date: str | None = None
    employees: str | None = None
    vat_id: str | None = None
    parent_organisation: str | None = None
    schema_types: list[str] = Field(default_factory=list)  # e.g. Organization, Bakery


class Wikipedia(Sourced):
    """The company's Wikipedia article and Wikidata facts (organisation facts only;
    founders and other people listed there are not read)."""

    title: str | None = None
    url: str | None = None
    wikidata_id: str | None = None
    matched_by: Literal["company_number", "search"] | None = None  # how the entry was found
    description: str | None = None  # short description, e.g. "bakery chain in the United Kingdom"
    summary: str | None = None  # the article's lead section
    founded: str | None = None  # year
    employees: int | None = None
    employees_as_of: str | None = None  # year of the employee figure
    industries: list[str] = Field(default_factory=list)
    headquarters: str | None = None
    parent_organisation: str | None = None
    stock_listings: list[str] = Field(default_factory=list)  # e.g. "London Stock Exchange: GRG"
    official_websites: list[str] = Field(default_factory=list)
    types: list[str] = Field(default_factory=list)  # e.g. "public company", "bakery"
    references: list[Reference] = Field(default_factory=list)  # the article's cited sources
    notes: list[str] = Field(default_factory=list)


class Reference(BaseModel):
    """One source cited by the Wikipedia article: something to read further."""

    text: str  # the citation as shown, e.g. '"Greggs to open 150 shops". BBC News. 3 March 2024.'
    url: str | None = None  # the cited page, if it's online
    title: str | None = None  # the linked title, when there is one


class Milestone(Sourced):
    """A dated event in the company's history (LLM, checked against the source text)."""

    year: str
    event: str


class FundingRound(Sourced):
    year: str | None = None
    round: str | None = None  # seed, Series A, IPO, private placement...
    amount: str | None = None  # as written in the source, e.g. "£500 million"
    investors: list[str] = Field(default_factory=list)  # organisations


class Shareholder(Sourced):
    """An organisation reported to own shares (funds, companies, governments).
    Individual people are not recorded; registered controllers are in `ownership`."""

    name: str
    stake: str | None = None  # as written, e.g. "25%"


class Funding(BaseModel):
    rounds: list[FundingRound] = Field(default_factory=list)  # oldest first
    shareholders: list[Shareholder] = Field(default_factory=list)


class KeyFact(Sourced):
    text: str


class Finding(Sourced):
    """Something particular to this company that no fixed section covers. The model names the
    topic itself; the quote is checked word for word against the source (schema 0.18.0)."""

    topic: str
    text: str
    why_it_matters: str | None = None
    quote: str


class Measure(Sourced):
    """A figure the company gives about itself, under its own name for it ("covers served",
    "aircraft on lease"). Not from the statutory accounts (schema 0.18.0)."""

    name: str
    value: str  # as written, with its unit
    period: str | None = None
    quote: str


class UserAnswer(BaseModel):
    """What the user said when a lookup asked (schema 0.18.0; see questions.py)."""

    id: str  # "company", "website" or "detail-..."
    question: str
    answer: str
    answered_at: datetime | None = None


class OpenQuestion(BaseModel):
    """Something the sources leave unclear and nobody has answered yet (schema 0.18.0)."""

    id: str
    question: str
    why: str | None = None
    options: list[str] = Field(default_factory=list)


class Customer(Sourced):
    """An organisation named as a customer (LLM, checked against the source text), and
    its Companies House match if it's a UK company."""

    name: str  # as the source names it
    evidence: str | None = None  # how it's mentioned: "case study", "client list"...
    company_number: str | None = None
    registered_name: str | None = None  # the name on the Companies House register
    status: str | None = None  # active, dissolved...
    match: Literal["exact", "likely", "none"] | None = None  # how sure the register match is
    researched: bool = False  # a profile of this customer was built in the same run
    profile_path: str | None = None  # where that profile was saved


class WebMention(BaseModel):
    """A page elsewhere on the web that mentions the company (from web search)."""

    title: str
    url: str
    snippet: str | None = None


class WebMentions(Sourced):
    query: str | None = None
    items: list[WebMention] = Field(default_factory=list)
    searches_used: int = 0  # real API calls this lookup (cached repeats are free)
    notes: list[str] = Field(default_factory=list)


class SitePost(BaseModel):
    """A post from the site's own WordPress feed (news, blog)."""

    title: str
    url: str | None = None
    published_on: date | None = None
    excerpt: str | None = None


class ShopCatalogue(BaseModel):
    """A summary of the site's Shopify product feed."""

    products_listed: int = 0  # products in the feed (the feed lists at most 250)
    product_types: dict[str, int] = Field(default_factory=dict)  # type -> number of products
    vendors: dict[str, int] = Field(default_factory=dict)  # brand -> number of products
    price_min: float | None = None  # in the shop's own currency
    price_max: float | None = None
    newest: list[str] = Field(default_factory=list)  # titles of the newest products


class Website(Sourced):
    url: str | None = None
    structured: StructuredData = Field(default_factory=StructuredData)
    discovered_via: Literal["user", "wikidata", "domain_guess", "search"] | None = None
    confidence: Literal["high", "medium", "low"] | None = None
    verification: list[str] = Field(default_factory=list)  # why we think it's theirs
    title: str | None = None
    meta_description: str | None = None
    pages: list[WebPage] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)  # role addresses only (info@, sales@...)
    phones: list[str] = Field(default_factory=list)
    social_links: dict[str, str] = Field(default_factory=dict)  # company accounts only
    business_model: str | None = None  # B2B / B2C / B2B2C / marketplace ... (LLM)
    target_markets: list[str] = Field(default_factory=list)  # (LLM)
    llm_model: str | None = None  # which model produced the LLM fields, e.g. ollama/gemma4:12b
    # Analytics and tag IDs in the pages (GTM-..., G-..., UA-..., meta-pixel:...). Sites
    # sharing an ID are usually run by the same organisation (see index.json).
    analytics_ids: list[str] = Field(default_factory=list)
    posts: list[SitePost] = Field(default_factory=list)  # newest first, from /wp-json
    shop: ShopCatalogue | None = None  # from /products.json, for Shopify sites
    notes: list[str] = Field(default_factory=list)  # skipped pages, blocks, warnings


# --- sections filled by later stages --------------------------------------


class Product(Sourced):
    name: str
    description: str | None = None
    category: str | None = None


class NewsItem(Sourced):
    title: str
    url: str
    published_at: datetime | None = None
    publisher: str | None = None
    summary: str | None = None  # the feed's short snippet, never the article text
    sentiment: float | None = None  # -1.0 (negative), 0.0 (neutral), 1.0 (positive); LLM
    topic: str | None = None  # kind of story, from a fixed list (LLM)
    provider: str | None = None  # which news source returned it: bing, gdelt, guardian
    # False when the LLM thinks the headline isn't really about this company (it only
    # shares the name, or mentions it in passing). Kept rather than dropped, because
    # small models misjudge some genuine stories; consumers can filter on it.
    relevant: bool | None = None


class News(Sourced):
    """Recent headlines that name the company, newest first. Items with
    relevant=False are doubtful (see NewsItem.relevant)."""

    items: list[NewsItem] = Field(default_factory=list)
    searched_for: list[str] = Field(default_factory=list)  # names used in the search
    window_days: int | None = None
    providers: list[str] = Field(default_factory=list)  # sources that answered
    notes: list[str] = Field(default_factory=list)


class JobPosting(Sourced):
    title: str
    department: str | None = None
    location: str | None = None
    url: str | None = None
    posted_at: date | None = None


class Hiring(Sourced):
    """Open roles from the company's public job board (Greenhouse, Lever, Workable,
    Ashby, SmartRecruiters or Recruitee). Titles, teams and places only: no people."""

    provider: str | None = None  # greenhouse, lever, workable, ashby, smartrecruiters, recruitee
    board_url: str | None = None
    found_via: Literal["website", "name"] | None = None  # linked from the site, or found by name
    total: int = 0  # open roles on the board (open_roles may be capped)
    departments: dict[str, int] = Field(default_factory=dict)  # department -> open roles
    locations: dict[str, int] = Field(default_factory=dict)  # location -> open roles
    open_roles: list[JobPosting] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --- other registers and public records ---------------------------------------


class LeiEntity(BaseModel):
    lei: str
    name: str
    country: str | None = None  # of its legal address
    company_number: str | None = None  # when registered at Companies House
    # Otherwise its number on its own register, and GLEIF's code for that register (RA...).
    register_number: str | None = None
    registration_authority: str | None = None


class UltimateParent(Sourced):
    """The company at the top of the group, and where that was read."""

    status: Literal["identified", "not_identified"] | None = None  # None: not looked for
    name: str | None = None
    country: str | None = None  # two-letter code; None: not stated
    found_in: Literal["accounts", "psc", "gleif"] | None = None
    evidence: str | None = None  # the accounts' sentence, or what the register shows
    notes: list[str] = Field(default_factory=list)


class ParentRef(BaseModel):
    """An overseas parent, and which record named it."""

    name: str
    country: str  # two-letter code
    relation: str  # e.g. "smallest group in the accounts note"
    lei: str | None = None
    register_number: str | None = None
    registration_authority: str | None = None


class GroupYear(BaseModel):
    """One year of a parent's consolidated accounts: the whole GROUP's figures, never this
    company's. Full units of `currency`; not converted."""

    parent_name: str
    period_end: date
    currency: str
    standard: str  # "US GAAP", "IFRS" or "Norwegian GAAP"
    scope: Literal["group"] = "group"
    turnover: float | None = None
    operating_profit: float | None = None
    profit_before_tax: float | None = None
    profit_after_tax: float | None = None
    total_equity: float | None = None
    total_assets: float | None = None
    cash: float | None = None
    concepts: dict[str, str] = Field(default_factory=dict)  # figure -> the source's own name for it
    source_url: str | None = None


class GroupDocument(BaseModel):
    title: str
    url: str
    period_end: date | None = None
    annual: bool = True  # False: may be an interim report


class OverseasParentAccounts(Sourced):
    """The consolidated accounts of the company's overseas parent (SEC, filings.xbrl.org or
    Norway's register). Everything here is about the parent's group."""

    # None: no overseas parent is known. "unchecked": a source couldn't be asked.
    status: Literal["found", "not_found", "unchecked"] | None = None
    parent: ParentRef | None = None
    matched_name: str | None = None  # as the source that had the accounts names it
    years: list[GroupYear] = Field(default_factory=list)  # newest first
    documents: list[GroupDocument] = Field(default_factory=list)  # annual reports, to read
    # Why results changed, as the parent says in its newest annual report. A year in
    # reasons_read with no reason is one the report gives none for.
    reasons: list[ParentDriver] = Field(default_factory=list)
    reasons_read: list[AccountsRead] = Field(default_factory=list)
    # The report marks no pages: a citation's page is a section number cut by this program.
    pages_are_sections: bool = False
    register_url: str | None = None
    ambiguous: list[str] = Field(default_factory=list)  # look-alikes, none of them chosen
    notes: list[str] = Field(default_factory=list)


class LegalEntity(Sourced):
    """The company's Legal Entity Identifier (LEI) record from GLEIF, the global register
    of legal entities used in financial reporting. Lists organisations only: when the
    owners are people, GLEIF records only that fact (parent_exception NATURAL_PERSONS)."""

    lei: str | None = None
    matched_by: Literal["company_number", "name"] | None = None
    legal_name: str | None = None
    other_names: list[str] = Field(default_factory=list)  # trading or previous names
    entity_status: str | None = None  # ACTIVE or INACTIVE
    registration_status: str | None = None  # ISSUED, LAPSED (not renewed), RETIRED...
    first_registered: date | None = None
    next_renewal: date | None = None
    headquarters: str | None = None  # city, country
    direct_parent: LeiEntity | None = None
    ultimate_parent: LeiEntity | None = None
    parent_exception: str | None = None  # why no parent is reported, e.g. NON_CONSOLIDATING
    subsidiaries: list[LeiEntity] = Field(default_factory=list)  # direct children, capped
    subsidiaries_total: int = 0
    isins: list[str] = Field(default_factory=list)  # securities it has issued (capped)
    bic: list[str] = Field(default_factory=list)  # bank identifier codes
    notes: list[str] = Field(default_factory=list)


class PublicContract(Sourced):
    """A UK public-sector contract awarded to the company (Contracts Finder, Find a Tender)."""

    title: str
    buyer: str | None = None  # the public body
    value: float | None = None  # awarded value in GBP
    value_includes_vat: bool = False  # only a VAT-inclusive figure was published
    awarded_on: date | None = None
    start: date | None = None
    end: date | None = None
    category: str | None = None  # CPV description, e.g. "IT services"
    region: str | None = None
    # Suppliers named on the award. Above 1 it's a framework or shared award, and the
    # value is the whole award's, not this company's share.
    suppliers: int = 1
    url: str | None = None
    # Find a Tender's stable id for the award (ocid/award id): its notice link changes as
    # later notices are published.
    reference: str | None = None


class PublicContracts(Sourced):
    searched_for: str | None = None
    found: int = 0  # awards naming the company (items may be capped)
    sole_supplier_value: float | None = None  # total of the awards it won alone
    top_buyers: dict[str, int] = Field(default_factory=dict)  # buyer -> awards
    items: list[PublicContract] = Field(default_factory=list)  # newest first
    notes: list[str] = Field(default_factory=list)


class PoliticalDonation(Sourced):
    """A donation the company made, from the Electoral Commission's register."""

    recipient: str  # the party, campaign group or politician (public figures) who received it
    recipient_type: str  # "Political Party", "MP - Member of Parliament", "Permitted Participant"...
    to_individual: bool = False  # the recipient is a person (an MP, candidate...)
    accounting_unit: str | None = None  # the part of the party, e.g. "Central Party" or a constituency
    value: float  # GBP
    accepted_on: date | None = None
    donation_type: str | None = None  # Cash, Non Cash...
    nature: str | None = None  # for non-cash donations, e.g. Travel, Sponsorship
    sponsorship: bool = False
    register_name: str | None = None  # the register: Great Britain or Northern Ireland
    reference: str  # the register's own reference, e.g. C0841869
    matched_by: Literal["company_number", "name"] = "company_number"
    url: str | None = None


class PoliticalDonations(Sourced):
    searched_for: list[str] = Field(default_factory=list)  # names searched (current, previous)
    found: int = 0
    total_value: float | None = None
    by_recipient: dict[str, float] = Field(default_factory=dict)  # recipient -> total GBP
    first_donation: date | None = None
    last_donation: date | None = None
    items: list[PoliticalDonation] = Field(default_factory=list)  # newest first, capped
    # Donations by other UK companies in the group (parents, subsidiaries), each matched on
    # its own company number; only those that donated are listed.
    group: list[GroupDonations] = Field(default_factory=list)
    group_searched: list[str] = Field(default_factory=list)  # "NAME (number, relation)"
    # What the latest accounts say about political donations (directors' report): companies
    # giving over 2,000 GBP a year must disclose it. Quoted, not interpreted.
    accounts_statement: str | None = None
    accounts_statement_url: str | None = None
    notes: list[str] = Field(default_factory=list)


class GroupDonations(Sourced):
    name: str
    company_number: str
    relation: Literal["parent", "subsidiary"]
    found: int = 0
    total_value: float | None = None
    by_recipient: dict[str, float] = Field(default_factory=dict)
    first_donation: date | None = None
    last_donation: date | None = None
    items: list[PoliticalDonation] = Field(default_factory=list)  # newest first, capped


class Domain(Sourced):
    """Signals from the website's domain: public DNS records (email provider, services the
    domain is verified with), certificate transparency logs (subdomains, other domains on
    the same certificates) and the Wayback Machine (how long the site has existed)."""

    name: str | None = None
    email_provider: str | None = None  # from the MX records, e.g. Microsoft 365
    email_services: list[str] = Field(default_factory=list)  # allowed to send its email (SPF)
    verified_services: list[str] = Field(default_factory=list)  # domain-verification TXT records
    email_security: list[str] = Field(default_factory=list)  # e.g. "DMARC policy: reject"
    subdomains: list[str] = Field(default_factory=list)
    other_domains: list[str] = Field(default_factory=list)  # on the same certificates
    first_archived: date | None = None  # oldest Wayback Machine snapshot
    last_archived: date | None = None
    notes: list[str] = Field(default_factory=list)


class CoOwner(BaseModel):
    name: str
    company_number: str | None = None  # Companies House number only (never a foreign one)
    category: str | None = None  # e.g. "Limited Company or Public Limited Company"
    country: str | None = None  # country of incorporation, for overseas companies


class PropertyTitle(BaseModel):
    """A registered title (land or building) in England and Wales owned by the company,
    from HM Land Registry's "UK companies that own property" dataset."""

    title_number: str
    tenure: str | None = None  # Freehold / Leasehold
    address: str | None = None
    district: str | None = None
    county: str | None = None
    region: str | None = None
    postcode: str | None = None
    multiple_addresses: bool = False  # the title covers more addresses than shown
    price_paid: float | None = None  # GBP, when the register records one
    owner_since: date | None = None  # "Date Proprietor Added"
    owner_address: str | None = None  # the company's address on the title (for notices)
    co_owners: list[CoOwner] = Field(default_factory=list)  # other organisations on the title
    matched_by: Literal["company_number", "name"] = "company_number"
    # "ccod" = UK companies dataset, "ocod" = overseas companies dataset
    dataset: Literal["ccod", "ocod"] = "ccod"


class GroupProperty(BaseModel):
    """Titles owned by another company in the group. UK companies are matched on their
    Companies House number; overseas ones (from the overseas companies dataset) on their
    exact name, with the country of incorporation checked when both records give one."""

    name: str
    company_number: str | None = None  # None for an overseas company not registered here
    relation: Literal["parent", "subsidiary"]
    dataset: Literal["ccod", "ocod"] = "ccod"
    country: str | None = None  # country of incorporation (overseas companies)
    matched_by: Literal["company_number", "name"] = "company_number"
    titles: int = 0
    freehold: int = 0
    leasehold: int = 0
    total_price_paid: float | None = None
    regions: dict[str, int] = Field(default_factory=dict)


class PropertyHoldings(Sourced):
    """Land and buildings in England and Wales registered to the company. The dataset covers
    titles owned by companies and other organisations only, never private individuals.
    Prices are what was paid when the company was registered as owner (often blank), not
    current values."""

    dataset: str | None = None  # file the local copy was built from, e.g. CCOD_FULL_2026_11.zip
    data_as_of: date | None = None  # when HM Land Registry published that data
    # the overseas companies dataset, when it was searched (overseas group companies, or
    # the company itself when it is an overseas company registered here: FC/OE numbers)
    overseas_dataset: str | None = None
    overseas_data_as_of: date | None = None
    found: int = 0
    freehold: int = 0
    leasehold: int = 0
    total_price_paid: float | None = None  # sum of the recorded prices
    priced_titles: int = 0  # how many titles have a recorded price
    regions: dict[str, int] = Field(default_factory=dict)  # region -> titles
    first_acquired: date | None = None
    last_acquired: date | None = None
    items: list[PropertyTitle] = Field(default_factory=list)  # newest first, capped
    group: list[GroupProperty] = Field(default_factory=list)  # only companies owning titles
    group_searched: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --- generated insights (schema 0.17.0) -----------------------------------------------------

InsightTopic = Literal["overview", "financials", "ownership", "relationships", "risk", "market",
                       "public_records", "distinctive", "data_quality"]


class Insight(BaseModel):
    """One observation drawn from the rest of the profile (LLM, on request)."""

    topic: InsightTopic = "overview"
    title: str
    detail: str
    tone: Literal["positive", "neutral", "concern"] = "neutral"


class Insights(BaseModel):
    """Insights written on request from the saved profile (never during a lookup). Organisation
    facts only: the prompt forbids naming individuals and answers that do are dropped."""

    generated_at: datetime | None = None
    model: str | None = None  # e.g. ollama/qwen3:4b
    based_on: datetime | None = None  # generated_at of the profile they were written from
    summary: str | None = None
    items: list[Insight] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)  # what would be worth checking next
    notes: list[str] = Field(default_factory=list)  # dropped answers, failures


# --- top level ------------------------------------------------------------


class CompanyProfile(BaseModel):
    schema_version: str = SCHEMA_VERSION
    generated_at: datetime = Field(default_factory=utcnow)
    query: str

    identity: Identity
    classification: Classification = Field(default_factory=Classification)
    locations: list[Location] = Field(default_factory=list)
    people: People = Field(default_factory=People)
    filings: Filings = Field(default_factory=Filings)
    financials: Financials = Field(default_factory=Financials)
    capital: Capital = Field(default_factory=Capital)
    charges: Charges = Field(default_factory=Charges)
    ownership: Ownership = Field(default_factory=Ownership)
    related_companies: RelatedCompanies = Field(default_factory=RelatedCompanies)
    risk: Risk = Field(default_factory=Risk)
    wikipedia: Wikipedia = Field(default_factory=Wikipedia)
    website: Website = Field(default_factory=Website)
    products: list[Product] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    news: News = Field(default_factory=News)
    history: list[Milestone] = Field(default_factory=list)  # oldest first
    key_facts: list[KeyFact] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    measures: list[Measure] = Field(default_factory=list)
    answers: list[UserAnswer] = Field(default_factory=list)
    open_questions: list[OpenQuestion] = Field(default_factory=list)
    funding: Funding = Field(default_factory=Funding)
    web_mentions: WebMentions = Field(default_factory=WebMentions)
    customers: list[Customer] = Field(default_factory=list)
    hiring: Hiring = Field(default_factory=Hiring)
    lei: LegalEntity = Field(default_factory=LegalEntity)
    ultimate_parent: UltimateParent = Field(default_factory=UltimateParent)
    overseas_parent: OverseasParentAccounts = Field(default_factory=OverseasParentAccounts)
    public_contracts: PublicContracts = Field(default_factory=PublicContracts)
    political_donations: PoliticalDonations = Field(default_factory=PoliticalDonations)
    domain: Domain = Field(default_factory=Domain)
    property: PropertyHoldings = Field(default_factory=PropertyHoldings)
    insights: Insights = Field(default_factory=Insights)

    @builtins.property  # the `property` field above hides the builtin
    def sector(self) -> Sector | None:
        """"bank" or "insurer" by SIC code; None for every other company."""
        return sector_of(s.code for s in self.classification.sic_codes)

    @builtins.property
    def charity(self) -> bool:
        """Whether any year's figures came from a Statement of Financial Activities."""
        return any(p.charity_income is not None or p.charity_net_income is not None
                   for p in self.financials.periods)

    @model_validator(mode="after")
    def drop_inapplicable_figures(self) -> CompanyProfile:
        """Remove figures that don't apply to this kind of company, such as a bank's
        turnover. Runs when a saved profile is loaded, and the pipeline calls it again
        after each step that adds figures."""
        fin = self.financials
        drop = NOT_APPLICABLE[self.sector]
        version = tuple(int(x) for x in self.schema_version.split(".")[:2])
        # Before 0.19, figures read from PDFs had no check and weren't marked.
        if version < (0, 19):
            for period in fin.periods:
                if period.method in ("ocr", "annual_report"):
                    period.unverified = [n for n in PERIOD_FIGURES if getattr(period, n) is not None]
        # Before 0.26, from_pages wasn't recorded. All of a scanned or PDF year came from pages;
        # in a tagged year only the unverified figures are known to have.
        if version < (0, 26):
            for period in fin.periods:
                known = ([n for n in PERIOD_FIGURES if getattr(period, n) is not None]
                         if period.method in ("ocr", "annual_report") else period.unverified)
                period.from_pages += [n for n in known if n not in period.from_pages]
        for driver in fin.drivers:  # a bank's "revenue" is not a charted turnover
            driver.metrics = [m for m in driver.metrics if m not in drop]
        if any(p.turnover is not None for p in fin.periods):  # a later step found one
            fin.notes = [n for n in fin.notes if not n.startswith("no turnover figure")]
        for period in fin.periods:
            for name in drop:
                setattr(period, name, None)
            period.unverified = [n for n in period.unverified if n not in drop]
            period.calculated = [n for n in period.calculated if n not in drop]
            period.from_pages = [n for n in period.from_pages if n not in drop]
            # Total equity is shown from net_assets; some filings only tag it as equity.
            if self.sector and period.net_assets is None and period.equity is not None:
                period.net_assets = period.equity
                for names in (period.unverified, period.calculated, period.from_pages):
                    if "equity" in names:
                        names.append("net_assets")
        if self.sector:
            fin.notes = [n for n in fin.notes if not n.startswith("no turnover figure")]
        if self.charity:
            self._drop_charity_trading_figures()
        return self

    def _drop_charity_trading_figures(self) -> None:
        """A figure read from a charity's PDF as turnover or profit is its income or net income
        under the wrong name. Tagged (iXBRL) figures are the filer's own labelling and stay,
        except in a year that has the charity's figures."""
        fin = self.financials
        for period in fin.periods:
            if period.method == "ixbrl" and period.charity_income is None \
                    and period.charity_net_income is None:
                continue
            for name in _TRADING_FIGURES:
                setattr(period, name, None)
            period.unverified = [n for n in period.unverified if n not in _TRADING_FIGURES]
            period.calculated = [n for n in period.calculated if n not in _TRADING_FIGURES]
            period.from_pages = [n for n in period.from_pages if n not in _TRADING_FIGURES]
        for driver in fin.drivers:
            driver.metrics = [m for m in driver.metrics if m not in _TRADING_FIGURES]
        fin.notes = [n for n in fin.notes if not n.startswith("no turnover figure")]

    def to_json(self) -> str:
        return self.model_dump_json(indent=2)
