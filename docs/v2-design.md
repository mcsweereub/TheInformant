# The Informant v2: design

Status: proposal, 2026-12-19; revised 2026-12-20 after the user's review of D4 and D6. No code has
changed yet. The build plan in section 9 runs in stages, and each stage ships and is tested on its
own.

**Routes in one line (D6, revised):** Claude Code, on the user's plan, does every LLM step by default
(extraction, financial annotations, analysis, research) with the best model. Local Ollama models are
the free fallback for when the plan's usage runs out, or by choice. The paid Claude API is not part
of v2: it isn't removed from v1, but nothing new is built for it.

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
5. **Per-lookup options**, picked at lookup time: sources, method, depth, and the engine
   (Claude Code, local, or a mix per step). Presets make the common choices one click.
6. **Claude Code first, local as the free fallback.** A "Claude Code" engine where Claude Code does
   all the LLM work, including extraction, on full text and the best model. If Claude Code is
   missing, signed out or out of usage, each step falls back to a local model (decision D10), so a
   lookup always finishes, and Claude can improve the result later.
7. **Usage shown per lookup**: an estimate of plan usage before the run, and the actual tokens and
   plan share afterwards, stored in the profile.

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
  5 Fact extraction (Claude Code; local fallback) ──► 6 Financial history + change detection (code)
            │                                          │
            ▼                                          ▼
  7 Analysis (Claude: dynamic sections) ◄──── 8 Financial annotations (Claude: reasons per change)
            │
            ▼
  9 Verify (code: quotes, figures, people) ──► 10 Save profile + evidence + usage ledger
```

Every LLM step (3, 5, 7, 8) runs on Claude Code when the engine allows it, and falls back to a
local model step by step if Claude Code can't run (5.10). Steps 1, 2 and 5 are v1 with fewer cuts.
Steps 3, 4, 6–9 are new. Steps 7–9 can also run again on a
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
    engine: Literal["claude_code", "local", "mixed"] = "claude_code"
    steps: StepModels                 # who runs each LLM step; filled from `engine` unless "mixed"
    fallback: Literal["local", "defer", "stop"] = "local"   # what to do when Claude Code can't run
    usage_ceiling: float = 0.95       # don't start a Claude step above this share of the 5-hour window
    max_pages: int | None = None      # None = what the depth implies

class StepModels(BaseModel):          # one ModelChoice per LLM step; None = step off
    extraction: ModelChoice | None    # v1's structured fields
    annotations: ModelChoice | None   # reasons for financial changes
    analysis: ModelChoice | None      # the cited, dynamic-section analysis
    research: ModelChoice | None      # Claude research mode (Claude Code only)

class ModelChoice(BaseModel):
    backend: Literal["claude_code", "ollama"]   # the paid API ("claude") stays usable through
                                                # INFORMANT_LLM in v1 code, but isn't offered here
    model: str
```

**Engines.** `claude_code` = every step on Claude Code with the default models in 7.2.
`local` = every step on Ollama (free; research is replaced by Tavily, see 5.2). `mixed` = the user
sets each step himself. The engine is separate from the preset, so "Deep, local only" and "Quick,
Claude Code" are both one click each.

**No dollar cap by default.** On a Claude plan the limit that matters is the plan's usage window,
not money, and lookups are rare and meant to be as good as possible. So the guard is
`usage_ceiling`: before each Claude step, The Informant checks the 5-hour window's use (5.10) and
falls back rather than spend the last of it. A per-call `--max-budget-usd` (Claude Code's own
equivalent-cost estimate) is still passed, set high (about $15), only to stop a runaway loop.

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
    estimate: UsageEstimate | None     # what we predicted before starting (tokens, plan share)
    fallbacks: list[Fallback]          # every step that didn't run as asked (5.10)
    pending_claude: list[str]          # steps waiting for Claude Code ("analysis", ...)
    notes: list[str]

class UsageLine(BaseModel):
    stage: str                         # "extract", "analysis", "fin_annotations", "research"...
    backend: Literal["ollama", "claude_code", "claude"]   # "claude" only for old v1 runs
    model: str
    input_tokens: int; output_tokens: int
    cache_read_tokens: int = 0; cache_write_tokens: int = 0
    web_searches: int = 0
    equivalent_usd: float | None       # Claude Code's total_cost_usd: an API-price estimate,
                                       # not money spent on a plan
    window_before: float | None        # 5-hour window use (0–1) from Claude Code's
    window_after: float | None         # rate_limit_event, so plan share per lookup is measured
    seconds: float

