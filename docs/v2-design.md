# The Informant v2: design

Status: proposal, 2026-12-19. No code has changed yet. The build plan in section 9 runs in
stages, and each stage ships and is tested on its own.

Scope: TheInformant (this repo, the Python library and CLI) and TheInformantGUI (pywebview +
React + FastAPI). Where a change lands in the GUI repo, it's marked **[GUI]**.

---

## 1. Why v2

v1 was built so that a small local model (qwen3:4b on a CPU-only laptop) could do the LLM work.
That shaped everything, and it shows in five complaints:

| # | Complaint | What causes it in v1 |
|---|-----------|----------------------|
| 1 | **Input is over-distilled.** Unusual websites and information get dropped or squashed. | `llm/budget.py` cuts each page to a fair share of 60k characters (28k for Ollama). Repeated lines are removed and long pages are cut off. The crawler reads at most 8 pages. News article text is never downloaded. Insights (`llm/insights.py`) see only a "brief" of labelled one-line facts, never the source text. |
| 2 | **Output is rigid.** Insights that only apply to one company don't stand out, or don't appear at all. | The LLM fills a fixed schema (`llm/prompts.py`: a fixed list of sectors and business models, plus products, history, funding, key facts). Insights are capped at 8 and must use one of 8 fixed topics. |
| 3 | **Financials are short and unexplained.** | `sources/companies_house/accounts.py` reads only `MAX_FILINGS = 3` filings (about 4 years). Nothing links a change in the figures to a reason. The narrative in the accounts (strategic report, directors' report) is read only to find the political-donations statement. |
| 4 | **Website and article lookup is weak.** | Website discovery relies on Wikidata, domain guessing and a 4-search Tavily budget. Articles appear only as headlines and snippets. |
| 5 | **No per-lookup control over how information is gathered.** | Options are spread across `research_company` keyword arguments, environment variables and CLI flags. The GUI shows three toggles (LLM, Website, Web search) and a model picker. |

**What stays.** The verified registry and fact layer is good: figures come from iXBRL tags or
are checked against the document, every list item is grounded in the source text, every section
has `sources`, and change tracking and the relationship graph are built on it. v2 keeps all of it
and builds on top. Nothing in v2 is allowed to overwrite a verified fact with an LLM-written one.

## 2. Goals and non-goals

**Goals**

1. A **source-cited analysis layer**, written by Claude, that reads the full raw text of every
   source (not a summary of it). Every claim in it points to a stored source and a verbatim quote,
   and code checks that quote.
2. **Dynamic sections chosen per company**: Claude decides which sections a company deserves (for
   example "Regulatory capital" for a bank, "Franchise model" for a franchisor), within a small
   set of display blocks the GUI knows how to draw.
3. **Full financial history** (default 10 years, or as far back as the filings go), with the
   material year-on-year changes **annotated with reasons**, cited from the accounts' own
   narrative, the news and other sources.
4. A **"Claude research" mode**: Claude uses web search and browsing to find and read sources,
   alongside the existing lookup. What Claude's browsing returns is stored and cited directly
   (decision D4). Because Claude Code's WebFetch hands back a model's reading of a page, not the
   page itself, those citations are labelled "checked against Claude's reading" rather than
   "checked against the source" (decision D9).
5. **Per-lookup options**, picked at lookup time: sources, method, depth, local or Claude, and a
   spending cap. Presets make the common choices one click.
6. **Cost and usage shown per lookup**: an estimate before the run, and the actual figure
   afterwards, stored in the profile.

**Non-goals (for v2)**

- Rewriting the backend in Rust. See decision D1: a lookup is a short-lived job that spends its
  time waiting on the network and the LLM, not an always-on process.
- Profiling individual people. The v1 rule stays: people appear only as the registry records them,
  and the analysis refers to roles, not names. (See open question Q1.)
- Real-time monitoring or alerts.
- A separate vector database or retrieval system. With 1M-token context windows, the evidence
  for one company fits in a single request (section 7).

## 3. Shape of v2 in one picture

```
            ┌──────────────────────── LookupOptions (preset + overrides) ────────────────────────┐
            │                                                                                    │
  query ──► 1 Registry facts ──► 2 Gather sources ──► 3 Claude research (optional) ──► 4 Evidence store
            (Companies House,     (website, Wikipedia,   (Claude searches & browses;      (full raw text,
             iXBRL, GLEIF, ...)    news, public records,  its readings are stored          content-hashed,
             UNCHANGED             PDFs, article text)    and cited directly)              numbered S1..Sn)
                                                                                                │
            ┌───────────────────────────────────────────────────────────────────────────────────┘
            ▼
  5 Fact extraction (v1, local or Claude) ──► 6 Financial history + change detection (code)
            │                                          │
            ▼                                          ▼
  7 Analysis (Claude: dynamic sections) ◄──── 8 Financial annotations (Claude: reasons per change)
            │
            ▼
  9 Verify (code: quotes, figures, people) ──► 10 Save profile + evidence + usage ledger
```

Steps 1, 2 and 5 are v1 with fewer cuts. Steps 3, 4, 6–9 are new. Steps 7–9 can also run again on a
saved profile without gathering anything ("Re-analyse"), because the evidence is kept on disk.

---

## 4. Data model changes

All changes add to the schema. `SCHEMA_VERSION` goes 0.17 → 0.18, 0.19 … as each stage lands, then
**1.0.0** when v2 is complete. Old profiles still load, because every new section has an empty
default (the existing rule: every section is always present).

### 4.1 Evidence store (new, on disk, next to the profiles)

The analysis can only cite what we have kept, so every source text is stored in full, once.

```
output/
  00502851-greggs-plc.json            # the profile (as now)
  history/00502851/...                # dated snapshots (as now)
  evidence/00502851/
    manifest.json                     # list of EvidenceDoc records (below)
    3f9a…c1.txt                       # full plain text, file name = sha256 of the text
```

```python
class EvidenceDoc(BaseModel):
    id: str                 # "S1", "S2"... stable within one lookup; listed in manifest order
    sha256: str             # names the text file; the same text is stored only once
    kind: Literal["registry_filing", "accounts_narrative", "annual_report", "website_page",
                  "wikipedia", "news_article", "news_headline", "web_page", "public_record",
                  "claude_web_reading", "claude_search_results"]
    text_is: Literal["source_text", "claude_reading"] = "source_text"
                            # "claude_reading" = what Claude Code's WebFetch returned: a model's
                            # reading of the page, not the page itself (see 5.2)
    title: str | None
    url: str | None
    publisher: str | None
    published_at: date | None
    retrieved_at: datetime
    found_by: Literal["lookup", "claude_research", "tavily", "user"]
    grade: Literal["A", "B", "C", "D"]   # see below
    chars: int
    period_end: date | None # for accounts text: which year it describes
```

**Source grades** apply the owner's research standard to the sources a company lookup meets:

| Grade | Sources |
|-------|---------|
| A | Companies House filings and their iXBRL narrative, the company's own annual report, GLEIF, Contracts Finder, the Electoral Commission, HM Land Registry |
| B | The company's own website and press releases, Wikipedia (for its cited facts), regulators' pages |
| C | Established press (named publisher, dated article) |
| D | Blogs, directories, aggregators, search-result snippets (`claude_search_results`) |

**Claude's readings are capped at grade C.** A `claude_web_reading` is graded by the page's domain
as above, then lowered to C if it would be higher: a regulator page read through WebFetch is still
a summary written by a model, so it can't carry the weight of the regulator's own text. Grade A
sources therefore always come from The Informant's own gathering (registry, iXBRL, annual report
PDFs).

The analysis prompt receives the grades. The rule is that a figure or a serious claim (legal
trouble, losses, closures) needs an A/B source or two independent C sources. Otherwise it is
written as "reported by …".

Text stored here is public material kept for personal use. `evidence/` is git-ignored like the
cache, and `informant evidence --prune` removes evidence that no saved profile cites any more.

### 4.2 Lookup options and run record (new)

```python
class LookupOptions(BaseModel):
    preset: Literal["quick", "standard", "deep", "custom"] = "standard"
    sources: SourceToggles            # website, wikipedia, news, news_articles, tavily,
                                      # pdf_accounts, gleif, contracts, donations, property,
                                      # jobs, feeds, domain
    method: Literal["lookup", "claude_research", "both"] = "lookup"
    depth: Literal["quick", "standard", "deep"] = "standard"
    financial_years: int = 10         # 0 = every year on file
    extraction: ModelChoice           # who fills v1's structured fields (local or Claude)
    analysis: ModelChoice | None      # who writes the analysis; None = no analysis
    budget_usd: float | None = 1.00   # hard cap for this lookup's Claude spend
    max_pages: int | None = None      # None = what the depth implies
```

`research_company(query, options=LookupOptions(...))` replaces the 18 keyword arguments. The old
keyword arguments keep working for a release and are translated into an options object, so the
GUI and other callers don't break.

The options used, plus what actually happened, are saved in the profile:

```python
class RunRecord(BaseModel):
    options: LookupOptions
    started_at: datetime; finished_at: datetime
    stages: list[StageTiming]          # name, seconds, status
    usage: list[UsageLine]             # one per LLM call / search (below)
    estimate_usd: float | None         # what we predicted before starting
    total_usd: float | None            # sum of usage lines (None for plan-only runs)
    notes: list[str]

class UsageLine(BaseModel):
    stage: str                         # "extract", "analysis", "fin_annotations", "research"...
    backend: Literal["ollama", "claude_code", "claude"]
    model: str
    input_tokens: int; output_tokens: int
    cache_read_tokens: int = 0; cache_write_tokens: int = 0
    web_searches: int = 0
    cost_usd: float | None             # API price; for Claude Code, its own estimate
    seconds: float
```

`report_hub_usage` (already used for the MyHub meter) is fed from the same lines.

### 4.3 Financial history (extended)

`FinancialPeriod` stays as it is (the verified figures). Three things are added to `Financials`:

```python
class FinancialChange(BaseModel):          # computed by code, never by the LLM
    period_end: date
    metric: str                            # "turnover", "profit_loss", "employees"...
    previous: float; current: float
    change_pct: float | None
    material: bool                         # passed the thresholds in 6.3

class Driver(BaseModel):                   # written by Claude, checked by code
    period_end: date
    metrics: list[str]                     # which changes it explains
    direction: Literal["up", "down", "mixed", "context"]
    explanation: str                       # 1–3 sentences
    citations: list[Citation]              # at least one, verified
    confidence: Literal["stated", "inferred"]   # "stated" = the company says so;
                                                # "inferred" = Claude connects events to figures
    verified: bool

class Financials(Sourced):
    ...existing fields...
    changes: list[FinancialChange] = []
    drivers: list[Driver] = []
    narratives: list[str] = []             # evidence ids of accounts narrative per year
    coverage: FinancialCoverage            # years on file, years read, why any were missing
```

### 4.4 The analysis layer (new section; replaces `insights` over time)