class Fallback(BaseModel):
    stage: str
    wanted: ModelChoice
    used: ModelChoice | None           # None = deferred or stopped
    reason: Literal["not_installed", "signed_out", "usage_limit", "over_ceiling", "error", "timeout"]
    detail: str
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
    tier: Literal["claude", "local_draft"] | None   # local_draft = written by the local fallback
                                                    # (5.10); the GUI labels it and offers an upgrade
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
  every page goes to the evidence store. `budget.py`'s cuts are used **only** when a step runs
  on a local model (by choice or as a fallback). Claude Code steps receive full text.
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

**How it runs (Claude Code; the only Claude route in v2):**

```
claude -p --output-format stream-json --verbose
       --tools "WebSearch,WebFetch"         # only these two; no Bash, files or MCP
       --disallowedTools "WebFetch(domain:linkedin.com)" ...   # the v1 blocked-site list
       --strict-mcp-config --no-session-persistence
       --max-turns 30 --max-budget-usd <runaway guard, 4.2>
       --model <research model, Opus by default> --json-schema <ResearchFindings>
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
  that the quote was not checked against the page itself, with a link so the user can check by hand;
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

**No API variant.** An earlier draft also ran this loop on the paid Messages API (whose
`web_fetch` returns page text rather than a model's reading). The user doesn't use the paid API, so
it isn't built. If Claude's readings prove unreliable, the fix is the re-fetch fallback in the
risks table, not the API.

**Local mode / fallback:** a small model on a CPU can't run a multi-step search loop usefully, so
there is no local research loop. When research is asked for but Claude Code can't run, the lookup
uses the free route instead: Tavily search (v1, its free allowance) plus the article fetching in
5.1, driven by the same gap list (each gap becomes one Tavily query). The run record notes that
research ran in its local form, and "Research with Claude" is offered later (5.10).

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

### 5.4 Step 5: fact extraction (Claude Code by default)

The v1 extraction keeps filling the structured fields (products, history, funding, customers,
sectors), because the graph, change tracking and the GUI depend on them. What changes is its input
and its default route:

- **Claude Code (default)**: extraction reads the **full evidence pack** (5.3), the same input as
  the analysis, not v1's 60k-character budget. This is the "maximum impact" route: products,
  funding rounds and history that v1 dropped because they sat on page 12 or in a press release are
  now seen. The v1 grounding rules still apply (every list item must appear in the source text),
  and now each item also records which `S` id it came from.
- **Local (free, or fallback)**: v1 exactly as today, with v1's budgets, because a small model
  can't read a 200k-token pack. The default local model follows the stronger laptop's benchmark
  (see 5.10); `qwen3:4b` stays the fallback for the weaker laptop.

Extraction, annotations and analysis all start with the same evidence pack, so stage 3 checks
whether consecutive Claude Code calls reuse the prompt cache for it (7.3).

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
that the Claude Code backend already uses), so a reply is always the right shape or is rejected.
The analysis call has no tools (`--tools ""`), as in v1.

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
try a better model or prompt, and it is how a local draft is upgraded once Claude Code is
available again (5.10). `informant analyse --pending` runs every step listed in `pending_claude`
across all saved profiles.

### 5.10 When Claude Code can't run: local fallback (decision D10)

Claude Code is the main route, but a lookup must still finish when it isn't available. Usage runs
out (the 5-hour window or the weekly limit), the CLI is missing on a new laptop, or the account is
signed out.

**Detecting it, before and during a step:**

1. `claude` not on PATH → `not_installed`. A login error (v1 already spots it) → `signed_out`.
2. Usage: every Claude Code call runs with `--output-format stream-json --verbose`, which emits a
   `rate_limit_event` with the 5-hour and 7-day windows' `utilization` (0–1) and `resetsAt`
   (measured by the Night Shift work on 2026-12-19). The latest reading is kept for the lookup.
   Before each Claude step, if the 5-hour use is above `usage_ceiling` (default 0.95), the step
   falls back (`over_ceiling`). A call that fails with a usage-limit message → `usage_limit`.
3. A Claude step that times out or errors twice → `error` / `timeout`.

Once one step has hit `usage_limit` or `over_ceiling`, later steps in the same lookup don't try
Claude again. Each fallback is recorded in `run.fallbacks` and shown in the GUI.

**What each step does on fallback** (`fallback="local"`, the default):

| Step | Fallback | Quality note |
|------|----------|--------------|
| Extraction | v1 local extraction (Ollama, v1 budgets) | As good as v1 today |
| Research | Tavily + article fetching on the gap list (5.2) | Narrower; no browsing |
| Financial annotations | Local model, one call per material change, with only that year's accounts narrative and the news from that year as input (small enough for a local context) | Usually fine for `stated` reasons, which the company writes itself. Weak at `inferred` ones, so the local prompt asks for `stated` only |
| Analysis | A **local draft**: a fixed, short set of sections (Overview, Financial story, Risks and open questions) written by the local model from the fact sheet plus the highest-grade sources that fit its context (about 24k tokens), with the same citation format | Clearly weaker than Claude. `tier="local_draft"` |

Every local output goes through **the same verifier** (5.7). That is what makes a local fallback
safe to show: a small model's unsupported claims are dropped, just as Claude's would be. The GUI
labels a draft "Local draft · Upgrade with Claude", and the step is added to `pending_claude`.

`fallback="defer"` skips the LLM steps instead (facts and evidence are still gathered and saved)
and lists them in `pending_claude`. `fallback="stop"` ends the lookup with a message, for when
the user would rather wait for the reset (the message gives `resetsAt`).

**Upgrading later.** Because the evidence is on disk, upgrading is a Re-analyse (5.9): nothing is
fetched again. The GUI shows "N analyses waiting for Claude" and an "Upgrade all" button. Nothing
runs on its own; the user starts it (or queues it as a Night Shift job), so plan usage is never spent
without them choosing to.

**Which local model.** The local fallback runs on whichever laptop the user is using. Stage 3b
benchmarks the candidates already in the local-models notes (an MoE model such as `gemma4:26b` on
the 32 GB i7 laptop; `qwen3:4b` on the 16 GB one) for the draft and annotation prompts, scoring
verification rate and minutes per company, and sets the default per machine (`OLLAMA_MODEL`
still overrides it). Official models are preferred over abliterated ones, which have measured
quality costs.

---

## 6. Per-lookup options

### 6.1 Presets and engines

Two separate choices: a **preset** (how much to gather) and an **engine** (who does the LLM work).

| Preset | Sources | Method | Depth | Claude calls (Claude Code engine) | Typical time |
|--------|---------|--------|-------|-----------------------------------|--------------|
| **Quick** | registry, website (8 pages), Wikipedia, news headlines (90 days) | lookup | quick | extraction + one merged annotations/analysis call | 2–4 min |
| **Standard** (default) | + public records, news articles (1 year), PDF accounts, 10 years of figures | lookup | standard | extraction, annotations, analysis | 4–10 min |
| **Deep** | + annual reports for earlier years, OCR of old scans, 5 years of news | both | deep | + research | 12–30 min |

| Engine | Who does what | Cost |
|--------|---------------|------|
| **Claude Code** (default) | Every step on Claude Code, full text, models from 7.2. Falls back to local per step (5.10) | Plan usage only |
| **Local only** | Every step on Ollama: v1 extraction, local annotations, local draft analysis; Tavily instead of research | Free (slow on CPU) |
| **Mixed** | Pick per step (e.g. Claude Code analysis, local extraction to save plan usage) | Plan usage for the Claude steps |

The old "Offline" preset becomes "any preset + Local only".

### 6.2 The toggles (everything a preset sets can be changed)

- **Sources**: one switch per source (the 7 v1 `--skip` sources plus website, Wikipedia, news,
  news articles, Tavily, PDF accounts).
- **Method**: *Informant lookup* / *Claude research* / *Both*.
- **Depth**: quick / standard / deep (pages, news window, token budget, financial years).
- **Financial years**: 5 / 10 / all.
- **Engine**: Claude Code / Local only / Mixed; with Mixed, a model per step (extraction,
  annotations, analysis, research), or "off" for any step.
- **If Claude Code can't run**: use local (default) / defer until later / stop.
- **Usage ceiling**: don't start a Claude step once the 5-hour window is above this (default 95%).
  Facts already gathered are always saved, and the run record says what fell back.

### 6.3 CLI

```sh
informant lookup greggs --preset deep                  # Claude Code engine, Opus
informant lookup 00502851 --method both --depth standard --years all
informant lookup 00502851 --engine local              # free; every step on Ollama
informant lookup 00502851 --engine mixed --extract ollama/qwen3:4b --analysis claude_code/claude-opus-5-6
informant lookup 00502851 --fallback defer            # if Claude Code is out, skip LLM steps for now
informant lookup 00502851 --estimate                  # print the usage estimate and exit
informant analyse --pending                           # upgrade local drafts once usage resets
```

The old flags (`--no-llm`, `--no-web`, `--skip`, `--registry basic`…) keep working and map onto
the options object.

---

## 7. Usage per lookup and model choice

v2 runs Claude through Claude Code on the user's plan, so a lookup costs **plan usage, not money**.
The paid API is not used (D6). Plan usage is limited by a 5-hour window and a weekly limit, which
Night Shift jobs share.

### 7.1 Measuring plan usage

Anthropic doesn't publish how many tokens a plan's windows hold, so v2 measures instead of guessing:

- **Tokens** per call come from Claude Code's JSON `usage` (input, output, cache reads and writes).
- **Plan share** comes from the `rate_limit_event` in the stream (5-hour and 7-day `utilization`),
  read before and after each call (`window_before`/`window_after` in 4.2). Over a few lookups this
  gives "a Standard lookup uses about N% of the 5-hour window" for each model.
- **Equivalent cost**: Claude Code also reports `total_cost_usd`. On a plan that is an estimate at
  API prices, not money spent. It is kept because it is a fair way to compare runs and models, and
  the UI labels it "equivalent cost".

### 7.2 Which model for each step

Lookups are rare, and the point of each one is the best possible result. So **every Claude step
defaults to the most capable model, Opus 5.6** (also v1's default in `llm/models.py`). A step may
move to a cheaper model only if that loses no quality (D11):

| Step | Default | Candidate to save usage | Rule |
|------|---------|-------------------------|------|
| Extraction | Opus 5.6 | Sonnet 5.6 | Moves only if it passes the test below in stage 3 |
| Financial annotations | Opus 5.6 | none | Always Opus (judgement about causes) |
| Analysis | Opus 5.6 | none | Always Opus (the main product) |
| Research | Opus 5.6 | Sonnet 5.6 for the search loop | Moves only if it passes the test below in stage 5 |

**The no-quality-loss test**: run both models on the same five reference companies' evidence.
The cheaper model passes only if, on every company, (a) its verified-item count is at least 95% of
Opus's, (b) its verification rate is no more than 2 points lower, (c) a field-by-field diff shows
nothing important missing (products, funding, history, website), and (d) the user, reading the two
side by side without labels, doesn't prefer Opus. If it fails any of these, the step stays on Opus.
The test is a script (`scripts/compare_models.py`) so it can be rerun when new models come out.

Steps that don't need a model are not sent to one: change detection, materiality, the pack
builder and the verifier are code.

### 7.3 Rough sizes (replaced by measured figures after stage 3)

Assumptions for a mid-sized company: standard pack 150k tokens, deep pack 400k. Analysis output
~8k tokens, annotations ~3k, extraction ~3k. Research loop ~25 searches and ~250k cumulative input.

| Run (Opus 5.5 prices throughout) | Input tokens | Equivalent cost |
|---------------------------|-------------:|----------------:|
| Standard: extraction + annotations + analysis | ≈ 450k (≈ 150k new if the pack is cached across calls) | ≈ $1.10–2.00 |
| Deep: the same with a 400k pack | ≈ 1.2M (≈ 400k new if cached) | ≈ $2.60–5.00 |
| + Claude research | + ≈ 250k | + ≈ $0.90 |

Equivalent cost uses Anthropic's published prices checked 2026-12-19 (Opus 5.5: $4 / $20 per
million input / output tokens, cache reads $0.20). They live in `llm/pricing.py` with that date and
are used only for the estimate shown before a run. The ranges depend on whether the pack is cached
across calls (7.4). Stage 3 replaces this table with measured tokens and plan share.

### 7.4 Keeping usage down without losing quality

- **Prompt caching across calls**: extraction, annotations and analysis start with the same
  evidence pack. Separate `claude -p` calls may or may not reuse the cache for it (Claude Code
  puts its own system prompt first, and the cache lasts minutes). Stage 3 measures
  `cache_read_tokens` on back-to-back calls. If they don't share it, the alternative is one Claude
  Code session per lookup (`--session-id`, then `--resume` for the next step), so later steps are
  follow-up turns on the same context.
- **Re-analyse without re-gathering** (5.9), and v1's LLM cache: the same model, prompt and text
  give the cached answer.
- **The usage ceiling** (4.2) and per-step fallback (5.10), so a lookup never empties the window.
- **Pick the engine per lookup**: "Mixed" with local extraction saves the largest single input
  when usage is tight.

### 7.5 What the user sees

- **Before**: the options panel shows "≈ 450k tokens · about N% of your 5-hour window · ~8 min",
  plus the current 5-hour and weekly use, updated as toggles change. It comes from
  `POST /api/estimate` **[GUI]** / `--estimate`. If the estimate would cross the ceiling, it says
  which steps would fall back to local.
- **During**: each `llm`/`analysis`/`research` progress event carries tokens so far, and any
  fallback as it happens.
- **After**: the run record in the profile, a "Run" panel on the company page, and the lines sent
  to MyHub's usage meter (`HUB_USAGE_FILE`, feature `informant-analysis` / `informant-research`).

---

## 8. UI changes **[GUI]**

### 8.1 New lookup / Recheck: the options panel

```
┌ New lookup ───────────────────────────────────────────────────────────────┐
│ Company  [ greggs                                   ]                      │
│ Preset   ( Quick ) ( ● Standard ) ( Deep )                                 │
│ ▸ Sources   12 of 14 on                                                    │
│ ▸ Method    Informant lookup                                               │
│ ▸ Depth     Standard · 10 years of accounts · news for 1 year              │
│ Engine   ( ● Claude Code ) ( Local only ) ( Mixed )                        │
│ ▸ If Claude Code can't run   Use local models                              │
│ Claude plan: 5-hour window 38% · week 61%                                  │
│ Estimate ≈ 450k tokens · ~6% of the 5-hour window · ~8 min  [ Run lookup ] │
└───────────────────────────────────────────────────────────────────────────┘
```

- Presets first. Each "▸" row opens in place (progressive disclosure), and changing anything
  switches the preset to "Custom".
- The source toggles are grouped (Registry · Web · News · Public records) and keep v1's hints. The
  Tavily switch stays off by default (limited allowance).
- **Fix**: `jobs.py` `BACKENDS` lists only `claude` and `ollama`, while TheInformant's default is
  `claude_code`. Model choices become `{backend, model}` with `claude_code` and `ollama`; the paid
  API is no longer offered in the GUI. "Mixed" opens one picker per step (extraction, annotations,
  analysis, research).
- The plan meter shows the last `rate_limit_event` reading (refreshed by any Claude Code call; a
  tiny Haiku "ping" call is **not** made just to read it). When Claude Code isn't installed or
  signed in, the Engine row says so and preselects Local only.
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
- **Run**: the options used, time per stage, tokens, plan share and equivalent cost per call,
  every fallback with its reason, and what was skipped.
- **Re-analyse** button (with a model picker and an estimate) next to "Show in network".
- **Local drafts**: an analysis with `tier="local_draft"` has a banner "Local draft (written by
  <model> because Claude Code was <reason>) · Upgrade with Claude". The company list marks such
  companies, and the home page shows "N waiting for Claude · Upgrade all" when there are any.

Old profiles (no `analysis`) show the v1 layout with a "Write analysis" button. As the GUI rules
already require, every field is treated as optional.

### 8.3 API **[GUI]**

| Endpoint | Purpose |
|----------|---------|
| `POST /api/lookups` | now accepts `{query, options: LookupOptions}` (old flat options still accepted) |
| `POST /api/estimate` | options → `{tokens, window_share, minutes, equivalent_usd, fallbacks_expected, notes}` |
| `GET /api/claude-status` | installed / signed in, last 5-hour and weekly use, reset times |
| `POST /api/companies/{n}/analyse` | queue a re-analysis job (same job queue) |
| `POST /api/upgrade-pending` | queue re-analysis for every profile with `pending_claude` |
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

### Stage 0: groundwork (options, engines, usage ledger, fallback)

- `LookupOptions` + presets + engines, with `research_company(options=…)`. Old kwargs are
  translated into it.
- `Completion` carries usage. Claude Code fills it from its JSON `usage` and the stream's
  `rate_limit_event`; Ollama from `prompt_eval_count`/`eval_count`. (The v1 API backend fills
  tokens only; it gets no other v2 work.)
- **The fallback runner** (5.10): a `run_step(step, options)` wrapper that checks availability and
  the usage ceiling, calls Claude Code, classifies failures, and falls back to the step's local
  version, recording a `Fallback`. Every later stage's LLM step goes through it, so fallback is
  built once.
- `RunRecord` in the profile. `llm/pricing.py`. The `--estimate` skeleton.

Tests: every preset maps to the same kwargs v1 would have used (a table test). Old kwargs and new
options give identical calls into a mocked pipeline. Usage and window readings are parsed from
recorded Claude Code stream output and Ollama replies. Fallback runner, with Claude Code mocked:
not installed, signed out, a usage-limit reply, a reading above the ceiling, two timeouts; each
gives the right `reason` and calls the local version; after one usage failure later steps skip
Claude; `fallback="defer"` and `"stop"` behave as described; the engine `local` never starts
`claude`. Schema round-trip of old profiles (0.17 loads into 0.18).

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
- Claude Code extraction on the full pack (5.4), with source ids on each item.
- Measure real tokens and plan share on the five reference companies, and whether back-to-back
  calls reuse the pack cache (7.4); switch to one session per lookup if they don't. Update
  section 7.
- Run `scripts/compare_models.py` for extraction (Opus vs Sonnet, the D11 test). Extraction moves
  to Sonnet only if it passes.

**Stage 3b: local fallback for annotations and analysis.** The local draft prompt (5.10) and
`informant analyse --pending`. Benchmark the candidate local models on the reference companies on
each laptop (the `local-model-bench` kit), and set the per-machine default.

Tests: **the verifier carries most of the weight**: exact quote, normalised quote (curly quotes,
dashes, line-break hyphens), near match ≥ 90%, a quote from a different source (fails), an
invented quote (fails), a quote from a `claude_web_reading` (verifies with
`checked_against="claude_reading"`, counted separately in the stats), a number missing from the quote
(claim dropped), "£1.2m" vs 1,200,000 (passes), an officer's name (dropped), a figure contradicting
the fact layer (dropped). Pack builder: grade order, whole-source omission at the budget, no
mid-source cuts, the fact sheet first. The writer with a mocked completion returning a fixture
analysis; required sections enforced. Structured output rejected → note, no crash. Claude Code
extraction: items without a matching source id are dropped. Comparison script: the pass/fail
rules of D11 on fixture results (a 94% item count fails; a 3-point verification drop fails).
Stage 3b: the local draft has only the three fixed sections, `tier="local_draft"`, is verified by
the same verifier, and adds `analysis` to `pending_claude`; `analyse --pending` upgrades it and
clears the flag; the local pack stays under the local model's context.

### Stage 4: financial annotations

- `analysis/financials.py`: drivers for material changes, `stated`/`inferred`, open questions for
  unexplained changes.

- Local fallback: one call per material change with that year's narrative and news, `stated`
  only.

Tests: drivers attach to the right year and metric. Uncited drivers are dropped. A driver for a
non-material year is ignored. The annotation and analysis calls send the identical pack first
(asserted on the mocked Claude Code arguments, or the `--resume` chain if stage 3 chose
sessions). Local fallback: per-year input stays under the context limit; an `inferred` driver from
the local model is dropped.

### Stage 5: Claude research mode

- Gap list builder. Claude Code research run (stream-json, `--tools "WebSearch,WebFetch"`,
  blocked-site `--disallowedTools` rules, `--max-turns`, `--max-budget-usd`). A stream reader
  that captures each WebFetch and WebSearch result as evidence (`claude_web_reading`,
  `claude_search_results`). Grade cap. Website hand-off to the v1 website step. The local form
  (Tavily on the gap list) for the Local engine and for fallback.
- Run the D11 test for the research loop (Opus vs Sonnet). It moves to Sonnet only if it passes.
- **First task of the stage**: record a real Claude Code research run and confirm the stream-json
  output includes WebFetch/WebSearch tool results in full. If it doesn't, readings can't be
  captured and the research step falls back to Claude's final answer only, every claim from it
  shown as "unverified"; note this in the design and tell the user.

Tests (on the recorded fixtures): the subprocess arguments contain exactly those two tools, the
blocked-domain rules, the strict MCP config and the sandbox cwd. The stream reader turns each tool
result into one evidence document with the right URL, `text_is` and grade (a regulator's page →
C, not B). A reading whose URL is a private address or a blocked site is dropped with a note. A
budget-exceeded or max-turns exit → the readings captured so far are kept, with a note. A website
without the company number/postcode is rejected by the v1 step. Search count fed into the ledger.
Fallback: with Claude Code unavailable, each gap becomes one Tavily query within its allowance,
and the run record says research ran in its local form.

### Stage 6: GUI **[GUI]**

- Options panel with presets, engines, fallback choice, plan meter and estimate. Backends fixed.
  Local-draft banner and "Upgrade all". Analysis view with block renderers and citation popovers. The full-history financial charts with driver markers. Sources and Run
  panels. Re-analyse. New endpoints.

Tests: API tests (pytest) for option validation (an `{backend: "claude"}` choice is refused),
estimate, `claude-status` with Claude Code missing, upgrade-pending, analyse job, evidence endpoint (path
traversal refused: ids must match `S\d+`). `npm run build` (tsc) passes. Renderer unit tests if a
JS test runner is added (vitest; small). Manual smoke test against a scratch output folder, as the
GUI rules describe.

### Stage 7: finish

- `SCHEMA_VERSION` 1.0.0. README rewritten around presets. Tell Covr/Questioner's maintainers (i.e.
  the next Claude job) about `analysis` as the richer input. A JSON Schema export.

Tests: the whole suite, old-profile loading across 0.2 → 1.0 fixtures, and `informant schema`
output snapshot.

**Order and size**: stages 0–3 are what fix complaints 1 and 2 and should come first. Stage 2
can run in parallel with stage 1. Stage 3b follows 3 and must land before v2 is the default, so a
lookup never needs Claude Code to finish. Stage 5 depends on 1 and 3. Stage 6 can start its options-panel
half after stage 0.

---

## 10. Risks and how the design handles them

| Risk | Likelihood / impact | Mitigation |
|------|---------------------|------------|
| **Claude states things the sources don't support** (hallucination, or a quote that's real but doesn't support the claim) | Medium / high | Code-checked verbatim quotes. Figures must appear in the quote. Facts can't be overwritten. Uncited facts dropped. Unverified interpretations labelled. A low-support banner. Remaining gap: a real quote used out of context isn't caught. A later option is a "does this quote support this claim?" checking pass (Claude Code, or local when out of usage) (stage 3 can measure if it's needed). |
| **Prompt injection from web pages** ("ignore previous instructions…" in a page's text) | Medium / medium | The analysis calls have **no tools** (as v1). Research mode has only WebSearch/WebFetch: no files, shell or MCP, an empty sandbox cwd, and the prompt holds only public company data, so there's nothing private to leak. Output is schema-checked data, never executed. Readings from blocked sites or private addresses are dropped. Sources are wrapped in `<source>` tags, and the system prompt says their content is material, not instructions. |
| **Plan usage runs out** (Opus everywhere uses more; a deep run is a noticeable share of the 5-hour window, and Night Shift shares the weekly limit) | Medium / medium | Estimate shown as plan share before the run. `usage_ceiling` checked before each step. Per-step local fallback, so the lookup still finishes; local drafts upgraded later without re-gathering. Engine "Mixed" to save usage by choice. A high `--max-budget-usd` stops only runaway loops. |
| **Local fallback output is weak** (small CPU models, small context) | High / medium | Every local output goes through the same verifier, so unsupported claims are dropped. Local drafts are labelled and listed for upgrade. Local annotations limited to `stated` reasons. The local model is chosen by benchmark per laptop (stage 3b). |
| **Claude Code CLI changes** (flags, JSON output, `rate_limit_event`) | Medium / medium | v1 already parses defensively. Tests pin the exact arguments and parse recorded streams. If the usage reading disappears, the ceiling check is skipped and only real usage-limit failures trigger fallback. One module (`backends/claude_code.py`) to fix. The local engine keeps everything working meanwhile. |
| **Long runtimes** (deep: 10–25 min) | High / low | Progress events per step. Results cached per document. Re-analyse is separate from gathering. Presets make Quick the obvious fast option. |
| **Older iXBRL taxonomies and scanned years** give gaps or misreads | High / medium | Fixtures per era. Missing years shown as gaps with reasons. OCR years marked with `method`, and never used to make an annotation "stated" unless the quote verifies. |
| **Robots.txt / site terms** when fetching more pages and articles | Medium / medium | Everything The Informant fetches itself goes through the existing polite Crawler (robots, 1 s delay, bot-wall detection, size caps). Paywalls are not bypassed. Search engines' result pages are never scraped (as v1). Claude research pages are fetched by Claude Code's (or Anthropic's) fetcher, whose robots.txt handling is outside our control; we limit *which* sites it may visit with the blocked-domain rules. |
| **Claude's web readings misstate a page** (WebFetch returns a model's reading, so a "verified" quote can still differ from the page) | Medium / medium | Ask WebFetch for verbatim passages. Mark these citations `claude_reading` and show them differently. Cap their grade at C, so serious claims need two readings or are written as "reported by". Never let them change the fact layer. Link to the page for a manual check. If this proves a real problem, the fallback is the earlier design: The Informant re-fetches pages Claude found (no paid API needed). |
| **Storing full text of third-party pages** | Low / low | Personal, local use only. `evidence/` is git-ignored. `prune` command. Quotes in the profile are capped at 300 characters. |
| **Naming individuals** — full raw text is full of names | High / medium | v1's people check runs on every claim. The prompt asks for roles. Drops are recorded. See Q1. |
| **Bigger profiles slow the GUI** | Medium / low | The evidence text lives outside the profile. The analysis is perhaps 20–60 KB. The company list reads `index.json`, not profiles. |
| **Schema churn breaks Covr / Questioner** | Low / medium | Changes only add fields. `insights` kept and still filled. 1.0 marks the stable point. |
| **Over-reliance on one provider** | Low / medium | Facts and gathering work with no LLM at all. Every LLM step has a local version (the Local only engine), so The Informant works fully, if less well, without Claude. |

---

## 11. Decisions (logged for review)

| # | Decision | Chosen |
|---|----------|--------|
| D1 | Language for v2 | Stay in Python (per-lookup job, I/O-bound); no Rust rewrite |
| D2 | Where the analysis and raw sources live | Analysis inside the profile JSON; full source text in a content-addressed `evidence/` store beside it |
| D3 | How citations are checked | Verbatim quotes checked by code against stored text (no second LLM pass, for now) |
| D4 | How Claude research reaches the web | **Revised by the user:** cite Claude's browsing directly. WebFetch/WebSearch results are captured from the run and stored as evidence; The Informant does not re-fetch them |
| D5 | How dynamic sections are structured | Claude picks sections; each built from 6 fixed block types; 2–3 required sections |
| D6 | Default model and route | **Revised by the user:** a Claude Code engine does every LLM step, extraction included, on full text with Opus 5.6; local models are the free fallback and a "Local only" engine; the paid API gets no v2 work |
| D7 | How lookup options are expressed | One `LookupOptions` object: presets (Quick/Standard/Deep) for gathering, engines (Claude Code/Local only/Mixed) for the LLM work, plus per-toggle overrides |
| D8 | How far back the financial history goes and how reasons are found | All iXBRL filings up to 10 years by default (older scans at Deep); code detects material changes; Claude explains only those, from cited narrative |
| D9 | How citations to Claude's web readings are checked and trusted | Quotes checked against the stored WebFetch reading, labelled "via Claude's reading", grade capped at C (the API variant was dropped with D6) |
| D10 | What happens when Claude Code can't run (usage out, not installed, signed out) | Per-step fallback to local models by default (local draft analysis, labelled, verified, queued for "Upgrade with Claude"); "defer" and "stop" available per lookup; nothing upgrades automatically |
| D11 | When a step may use a cheaper model than Opus | Only after a measured no-quality-loss test on five reference companies; analysis and annotations always Opus; extraction and the research loop are the candidates |

## 12. Open questions for the user

- **Q1 People.** The v1 rule keeps individuals out (roles only). For interview prep, knowing
  who the CEO is and what they have said publicly is useful. Should the analysis be allowed to
  name the *current* CEO/chair as published by the company itself? The design keeps the v1 rule
  until you say otherwise.
- **Q2 Usage ceiling.** *(Replaces the old spend question, which the user answered: Claude Code
  only, no paid API.)* Is 95% of the 5-hour window the right point to switch to local models, or
  should lookups also leave a margin of the weekly limit for Night Shift (for example, fall back
  above 90% of the week)?
- **Q3 Covr and Questioner.** Should they switch to reading `analysis` (richer, cited) once 1.0
  lands? That's a small follow-up job in each repo.