```python
class Citation(BaseModel):
    source: str           # evidence id, e.g. "S7"
    quote: str            # verbatim, at most 300 characters
    verified: bool = False   # set by code, never by the model
    checked_against: Literal["source_text", "claude_reading"] | None = None
                             # set by code: what the quote was matched in (see 5.7)

class Claim(BaseModel):
    text: str
    citations: list[Citation]
    kind: Literal["fact", "interpretation"] = "fact"

class Block(BaseModel):   # the display building blocks the GUI knows how to draw
    type: Literal["prose", "bullets", "table", "timeline", "metrics", "quote"]
    claims: list[Claim] = []          # prose / bullets / quote
    rows: list[list[str]] = []        # table (header row first); every row cites via claims
    events: list[TimelineEvent] = []  # timeline: date + Claim
    metrics: list[Metric] = []        # label, value, unit, citation (or a fact-layer path)

class AnalysisSection(BaseModel):
    id: str                  # slug, e.g. "franchise-model"
    title: str               # chosen by Claude
    why: str                 # one line: why this section matters for this company
    importance: int          # 1–5; the GUI orders and folds by it
    blocks: list[Block]

class Analysis(BaseModel):
    generated_at: datetime | None
    model: str | None
    based_on: datetime | None         # the profile's generated_at
    evidence_ids: list[str]           # what was sent
    headline: str | None              # one-paragraph "what you need to know"
    sections: list[AnalysisSection]
    open_questions: list[str]
    dropped: list[str]                # claims removed by verification, and why
    stats: AnalysisStats              # claims kept/dropped, % verified, tokens
```

**Required sections.** Claude chooses the rest, but every analysis has an "Overview" and a
"Financial story" section (the latter links to `financials.drivers`), and "Risks and open
questions" if there is anything to say. This gives downstream programs (Covr, Questioner) a few
stable anchors.

`insights` stays, so old profiles and Covr/Questioner keep working. In v2 it is filled from the
analysis (headline → `summary`, the highest-importance claims → `items`). It is removed in v1.1 at
the earliest.

### 4.5 What does *not* change

The identity, registry, ownership, risk, public-records, news and graph sections. `changes.py`
gains financial periods, drivers (new or changed) and the section list (added or removed), but it
never diffs prose.

---

## 5. The pipeline in detail

### 5.1 Steps 1–2: registry facts and gathering, with fewer cuts

- **Registry**: unchanged, except for the financial history work in 5.5.
- **Website**: `max_pages` follows the depth (quick 8, standard 20, deep 40). The full text of
  every page goes to the evidence store. `budget.py`'s cuts are used **only** on the v1
  local-model extraction path. The analysis receives full text.
- **Investor and news pages on the site**: at standard and deep depth, the crawler follows the
  site's own news, press and investor sections one level down, so press releases are read in full.
- **News articles**: the new `news_articles` toggle (on for standard and deep) fetches the text of
  relevant articles (judged `relevant` and naming the company) through the same Crawler, so
  robots.txt, the network guard and caching apply. Articles behind paywalls or bot walls are noted
  and kept as headline + snippet only (`news_headline`, grade C).
- **The news window** follows the depth: quick 90 days, standard 1 year, deep 5 years. The Guardian's
  API supports date ranges. Bing RSS, and as far as I know GDELT's article search, only reach back a
  few months (check this in stage 1), so older coverage at deep depth comes mostly from the Guardian
  and from Claude research.
- **Annual reports**: whenever an annual report PDF is found (v1 only looks when the accounts are
  PDF-only), its full text is stored, and at deep depth reports for earlier years are looked for
  too. These hold the strategic report, which is where companies explain their results.

### 5.2 Step 3: Claude research mode

The goal: let Claude find what our fixed crawler misses (the right website, trade-press coverage,
regulator pages, interviews, funding announcements). Claude's own browsing is the source: The
Informant does **not** fetch the pages again (decision D4). This is simpler, but it changes what
a citation can prove, and the design says so openly rather than hiding it.

**How it runs (Claude Code backend, the default):**

```
claude -p --output-format stream-json --verbose
       --tools "WebSearch,WebFetch"         # only these two; no Bash, files or MCP
       --disallowedTools "WebFetch(domain:linkedin.com)" ...   # the v1 blocked-site list
       --strict-mcp-config --no-session-persistence
       --max-turns 30 --max-budget-usd <share of the lookup budget>
       --model <analysis model> --json-schema <ResearchFindings>
       (cwd = the empty sandbox folder, as now)
```

The prompt includes: the verified fact sheet, a list of the sources we already have (URL and
title only), and a **gap list** worked out by code (for example "no website found", "no source
explains the 2022 fall in turnover", "no coverage older than 90 days", "funding history empty").
It also tells Claude to ask WebFetch for **verbatim passages** ("quote the paragraphs about X word
for word, with any dates and figures") rather than a summary, because WebFetch's reading is all we
will keep.

**What is stored.** The run's stream-json output contains every tool call and its result. The
Informant reads it and stores:

- each **WebFetch result** (the text Claude Code's fetcher returned for that URL and prompt) as a
  `claude_web_reading` evidence document, `text_is="claude_reading"`, `found_by="claude_research"`,
  with the URL, the prompt Claude gave WebFetch, and the time. Graded by domain, capped at C
  (4.1).
- each **WebSearch result list** (titles, URLs, snippets) as `claude_search_results`, grade D.
  Useful to show where Claude looked; weak as support for a claim.

Claude's final answer is small, because the evidence is captured from the stream, not retyped:

```python
class ResearchFindings(BaseModel):
    website: str | None                      # if it found the official site
    useful: list[UsefulSource]               # url, which gap it fills, one line on why
    not_found: list[str]                     # gaps it tried and couldn't fill
```

The readings then join the evidence pack like any other source, and the analysis cites them with
the same `S7`-style ids.

**What verification means for them** (decision D9). The verifier (5.7) checks a quote against the
stored WebFetch reading. A match proves "Claude's reading of this page says this", not "the page
says this": the reading was written by a model and could paraphrase or get a detail wrong. So:

- the citation is marked `verified=True, checked_against="claude_reading"`;
- the GUI shows it with a different chip ("via Claude's reading"), and the popover says plainly
  that the quote was not checked against the page itself, with a link so Reuben can check by hand;
- the grade cap (C) means a figure or serious claim backed only by readings needs two independent
  readings, or is written as "reported by …";
- figures never cross into the fact layer from a reading, exactly as for any other source.

**Robots.txt and politeness** are out of our hands for these pages: Claude Code's (or
Anthropic's) fetcher decides what it may fetch. The Informant still controls *which* sites: the v1
blocked list (social networks, people-finder sites) goes in as `--disallowedTools
"WebFetch(domain:…)"` rules, and any reading whose URL hits the blocked list or the network
guard's rules (private addresses) is dropped from the evidence and noted. The Informant's own
Crawler is unchanged for everything it fetches itself.

**The official website.** If Claude finds the website and the normal lookup didn't, the address is
handed to the v1 website step, which accepts it only on v1's evidence (the company number or
postcode on the site, or its name in the title) and then crawls it politely as now. That is the
ordinary lookup reading the company's own site, not a re-fetch of research sources.

**The API backend** (`INFORMANT_LLM=claude`) runs the same loop with the Messages API server tools
(`web_search`, `web_fetch`), with `max_uses` limits and `blocked_domains` for the blocked list. It
costs $10 per 1,000 searches plus tokens (section 7). Here the `web_fetch` result carries the
page's own extracted text rather than a model's reading, so those documents are stored with
`text_is="source_text"`, graded normally (no C cap) and verified like any other source. Stage 5
confirms this against a recorded response before relying on it.

**Local mode:** not available. A 4B model on a CPU can't run a multi-step search loop
usefully. Tavily search (v1) stays as the local-friendly option.

`method="both"` (what "Deep" uses) runs the normal lookup first, so the gap list is accurate, then
the research step.

### 5.3 Step 4: the evidence pack

`analysis/pack.py` turns the evidence store into one prompt:

1. **Fact sheet first**: the verified layer rendered as labelled lines. This is v1's
   `build_brief`, extended to the full financial table and computed changes, and marked "verified:
   cite as [F]". The model may cite `F` for facts from it, and code checks those against the
   profile.
2. **Then the sources, in grade order** (A → D), each wrapped as
   `<source id="S7" kind="annual_report" grade="A" url="…" date="…">…full text…</source>`.
3. **Only exact duplicates are removed**: repeated menu and footer lines, and identical documents
   (same sha256). Nothing is cut short until the depth's token budget is reached. If it is reached,
   the lowest-grade, oldest sources are left out whole and listed in `analysis.stats`. The pack
   never cuts into the middle of a source.

Token budgets (estimated at 1 token ≈ 4 characters, then measured): quick 60k, standard 200k,
deep 500k. All current Claude models have a 1M-token context window, so the budget is set by
cost and speed, not by what fits.

### 5.4 Step 5: fact extraction (v1)

The v1 extraction keeps filling the structured fields (products, history, funding, customers,
sectors), because the graph, change tracking and the GUI depend on them. It can run on Ollama
(free, as now, with v1's budgets) or on Claude. When the analysis model is Claude and the
extraction model is too, the two calls share the cached prompt prefix (the evidence pack). See
7.3.

### 5.5 Step 6: full financial history (code only)

1. **Read every accounts filing**, not 3. `filing_history` is read page by page (category
   `accounts`) until `financial_years` is covered or the filings run out. Each iXBRL filing also
   carries the previous year's figures, so N filings give about N+1 years. Results are cached by
   document, as now, so a later lookup costs nothing for years already read.
2. **Older filings are usually scanned PDFs** (Companies House receives electronic accounts for
   most small companies only from the 2010s; earlier ones are images). At deep depth those years
   are read the v1 way (annual report text, else OCR), each year marked with its `method`. At
   standard depth they are listed in `coverage.missing` with the reason.
3. **Extend the tag map** (`FIELD_TAGS`) for older UK GAAP taxonomy names, with a test fixture for
   each era (old UK GAAP, FRS 102, IFRS), so older years don't come back blank.
4. **Narrative text**: the readable text of every iXBRL document (already produced by
   `document_text` for the donations statement) is stored as an `accounts_narrative` evidence
   document tagged with its `period_end`. The directors' report and strategic report are where
   companies say *why* results moved.
5. **Change detection** computes `FinancialChange` for each metric and year. A change is
   *material* when |Δ| ≥ 20% and the absolute change is ≥ 5% of turnover (or of total assets when
   there's no turnover), or when a sign flips (profit → loss, net assets → net liabilities), or
   employees change by ≥ 15%. The thresholds live in one place and the tests pin them down.
   Restatements (a later filing giving a different figure for the same year) are kept as a change
   with `metric="restated:<field>"`.

### 5.6 Steps 7–8: analysis and financial annotations (Claude)

Two calls by default, both with the same evidence pack as a cached prefix:

- **Financial annotations** (`analysis/financials.py`): input = the pack + the list of material
  changes. Output = `Driver`s, at least one citation each. The prompt asks Claude to prefer the
  company's own explanation (`stated`), and to mark connections it draws itself (a contract win
  in the news, an acquisition in the filings) as `inferred`. Years with no material change get
  no driver. "No source explains this" is a valid answer and becomes an open question.
- **Analysis** (`analysis/write.py`): input = the pack + the drivers from the first call. Output =
  `Analysis`. The system prompt explains the block types, the required sections, the citation
  format, the grade rule, the people rule and "say what's missing rather than guess". It asks
  for between 4 and 12 sections, ordered by importance.

Quick depth merges the two into one call. Both calls use structured output (the `--json-schema`
that the Claude Code backend already uses, or `output_format` on the API), so a reply is
always the right shape or is rejected.

### 5.7 Step 9: verification (code only, no LLM)

`analysis/verify.py` runs over every claim, driver, metric and table row:

1. **Quotes**: each citation's quote must appear in the cited evidence text after normalising
   (case, whitespace, quote marks, dashes, hyphenation at line breaks). If it doesn't match
   exactly, it may match ≥ 90% by `difflib` against the best window of the same length, which
   catches small OCR and PDF-extraction differences. A matched citation gets `verified=True` and
   `checked_against` copied from the document's `text_is` (`source_text`, or `claude_reading` for
   Claude Code WebFetch readings, see 5.2).
2. **Claims**: a `fact` claim needs at least one verified citation, or it is dropped and listed in
   `dropped`. An `interpretation` with no verified citation is kept but shown as "unverified".
   A claim whose only verified citations are `claude_reading` is kept and shown as "via Claude's
   reading". `analysis.stats` counts the two kinds separately, so the verification rate never
   blurs them.
3. **Figures**: any number with three or more digits, any percentage and any money amount in a
   claim must appear in one of its cited quotes or in the fact sheet. This is v1's
   `_ungrounded_number`, extended to understand "£1.2m" = 1,200,000. If one doesn't, the claim is
   dropped.
4. **People**: v1's `_names_individual` check against registry officers, PSCs and donation
   recipients. A claim naming one is dropped, and the drop is recorded.
5. **Facts win**: a metric that contradicts the verified layer (a different turnover for the same
   year) is dropped with a note. The fact layer is never changed by the analysis.

The GUI shows the verification rate. If fewer than 70% of claims verify, the analysis is flagged
"low support".

### 5.8 Step 10: save

The profile (with `analysis`, `financials.drivers` and `run`) is saved atomically as now. The
evidence manifest is written before the profile, so a profile never points to evidence that isn't
there. Change tracking runs as now.

### 5.9 Re-analyse

`informant analyse 00502851 [--model … --depth …]` and **[GUI]** a "Re-analyse" button re-run
steps 6–9 from the saved profile and evidence store. Nothing is fetched. This makes it cheap to
try a better model or prompt.

---

## 6. Per-lookup options

### 6.1 Presets

| Preset | Sources | Method | Depth | Extraction | Analysis | Typical time | Typical cost |
|--------|---------|--------|-------|------------|----------|--------------|--------------|
| **Quick** | registry, website (8 pages), Wikipedia, news headlines (90 days) | lookup | quick | local or Claude | Claude, 1 call | 1–3 min | ≈ $0.05–0.30 (API) |
| **Standard** (default) | + public records, news articles (1 year), PDF accounts, 10 years of figures | lookup | standard | Claude | Claude, 2 calls | 3–8 min | ≈ $0.40–1.20 |
| **Deep** | + annual reports for earlier years, OCR of old scans, 5 years of news | both | deep | Claude | Claude, 2 calls | 10–25 min | ≈ $1.50–4.00 |
| **Offline / free** | as Standard, without Tavily | lookup | standard | Ollama | none (v1 insights on request) | slow (CPU) | $0 |

Costs are estimates for the paid API (section 7). With Claude Code, the same runs draw on
Reuben's plan allowance instead of money.

### 6.2 The toggles (everything a preset sets can be changed)

- **Sources**: one switch per source (the 7 v1 `--skip` sources plus website, Wikipedia, news,
  news articles, Tavily, PDF accounts).
- **Method**: *Informant lookup* / *Claude research* / *Both*.
- **Depth**: quick / standard / deep (pages, news window, token budget, financial years).
- **Financial years**: 5 / 10 / all.
- **Who does what**: extraction model (local or Claude) and analysis model (Claude model, or off).
- **Budget cap** (USD): the lookup stops calling Claude when it is reached. Facts already gathered
  are still saved, and the note says what was skipped.

### 6.3 CLI

```sh
informant lookup greggs --preset deep
informant lookup 00502851 --method both --depth standard --years all --budget 2
informant lookup 00502851 --analysis off --extract ollama/qwen3:4b   # v1 behaviour, free
informant lookup 00502851 --estimate      # print the cost estimate and exit
informant analyse 00502851 --model claude-sonnet-5-5
```

The old flags (`--no-llm`, `--no-web`, `--skip`, `--registry basic`…) keep working and map onto
the options object.

---

## 7. Cost and usage per lookup

### 7.1 Prices used (checked 2026-12-19, Anthropic's pricing and model docs, grade A)

| Model | Input / MTok | Output / MTok | Cache read / MTok | Notes |
|-------|-------------:|--------------:|------------------:|-------|
| Opus 5.5 | $4 | $20 | $0.20 | |
| Sonnet 5.5 | $2 | $10 | $0.10 | |
| Haiku 5.5 | $0.10 (≤100k prompt) / $0.50 (>100k) | $0.50 / $2.50 | $0.01 / $0.05 | price rises above a 100k-token prompt |
| Web search (API tool) | $10 per 1,000 searches, plus result tokens | | | web fetch: tokens only |

These agree with v1's own estimate in `llm/models.py` (Opus "about 9p per company" for ~20k in +
1.5k out ≈ $0.11), which is a second check. The prices go in one table in code
(`llm/pricing.py`), with the date they were checked. The estimator and the ledger read from it, so
a price change is a one-line edit.

### 7.2 Worked estimates (to be replaced by measured figures after stage 3)

Assumptions for a mid-sized company: standard pack 150k tokens, deep pack 400k. Analysis output
~8k tokens, annotations ~3k, extraction ~2k. Research loop ~25 searches and ~250k cumulative
input (mostly cache reads).

| Run | Sonnet 5.5 | Opus 5.5 | Haiku 5.5 |
|-----|-----------:|---------:|----------:|
| Standard: extraction + annotations + analysis (pack cached after 1st call) | ≈ $0.55 | ≈ $1.10 | ≈ $0.12 |
| Deep: the same with a 400k pack | ≈ $1.30 | ≈ $2.60 | ≈ $0.30 |
| + Claude research (25 searches + browsing) | + ≈ $0.50 | + ≈ $0.90 | + ≈ $0.30 |

These are order-of-magnitude figures. Stage 3 measures real runs on five reference companies
(section 9) and updates this table and the estimator.

**Default analysis model: Sonnet 5.5.** It is about half the price of Opus, with long-document
reading that should be good enough for cited analysis. Opus is one click away for companies that
matter. The stage 3 comparison (Sonnet vs Opus on the same five packs, scored by verification
rate and a read-through) confirms or changes this. See decision D6.

### 7.3 Keeping cost down

- **Prompt caching**: the evidence pack is the shared prefix of the extraction, annotation and
  analysis calls, so the second and third calls pay cache-read prices (5% of input) for it.
- **Re-analyse without re-gathering** (5.9), and v1's LLM cache: the same model, prompt and text
  give the cached answer.
- **The budget cap**: enforced before each call from the estimate, and by `--max-budget-usd` on
  Claude Code runs.
- **Haiku's 100k step**: when Haiku is chosen, the pack budget is held under 100k tokens unless
  the user picks deep.

### 7.4 What the user sees

- **Before**: the options panel shows "≈ $0.55 · ~5 min" (or "≈ 250k tokens of your Claude plan"
  for Claude Code), updated as toggles change. It comes from `POST /api/estimate` **[GUI]** /
  `--estimate`.
- **During**: each `llm`/`analysis`/`research` progress event carries the tokens and cost so far.
- **After**: the run record in the profile, a "Run" panel on the company page, and the lines sent
  to MyHub's usage meter (`HUB_USAGE_FILE`, feature `informant-analysis` / `informant-research`).

Claude Code reports `total_cost_usd` even on a subscription. That figure is an estimate of the
equivalent API cost, not money spent, and the UI labels it that way.

---

## 8. UI changes **[GUI]**

### 8.1 New lookup / Recheck: the options panel

```
┌ New lookup ───────────────────────────────────────────────────────────────┐
│ Company  [ greggs                                   ]                      │
│ Preset   ( Quick ) ( ● Standard ) ( Deep ) ( Offline )                     │
│ ▸ Sources   12 of 14 on                                                    │
│ ▸ Method    Informant lookup                                               │
│ ▸ Depth     Standard · 10 years of accounts · news for 1 year              │
│ ▸ Models    Extraction: Claude Sonnet 5.5 · Analysis: Claude Sonnet 5.5    │
│ Budget  [$1.00]          Estimate ≈ $0.55 · ~5 min        [ Run lookup ]   │
└───────────────────────────────────────────────────────────────────────────┘
```

- Presets first. Each "▸" row opens in place (progressive disclosure), and changing anything
  switches the preset to "Custom".
- The source toggles are grouped (Registry · Web · News · Public records) and keep v1's hints. The
  Tavily switch stays off by default (limited allowance).
- **Fix**: `jobs.py` `BACKENDS` lists only `claude` and `ollama`, while TheInformant also has
  `claude_code` (the default). Model choices become `{backend, model}` with all three backends,
  and extraction and analysis get separate pickers.
- `LOOKUP_OPTIONS` gains `options` (the `LookupOptions` object), validated with the same
  pydantic model, so the GUI can never send an option the library doesn't know.

### 8.2 Company page

The order becomes **Analysis → Financials → Facts (the v1 sections) → Sources → Run**.

- **Analysis**: the headline paragraph, then the dynamic sections ordered by importance (the
  first three open, the rest folded). Each block type has one renderer (prose, bullets, table,
  timeline, metrics, quote), so any section Claude invents displays properly.
- **Citations**: small numbered chips after each claim. Hovering or focusing one shows the quote,
  the source title, grade and date, and a link. An unverified claim has a dotted underline and the
  label "unverified". A claim supported only by Claude's web readings gets an outlined chip,
  "via Claude's reading", and its popover says the quote was matched in Claude's reading of the
  page, not the page itself. A "low support" banner appears when fewer than 70% verify.
- **Financials**: one large chart per key metric (turnover, profit, net assets, cash, employees)
  over the full history, replacing the 4-year sparklines. Markers sit on years with a driver; a
  marker is filled for `stated` and hollow for `inferred`. Clicking a marker opens the explanation
  and its citations. A table view shows every figure with its `method` (iXBRL / annual report /
  OCR). Missing years are drawn as gaps with the reason, never as zero. Follow the `dataviz` skill
  when building it.
- **Sources**: every evidence document with its grade, kind, who found it (lookup / Claude
  research / Tavily), and how many claims cite it.
- **Run**: the options used, time per stage, tokens and cost per call, and what was skipped.
- **Re-analyse** button (with a model picker and an estimate) next to "Show in network".

Old profiles (no `analysis`) show the v1 layout with a "Write analysis" button. As the GUI rules
already require, every field is treated as optional.

### 8.3 API **[GUI]**

| Endpoint | Purpose |
|----------|---------|
| `POST /api/lookups` | now accepts `{query, options: LookupOptions}` (old flat options still accepted) |
| `POST /api/estimate` | options → `{usd, plan_tokens, minutes, notes}` |
| `POST /api/companies/{n}/analyse` | queue a re-analysis job (same job queue) |
| `GET /api/companies/{n}/evidence/{id}` | one evidence document's metadata + text (for the citation popover) |
| `GET /api/presets` | presets and their option values, so the UI and CLI agree |

---

## 9. Staged build plan

Each stage is one branch and one review. It leaves everything working, and adds tests that run
with every service mocked (no keys, no network), like v1. "Reference companies" means five saved
real profiles chosen to cover the cases: a small iXBRL filer with no P&L, a mid-sized company with
full iXBRL, a PLC with PDF-only accounts (Greggs), a JavaScript-heavy tech company (Monzo), and an
unusual website. They're used for the manual check at the end of each stage and for cost
measurement.

### Stage 0: groundwork (options object, usage ledger, prices)

- `LookupOptions` + presets, with `research_company(options=…)`. Old kwargs are translated into it.
- `Completion` carries usage. All three backends fill it (Claude Code from its JSON `usage`, the
  API from `response.usage`, Ollama from `prompt_eval_count`/`eval_count`).
- `RunRecord` in the profile. `llm/pricing.py`. The `--estimate` skeleton.

Tests: every preset maps to the same kwargs v1 would have used (a table test). Old kwargs and new
options give identical calls into a mocked pipeline. Usage is parsed from recorded Claude Code /
API / Ollama replies. Cost arithmetic, including Haiku's 100k step. Schema round-trip of old
profiles (0.17 loads into 0.18).

### Stage 1: evidence store and fuller gathering

- `evidence.py` (store, manifest, sha256 dedupe, prune). Every gatherer registers its raw text.
- Depth-driven page counts. One extra level for news/investor pages. Article text fetching
  (`news_articles`). Annual report text kept whenever found.

Tests: store round trip. The same text stored once. Manifest written before the profile (crash
simulation). Robots.txt, network guard and bot-wall detection still apply to article fetching
(reusing the v1 test helpers). Paywall/bot-wall falls back to headline. Depth → page counts.
`prune` keeps cited evidence.

### Stage 2: full financial history

- Paginated accounts filings. `financial_years`. Narrative evidence per year. Extended `FIELD_TAGS`.
  `FinancialChange` + materiality. `coverage`. Deep-depth OCR/annual report for older years.

Tests: iXBRL fixtures from three taxonomy eras. Pagination stops at the year limit. Restatement →
`restated:` change. The materiality thresholds (table of cases, including sign flips and the
no-turnover base). Gap years are reported with reasons. Cached documents aren't re-downloaded.
`changes.py` reports a new year and a restatement.

### Stage 3: the cited analysis layer

- `analysis/pack.py`, `analysis/write.py`, `analysis/verify.py`, and the `Analysis` schema.
  `informant analyse`. `insights` filled from the analysis.
- Measure real cost and quality on the five reference companies (Sonnet vs Opus). Update section 7
  and the presets.

Tests: **the verifier carries most of the weight**: exact quote, normalised quote (curly quotes,
dashes, line-break hyphens), near match ≥ 90%, a quote from a different source (fails), an
invented quote (fails), a quote from a `claude_web_reading` (verifies with
`checked_against="claude_reading"`, counted separately in the stats), a number missing from the quote
(claim dropped), "£1.2m" vs 1,200,000 (passes), an officer's name (dropped), a figure contradicting
the fact layer (dropped). Pack builder: grade order, whole-source omission at the budget, no
mid-source cuts, the fact sheet first. The writer with a mocked completion returning a fixture
analysis; required sections enforced. Structured output rejected → note, no crash.

### Stage 4: financial annotations

- `analysis/financials.py`: drivers for material changes, `stated`/`inferred`, open questions for
  unexplained changes.

Tests: drivers attach to the right year and metric. Uncited drivers are dropped. A driver for a
non-material year is ignored. A cached prefix is reused between the annotation and analysis calls
(the request shape is asserted on the mocked API client).

### Stage 5: Claude research mode

- Gap list builder. Claude Code research run (stream-json, `--tools "WebSearch,WebFetch"`,
  blocked-site `--disallowedTools` rules, `--max-turns`, `--max-budget-usd`). A stream reader
  that captures each WebFetch and WebSearch result as evidence (`claude_web_reading`,
  `claude_search_results`). Grade cap. The API variant with server tools, storing `web_fetch`
  page text as `source_text`. Website hand-off to the v1 website step.
- **First task of the stage**: record a real Claude Code research run and a real API run, and
  confirm (a) the stream-json output includes WebFetch/WebSearch tool results in full, and (b) the
  API `web_fetch` result holds the page's text. If (a) fails, readings can't be captured and the
  research step falls back to Claude's final answer only, every claim from it shown as
  "unverified"; note this in the design and tell Reuben.

Tests (on the recorded fixtures): the subprocess arguments contain exactly those two tools, the
blocked-domain rules, the strict MCP config and the sandbox cwd. The stream reader turns each tool
result into one evidence document with the right URL, `text_is` and grade (a regulator's page →
C, not B). A reading whose URL is a private address or a blocked site is dropped with a note. A
budget-exceeded or max-turns exit → the readings captured so far are kept, with a note. A website
without the company number/postcode is rejected by the v1 step. API variant: `max_uses` and
`blocked_domains` set, `web_fetch` text stored as `source_text`, search count fed into the ledger.

### Stage 6: GUI **[GUI]**

- Options panel with presets and estimate. Backends fixed. Analysis view with block renderers and
  citation popovers. The full-history financial charts with driver markers. Sources and Run
  panels. Re-analyse. New endpoints.

Tests: API tests (pytest) for option validation, estimate, analyse job, evidence endpoint (path
traversal refused: ids must match `S\d+`). `npm run build` (tsc) passes. Renderer unit tests if a
JS test runner is added (vitest; small). Manual smoke test against a scratch output folder, as the
GUI rules describe.

### Stage 7: finish

- `SCHEMA_VERSION` 1.0.0. README rewritten around presets. Tell Covr/Questioner's maintainers (i.e.
  the next Claude job) about `analysis` as the richer input. A JSON Schema export.

Tests: the whole suite, old-profile loading across 0.2 → 1.0 fixtures, and `informant schema`
output snapshot.

**Order and size**: stages 0–3 are what fix complaints 1 and 2 and should come first. Stage 2
can run in parallel with stage 1. Stage 5 depends on 1 and 3. Stage 6 can start its options-panel
half after stage 0.

---

## 10. Risks and how the design handles them

| Risk | Likelihood / impact | Mitigation |
|------|---------------------|------------|
| **Claude states things the sources don't support** (hallucination, or a quote that's real but doesn't support the claim) | Medium / high | Code-checked verbatim quotes. Figures must appear in the quote. Facts can't be overwritten. Uncited facts dropped. Unverified interpretations labelled. A low-support banner. Remaining gap: a real quote used out of context isn't caught. A later option is a cheap Haiku "does this quote support this claim?" pass (stage 3 can measure if it's needed). |
| **Prompt injection from web pages** ("ignore previous instructions…" in a page's text) | Medium / medium | The analysis calls have **no tools** (as v1). Research mode has only WebSearch/WebFetch: no files, shell or MCP, an empty sandbox cwd, and the prompt holds only public company data, so there's nothing private to leak. Output is schema-checked data, never executed. Readings from blocked sites or private addresses are dropped. Sources are wrapped in `<source>` tags, and the system prompt says their content is material, not instructions. |
| **Cost overrun** | Low–medium / medium | Estimate first. Per-lookup budget cap (default $1). `--max-budget-usd` on Claude Code. `max_uses` on the API search tool. Prompt caching. Re-analyse without re-gathering. Plan users: a deep run uses a noticeable share of the 5-hour window, so the estimate shows plan tokens too, and Night Shift jobs share that allowance. |
| **Claude Code CLI changes** (flags, JSON output) | Medium / medium | v1 already parses defensively. Tests pin the exact arguments. The API backend is an alternative. One module (`backends/claude_code.py`) to fix. |
| **Long runtimes** (deep: 10–25 min) | High / low | Progress events per step. Results cached per document. Re-analyse is separate from gathering. Presets make Quick the obvious fast option. |
| **Older iXBRL taxonomies and scanned years** give gaps or misreads | High / medium | Fixtures per era. Missing years shown as gaps with reasons. OCR years marked with `method`, and never used to make an annotation "stated" unless the quote verifies. |
| **Robots.txt / site terms** when fetching more pages and articles | Medium / medium | Everything The Informant fetches itself goes through the existing polite Crawler (robots, 1 s delay, bot-wall detection, size caps). Paywalls are not bypassed. Search engines' result pages are never scraped (as v1). Claude research pages are fetched by Claude Code's (or Anthropic's) fetcher, whose robots.txt handling is outside our control; we limit *which* sites it may visit with the blocked-domain rules. |
| **Claude's web readings misstate a page** (WebFetch returns a model's reading, so a "verified" quote can still differ from the page) | Medium / medium | Ask WebFetch for verbatim passages. Mark these citations `claude_reading` and show them differently. Cap their grade at C, so serious claims need two readings or are written as "reported by". Never let them change the fact layer. Link to the page for a manual check. The API backend avoids the issue (its `web_fetch` returns page text). If this proves a real problem, the fallback is the earlier design: The Informant re-fetches pages Claude found. |
| **Storing full text of third-party pages** | Low / low | Personal, local use only. `evidence/` is git-ignored. `prune` command. Quotes in the profile are capped at 300 characters. |
| **Naming individuals** — full raw text is full of names | High / medium | v1's people check runs on every claim. The prompt asks for roles. Drops are recorded. See Q1. |
| **Bigger profiles slow the GUI** | Medium / low | The evidence text lives outside the profile. The analysis is perhaps 20–60 KB. The company list reads `index.json`, not profiles. |
| **Schema churn breaks Covr / Questioner** | Low / medium | Changes only add fields. `insights` kept and still filled. 1.0 marks the stable point. |
| **Over-reliance on one provider** | Low / medium | Facts and gathering work with no LLM at all. Extraction still runs locally. Only the analysis and research need Claude, and both are optional per lookup. |

---

## 11. Decisions (logged for review)

| # | Decision | Chosen |
|---|----------|--------|
| D1 | Language for v2 | Stay in Python (per-lookup job, I/O-bound); no Rust rewrite |
| D2 | Where the analysis and raw sources live | Analysis inside the profile JSON; full source text in a content-addressed `evidence/` store beside it |
| D3 | How citations are checked | Verbatim quotes checked by code against stored text (no second LLM pass, for now) |
| D4 | How Claude research reaches the web | **Revised by Reuben:** cite Claude's browsing directly. WebFetch/WebSearch results are captured from the run and stored as evidence; The Informant does not re-fetch them |
| D5 | How dynamic sections are structured | Claude picks sections; each built from 6 fixed block types; 2–3 required sections |
| D6 | Default analysis model and backend | Claude Code (your plan), Sonnet 5.5 for analysis; Opus one click away; local models keep extraction only |
| D7 | How lookup options are expressed | One `LookupOptions` object with presets (Quick/Standard/Deep/Offline) plus per-toggle overrides |
| D8 | How far back the financial history goes and how reasons are found | All iXBRL filings up to 10 years by default (older scans at Deep); code detects material changes; Claude explains only those, from cited narrative |
| D9 | How citations to Claude's web readings are checked and trusted | Quotes checked against the stored WebFetch reading, labelled "via Claude's reading", grade capped at C; API `web_fetch` page text verified normally |

## 12. Open questions for Reuben

- **Q1 People.** The v1 rule keeps individuals out (roles only). For interview prep, knowing
  who the CEO is and what they have said publicly is useful. Should the analysis be allowed to
  name the *current* CEO/chair as published by the company itself? The design keeps the v1 rule
  until you say otherwise.
- **Q2 Default spend.** Is a $1 default cap per lookup right, and should Standard use Claude
  Code (your plan) or the API (pay per use, doesn't touch your weekly allowance)?
- **Q3 Covr and Questioner.** Should they switch to reading `analysis` (richer, cited) once 1.0
  lands? That's a small follow-up job in each repo.
