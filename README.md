# TheInformant

Researches UK companies and writes one structured JSON profile per company,
ready for a separate visualisation/categorisation program to consume.

## Setup

```sh
uv sync                 # Python itself and every package, at the versions in uv.lock
uv sync --extra scan    # optional: a second OCR engine, so fewer scanned figures stay unverified
uv run informant setup  # everything else (below), and a .env for your key
```

`setup` installs what's missing and is safe to run again; `--check` only reports. Run it after an
update too, since each Playwright version needs its own browser build. It looks after:

- **Chromium**, the windowless build: reads websites built with JavaScript.
- **Tesseract** (through winget): OCR for scanned, PDF-only accounts. Windows may ask for permission.
- **Claude Code** (its own installer, which keeps it up to date): the AI steps, on your Claude plan.

It tells you if you still need to sign in to Claude or paste your Companies House API key into `.env`.

Get a free key at https://developer.company-information.service.gov.uk/
(register, create an application, add a **REST** API key).

## Usage

```sh
uv run informant search "greggs"          # list matches
uv run informant lookup 00502851          # by company number
uv run informant lookup "greggs plc"      # by name (uses the top match)
uv run informant lookup 09446231 -w monzo.com   # tell it the website
uv run informant lookup 00502851 --no-llm # skip Claude extraction
uv run informant lookup 00502851 --no-web # Companies House only
uv run informant schema > schema.json     # JSON Schema for downstream programs
uv run informant model                    # pick the LLM from a numbered list
```

## Choosing the LLM

`uv run informant model` lists the Claude models and every model installed in
Ollama, then saves your pick to `.env`. You can also pass a choice directly:
`uv run informant model 3` or `uv run informant model gemma4:12b`.

- **Ollama (free).** Runs a local model through [Ollama](https://ollama.com). Install a
  model with `ollama pull <name>`. Local models are slower (minutes per company on a CPU)
  and less accurate than Claude, but cost nothing.
- **Claude Code (your Claude plan).** Runs your own installed [Claude Code](https://claude.com/claude-code),
  signed in with your Claude account: no API key. It runs headless with every tool switched off, so it only
  reads the page text and answers. Set `CLAUDE_CLI` if `claude` isn't found. This is what `auto` picks when
  Claude Code is installed.
- **Claude API (paid).** Needs `ANTHROPIC_API_KEY` in `.env`. If the key is missing or rejected and
  Claude Code is installed, your Claude plan is used instead, with a note saying so. It never works the
  other way round: nothing switches to the paid API by itself.

The default Claude model is `claude-opus-5-6`. `uv run informant model --check` asks Claude Code which models
your plan has now (one very short question per family, no API key) and adds new ones to the list. Claude Code
only knows the models its installed version ships with, so run `claude update` first.

`INFORMANT_LLM` is `claude_code`, `claude` (API), `ollama` or `auto`. `INFORMANT_MODEL` picks the Claude
model for both Claude routes; when MyHub starts the module, the model you gave it there (`HUB_CLAUDE_MODEL`)
takes its place.

Each profile records which model filled its LLM fields in `website.llm_model`.

Profiles are written to `output/<number>-<name>.json`.

## What comes from Companies House

All of this is exact registry data: no LLM, no scraping, about 4 seconds per company.

- **Core**: name, status, SIC codes, registered office, officers, persons with
  significant control, recent filings, whether accounts are overdue.
- **Filed accounts** (`financials`): turnover, profit, net assets, cash and employees,
  read from the figures tagged in the filed accounts (iXBRL), from up to 10 filings (about
  11 years). Small companies often file no profit and loss account, so turnover may be absent.
- **The parent's group accounts** (`financials.parent_accounts`): a subsidiary excused its own
  audit files its parent's consolidated accounts under its own number. They are listed by year end
  with a link and labelled as the parent's. The newest three are read for the parent's explanation
  of results (`financials.parent_drivers`, `parent_reasons` step, needs Claude), each labelled as
  about the group, a segment or the company itself. No figure of the group's is mixed into the
  company's own. See [docs/parent-accounts.md](docs/parent-accounts.md).
- **Banks and insurers** have no turnover, so they get their own figures, and neither turnover
  nor cash is shown. They are recognised by SIC code (bank 64191; insurer 65110, 65120, 65201,
  65202; not insurance brokers). Profit is always statutory, never "adjusted" or "underlying".

  | | Figures shown |
  |---|---|
  | Bank | total income (after interest paid, not gross "revenue"), profit before tax, total equity, customer deposits |
  | Insurer | insurance revenue and/or gross premiums written, profit before tax, total equity |

  The insurer's two top lines are different measures (accounting changed in 2023), so they are
  separate fields (`insurance_revenue`, `gross_written_premiums`) and are never joined into one
  series. Total equity is the `net_assets` field. Tagged filings have no reliable total income,
  deposits or premium figures, so those come from the PDF readers below. They have been tried on
  15 real scans ([docs/bank-insurer-scan-test.md](docs/bank-insurer-scan-test.md)).

  The Companies Act bank format prints no total income line, and often no equity total (its "Total
  liabilities" includes capital and reserves). Both are then added up, only when the whole statement
  agrees with the sum, listed in the period's `calculated` list and shown with `†`. A bank reporting
  under international standards with no total income line shows none.

  Each period's `from_pages` list names the figures read from a scan or a PDF, whether or not they
  passed a check. A year's `method` is only its main source: an `ixbrl` year can hold some.
- **Charities** (those with scanned accounts) have their income read from the Statement of
  Financial Activities, as two fields of their own: `charity_income` (everything received, donations
  and grants included: **not turnover**) and `charity_net_income` (income less expenditure, negative
  when more was spent: **not a profit before tax**). Only the Total column is read, never a fund
  column, and in group accounts only the consolidated statement. See
  [docs/charity-accounts.md](docs/charity-accounts.md).
- **Scanned accounts** (large companies, groups, banks): Companies House stores these as
  images. See [Scanned accounts](#scanned-accounts) below.
- **ZIP accounts** (listed companies, ESEF format): the annual report inside the ZIP is read
  directly, with exact tagged figures and real text. See [docs/zip-accounts.md](docs/zip-accounts.md).
- **Share capital** (`capital`): allotments, buybacks and cancellations. An allotment
  means new shares were issued, usually a funding round or a share scheme.
- **Charges** (`charges`): mortgages and other security, with the lenders' names and
  whether each is still outstanding.
- **Ownership** (`ownership`): corporate owners traced upward as far as the UK
  register goes, and the people registered as controlling it. A parent not on the UK register
  (usually an overseas one) is where the UK trail ends, not necessarily the top of the group.
- **Related companies** (`related_companies`): other companies that share current
  officers (sister companies, holding companies, earlier ventures).
- **Risk flags** (`risk`): rules over the facts above, each with its evidence.
  `high` = formally wrong (overdue accounts, insolvency, strike-off notice);
  `warning` = a pattern worth a closer look (several directors leaving, late accounts,
  shrinking balance sheet); `info` = worth knowing (new shares issued, headcount change).
  A flag is a prompt to look closer, not a verdict.

`--registry basic` keeps just the core (and the flags that need only the core).

## The ultimate parent

`ultimate_parent` names the company at the top of the group, its country, and where that was read
(`found_in`), with the wording or register entry as `evidence`. In order:

1. **The latest accounts**: the sentence naming the ultimate parent or controlling party. It is
   read by rules, not a model, from tagged (iXBRL and ZIP) accounts, and from scanned or PDF
   accounts when those are read (a full lookup with an LLM). A name is only taken if it ends in a
   legal form or the sentence says where it is incorporated; two different names give neither.
2. **The PSC register**, followed up to the top. A foreign company there is taken (it may have a
   parent of its own, which the note says). A UK company with nothing above it is only taken if it
   is a plc or is controlled by people: otherwise it may just be a subsidiary.
3. **GLEIF's** ultimate parent, for the company or the UK company the chain stops at.

Otherwise it says "parent not identified". Names are never matched by likeness. What has been
tried: [docs/overseas-parents.md](docs/overseas-parents.md).

## An overseas parent's group accounts

When a parent is incorporated abroad (named by the accounts note, the LEI record or the PSC
register), the lookup searches for its consolidated accounts and puts them in `overseas_parent`.
They are **the parent group's figures, never this company's**: each year carries the parent's name,
currency, accounting standard and year end, and nothing is converted or mixed into `financials`.

| Parent | Source | Gives |
|---|---|---|
| Norwegian | Brønnøysund register | 3 years of group figures, PDFs of the filed accounts |
| EU, EEA listed (not German or Irish) | filings.xbrl.org, by LEI | 2 years of figures, links to 3 annual reports |
| Files with the US SEC (US, or a 20-F filer) | SEC EDGAR | 3 years of figures, links to 10-K or 20-F |
| Anything else, or nothing found | | "parent accounts not found", the parent's name and country, a register link |

None needs a key. **SEC EDGAR is off until you set `INFORMANT_SEC_CONTACT`** (the SEC asks for a
contact address with every request; it is sent to sec.gov only). filings.xbrl.org is slow and
incomplete. A parent is matched on legal name and country; if two companies fit, neither is taken.
Skip it with `--skip overseas`. What has been tried: [docs/overseas-parents.md](docs/overseas-parents.md).

With Claude, the parent's **own explanation of its results** is then read from its newest annual
report (ESEF XHTML, the 10-K or 20-F discussion, or Norway's PDF) into `overseas_parent.reasons`,
in English with a quote in the report's language. Each is labelled as about the parent's group, a
division, or (only if the quote names it) this company. One model call per report, cached; the
download can be 100 MB, and a scanned report takes several minutes to OCR.
`INFORMANT_REASONS=off` turns it off.

## Group accounts parents

A subsidiary's accounts notes must name who draws up the group accounts that include it. When
the latest accounts are iXBRL, the passages about group accounts are cut from the document and
an LLM reads `smallest_group_parent` and `largest_group_parent` from them (`accounts_parents`,
full registry depth; skipped without an LLM or if no passage mentions group accounts). A name or
address that isn't in those passages is dropped. `--no-pdf-accounts` doesn't turn this off;
`--no-llm` does. For PDF-only accounts, step 2 below reads the same two fields.

## Scanned accounts

Large companies file accounts that Companies House keeps only as scanned pages. Two steps read
them (a third, below, reads why results changed), and `--no-pdf-accounts` skips them all.

**1. Every scanned filing, by OCR and table rules** (`accounts_scan`; needs Tesseract, no LLM).
Up to 10 filings are read, giving about 11 years of turnover, operating profit, profit before
and after tax, net assets and cash (for banks, insurers and charities, the figures listed above
instead of turnover and profit).
Amended accounts replace the originals. A quick pass over every page finds the statements, which
are then read at full detail.

A figure counts as **verified** only if something confirms it: it adds up with the rows around
it, the next year's accounts print the same figure as their comparative, or two different OCR
engines agree (the second engine needs `uv sync --extra scan`, and re-reads only the filings
behind a doubtful figure). Where the next year's accounts restate a figure, theirs is used and
a note says so.

Where the group's figures sit beside the parent company's (or a charity's), the group's are read:

- **Two pages side by side on one sideways page**: the page is cut at its blank middle margin and
  each half is read on its own. In group accounts a half headed "Company" or "Charity" is never
  used. If both halves hold the same statement and neither heading says whose it is, the figures
  are never marked verified.
- **One table with the same two years twice**: the pair headed "Group" is read, on either side.
  Without headings that settle it, the left pair is shown, unverified.

**2. The newest accounts, by an LLM** (`accounts_pdf`): principal activities, employees,
auditor, ultimate controlling party, the parents whose group accounts include the company
(`smallest_group_parent`, `largest_group_parent`), substantial shareholders, and any figure
step 1 left empty. The text comes from the company's own annual report (a text PDF found through its
website, investor or corporate site, sitemap or Wikipedia references, accepted only if it names
the company and the exact year-end date), or else from an OCR of the filed scan. The LLM copies
figures as printed; code converts the units and drops any figure that isn't on the pages. It can
still take the wrong row or column, so **its figures are always unverified**.

**3. Why results changed, in the company's words** (`accounts_reasons`; needs Claude). For every
PDF-only filing, the pages before the auditor's report and the turnover or segment note are read
with their text kept page by page, and Claude is asked once per filing for each change the company
explains. Code keeps a reason only if its quote is on a page (90% match, for OCR slips), takes the
page number from the match, and requires every number in the reason to be in the quote and on the
page. A reason attaches to a figure in the table only if the company's measure is that figure:
"adjusted", "like-for-like" or one division's profit is shown under the company's own name. A year
with nothing says "the accounts give no reason". Results are in `financials.drivers` and
`financials.accounts_read`, and each filing is read once and cached. The first lookup makes up to
ten calls on your plan; `INFORMANT_REASONS=off` turns this step off.

**Unverified figures** are listed by name in each period's `unverified` list, and shown with `?`
in the terminal. They may be wrong, so nothing acts on them: they raise no risk warnings, are
left out of change reports, and are marked as doubtful in what the insights model is given.
"Verified" is strong evidence, not proof: check an important figure against the document
(`source_url`). `method` says how a year was mainly read (`ixbrl`, `annual_report` or `ocr`).
Where sources overlap, figure by figure: tagged filing, then verified OCR, then the annual
report, then unverified OCR.

Where a statement shows both "underlying" and "statutory" (or segment and "Total") columns, the
statutory or total one is read; if it can't be told apart, the figures stay unverified.

The first lookup of a large company takes about a quarter of an hour (ten filings of 100-200
pages; measured on Wates Group); readings are cached, so later lookups don't repeat them.

## How the website stage works

1. **Find the site.** Uses `--website` if given. Otherwise it tries Wikidata (only
   when `INFORMANT_CONTACT` is set), then guesses domains from the company name.
   A guessed site is kept only if it shows the company number or registered
   postcode (UK companies must show their number on their website), or has the
   name in its page title.
2. **Crawl politely.** Fetches the homepage plus up to 7 key pages: about, products,
   investors, customers (case studies), careers, contact and news. Pages are matched by
   address first, then by short menu labels; legal pages (terms, privacy, cookies,
   regulatory notices) are skipped. Page kinds the homepage doesn't link are looked up in
   the site's sitemap (`INFORMANT_SITEMAP=off` disables this). Spare slots go to the
   homepage's other menu links, so a product page like `/eos/` is still read. It obeys
   robots.txt, waits 1s between requests, stays on the same site, and skips anything
   that blocks it, including bot-protection pages that come back as a normal page
   ("Pardon Our Interruption", "Just a moment..."): those are noted, never read as
   content. It never requests a private or local address (this computer, the home
   network), whether a link or a redirect points there; `INFORMANT_NETGUARD=off`
   disables that check. Pages are read up to 3 MB and annual-report PDFs up to 100 MB,
   and reading stops at the limit.
   If a page comes back nearly empty because JavaScript builds it (e.g. monzo.com),
   it reloads that page in a headless Chromium browser, and loads the rest of that
   site the same way. Control this with `--browser auto|always|never` (default auto).
3. **Extract without an LLM.** Role email addresses (info@, sales@...),
   phone numbers, company social accounts and tech stack. Also the facts the site
   declares about itself in machine-readable form (schema.org JSON-LD and OpenGraph
   tags): official name, description, logo, founding date, employee range, address.
   These go into `website.structured`, and are handed to the LLM as a fact sheet.
4. **Extract with an LLM** (Claude or a local Ollama model). Summary, sectors from a
   fixed list, tags, business model, target markets, products and offices.
   Every answer is checked before it's kept:
   - Sectors and business model are fixed lists in the output format itself, so a
     model can't invent a value.
   - Tags, products and sites must be supported by the page text; unsupported ones are
     dropped, with a note saying which. If fewer than three tags survive, the gap is
     filled with terms the pages themselves repeat.
   - An answer that copies the instructions is discarded.
   `--llm-strategy` controls how the text is sent:
   - `single`: everything in one call.
   - `staged`: the text is read in parts (about 9,000 characters each, up to 5 parts),
     each part yields notes, and a final call merges the notes into the profile. Local
     models are slow with long inputs, so this lets them finish large sites. A failed
     part is skipped, and each call has its own 20-minute limit. Every page still gets
     a fair share of the space. `INFORMANT_STAGE_CHARS` and `INFORMANT_MAX_STAGES`
     change the sizes (more parts read more of a big site, but take longer).
   - `auto` (default): one call for Claude; for Ollama, one call when the text fits
     (about 12,000 characters), otherwise staged.

Anything skipped or uncertain is recorded in `website.notes`.

## Wikipedia and Wikidata

Runs when `INFORMANT_CONTACT` is set (Wikimedia requires contact details in the
User-Agent; the value is sent to Wikimedia only). `--no-wikipedia` skips it.

- **Finding the entry**: Wikidata records Companies House numbers for many companies, so
  the lookup tries the exact number first. Otherwise it searches Wikipedia by name and
  accepts a result only if it is a UK entity with a matching name and no different
  company number.
- **Facts** (`wikipedia`): short description, the article's lead, founding year,
  industries, headquarters, parent organisation, stock listings with tickers, employee
  count, official websites. Founders and other people are not read.
- The whole article (history, operations, products, fundraising...) is handed to the LLM
  with the website's pages, minus sections about people (leadership, boards, lists of
  chairmen), which aren't recorded. If the company has no website, or you pass
  `--no-web`, the LLM still runs on the article. Wikidata's industries are added to the
  tags. Without an LLM, the description comes from the article's first sentences.
- **References** (`wikipedia.references`): every source the article cites, with the
  citation text and link, for further reading.

## History, funding and key facts

The LLM also records, from any source (website pages or Wikipedia):

- `history`: dated milestones (founding, launches, new markets, acquisitions, listings,
  rebrands, closures, legal events), oldest first.
- `funding.rounds`: funding rounds with year, kind (seed, Series A, IPO...), amount as
  written, and the investing organisations.
- `funding.shareholders`: organisations reported to hold shares, with the stake if given.
  Individual people aren't recorded; officially registered controllers are in `ownership`.
- `key_facts`: short, self-contained statements about the company.
- `findings`: whatever is particular to this company and has no field of its own: how it charges, what it
  depends on, a target with a date, a problem it admits. The model names the topic itself.
- `measures`: figures the company gives about itself, under its own name for them ("covers served",
  "aircraft on lease").

Findings and measures are open-ended, so each must carry a quote. Code checks that the quote is in the source
word for word and holds the figure claimed, and drops the rest. They're read from the website, Wikipedia and
PDF accounts, and feed the insights.

Every entry is checked against the source text: a milestone's year and most of its words
must appear there, investors and shareholders must be named there, and duplicates are
merged. Each entry records the page it came from.

## Questions for you

When a lookup can't settle something, it asks instead of guessing:

- which company you mean, when a name fits several on the register;
- the website, when none is found or nothing on it proves it's theirs;
- up to three points the company's own pages leave unclear.

Press Enter to skip and it carries on with its best guess. `--no-ask` turns questions off, and `--json` never
asks. Answers are saved in `answers`, aren't asked again, and are given to the model next time as facts from
you. Unanswered points stay in `open_questions`. From Python, pass `ask=` and `load_previous=` to
`research_company` (see [questions.py](src/informant/questions.py)).

## Customers

Every lookup lists the customers the material names (`customers`): organisations in case
studies, client lists, "trusted by" sections or contract announcements, with a few words on
how each is mentioned and the page it came from. Only organisations are recorded; names
must appear in the text; generic phrases and the company itself are dropped.

Each customer is then looked up on Companies House: UK companies get their number, registered
name and status (`match`: `exact`, `likely` or `none`; foreign companies stay unmatched).

Researching the customers themselves is optional, now or later. Each becomes its own
profile in the same folder, with the same options as the main lookup (customers' own
customers are listed but not researched further):

```sh
uv run informant lookup 09461711 --with-customers 5   # research up to 5 customers now
uv run informant customers 09461711                   # later: list a saved company's customers
uv run informant customers 09461711 --research -n 5   # later: research them
```

`index.json` links them both ways: each entry lists its `customers`, and `customer_of`
names the saved companies that list it as a customer.

## Web search

With `TAVILY_API_KEY` set (free key from https://tavily.com, about 1,000 searches a
month), web search fills gaps, at most 4 searches per lookup (`INFORMANT_SEARCH_MAX`):

- **Mentions** (`web_mentions`): one search for what other sites say about the company
  (trade press, directories, partner announcements). The snippets go to the LLM with the
  other material. Social networks, people-finder sites, the company's own site, Wikipedia
  and Companies House are left out.
- **A missing website**: when domain guessing and Wikidata fail, it searches for the
  company's name and number, and accepts a site only on the usual evidence (the company
  number or postcode on its homepage, or its name in the title).
- **An unlinked annual report**: when PDF-only accounts need the report and the site
  doesn't link it, it searches for it. The usual checks still apply, including robots.txt.

Searches are cached for 7 days, so re-running a company costs nothing. `--no-search`
skips web search. Search engines' own result pages are never scraped.

## Other public records

Free, official sources, none of which needs a key. Each one can be left out with
`--skip` (comma-separated, or `all`) or `INFORMANT_SKIP`:

| `--skip`    | Section            | What it adds |
|-------------|--------------------|--------------|
| `gleif`     | `lei`              | The company's Legal Entity Identifier record from GLEIF: parent companies as the company itself reports them (often a foreign parent the UK register doesn't show), subsidiaries with LEIs, securities issued (ISINs), and why no parent is reported (for example `NATURAL_PERSONS`: owned by people, who aren't named). Found by company number, else an exact UK legal name. |
| `overseas`  | `overseas_parent`  | An overseas parent's group accounts (see [above](#an-overseas-parents-group-accounts)). |
| `contracts` | `public_contracts` | UK public-sector contracts awarded to the company, from Contracts Finder (since 2015) and Find a Tender (see [Public contracts](#public-contracts)): buyer, title, value and dates. |
| `donations` | `political_donations` | Donations the company made to UK parties, referendum campaigners and politicians (the Electoral Commission's register, above the reporting threshold): recipient, amount, date, cash or in kind, with totals per recipient. The current and previous names are searched, and a donation counts only if the donor's company number is the company's (or, filed without a number, the exact name). Recipients are named, including politicians (public figures; `to_individual` marks them); individual donors are never read. Other UK companies in the group (parents from the ownership chain and the LEI record, subsidiaries with LEIs) are searched on their own company numbers and listed separately in `group`. `accounts_statement` quotes what the latest accounts say about political donations (directors' report), from the iXBRL filing, the annual report or the OCR text. |
| `jobs`      | `hiring`           | Open roles from the company's public job board (Greenhouse, Lever, Workable, Ashby, SmartRecruiters, Recruitee), counted by department and location. The board is found from the site's links; without one, the brand name is tried on Greenhouse and Workable, and accepted only if the board names the same employer and has open roles. Titles, teams and places only: no people. |
| `feeds`     | `website.posts`, `website.shop` | The site's own WordPress posts (`/wp-json`) or Shopify catalogue (`/products.json`), through the crawler, so robots.txt applies. |
| `domain`    | `domain`           | DNS records (email provider, services allowed to send its email, services the domain is verified with, DMARC policy), certificate transparency logs (subdomains, other domains on the same certificates) and the Wayback Machine (first and last snapshot; a domain older than the company is noted). |

Open roles, contract awards and posts also go to the LLM with the other material.
Analytics and tag IDs found in the pages (`website.analytics_ids`) link companies in
`index.json`: `shares_analytics_with` names saved companies whose sites carry the same
ID, which usually means the same organisation runs both.

## Public contracts

Two sources, both free with no key, listed together in `public_contracts`:

- **Contracts Finder**, searched live.
- **Find a Tender**, where most awards made since 24 February 2025 are published. Its API
  can't be searched by supplier, so the whole dataset is kept locally.

**The download.** The first lookup downloads about **134 MB** (the 2025 and 2026 files, as of
December 2026), and again whenever the copy is over a week old. It grows by roughly 90 MB a
year. Downloading and indexing took under a minute on a fast connection and leaves a 75 MB
SQLite database in `.informant_data/` (or `INFORMANT_DATA_DIR`); the downloaded files are then
deleted. If a refresh fails, the older copy is used and a note says so. `--skip contracts`
avoids both sources and the download. The bulk files are the
[Open Contracting Partnership's](https://data.open-contracting.org/en/publication/41) copy of
Find a Tender (Open Government Licence v3.0).

**Matching.** An award counts only if the company is one of the named suppliers. On Find a
Tender a supplier matches by Companies House number; where the notice gives no valid number,
by name without the legal suffix. A name match with a different number is a different company.
An award on both sources is listed once when buyer, title and award date all agree, so one
whose buyer is written differently on the two sites appears twice.

**Values.** Framework awards name many suppliers and show the whole framework's value, so only
awards won alone count towards `sole_supplier_value`. Even then a value is often a ceiling,
not money paid. `value_includes_vat` marks the Find a Tender awards that only publish a figure
including VAT. Notice links open in a browser; the program never fetches them.

## Property (HM Land Registry)

`property` lists the land and buildings in England and Wales registered to the company,
from HM Land Registry's "UK companies that own property" dataset (formerly CCOD): title
number, freehold or leasehold, address, region, price paid (when recorded), the date the
company became owner, its address on the title, and any other organisations on the title.
Totals cover freehold/leasehold counts, recorded prices, regions and acquisition dates.
Titles match on company number (plus entries filed without a number under the exact
current or previous name). Other UK companies in the group (as for donations) get totals
in `group`. The dataset covers titles owned by companies and other organisations only,
never private individuals. Prices are what was paid when the company became owner, not
today's values, and many titles have none.

It needs a free account at use-land-property-data.service.gov.uk (accept the licence for
the UK companies dataset) and its API key in `.env` as `LAND_REGISTRY_API_KEY`. The data
is published monthly as one full file (about 4.5 million titles, 1.6 GB of CSV) plus a
change-only file, so it is kept locally in a SQLite database (`.informant_data/`, or
`INFORMANT_DATA_DIR`; `informant cache --clear` leaves it alone):

```bash
uv run informant property --update         # first time: downloads the full file and builds the database
uv run informant property --update         # later: applies each new monthly change file
uv run informant property --update --full  # rebuild from the latest full file
uv run informant property                  # what the local copy holds
uv run informant property 00502851         # one company's titles, from the local copy
```

**Overseas companies.** HM Land Registry also publishes "Overseas companies that own
property in England and Wales" (formerly OCOD: about 91,000 titles, 37 MB). Accept that
dataset's licence too (same account and key); `--update` then keeps both copies, or pick
one with `--dataset ccod|ocod`. UK companies are never in it, so a lookup uses it for:

- the company's **overseas group companies**: corporate owners in the PSC chain registered
  abroad, and LEI parents and subsidiaries outside the UK. These have no Companies House
  number, so they match on their exact name, and a title is not counted when the owner of
  that name was incorporated in a different country (noted). They appear in `group` with
  `dataset: "ocod"` and `country`.
- an **overseas company registered here** (Companies House numbers starting FC, SF, NF or
  OE): its own titles come from the overseas dataset (`items[].dataset: "ocod"`).

Registration numbers from foreign registers in that dataset are kept out of
`company_number`. `informant property FC029833` or `informant property "EXACT NAME"`
searches the overseas copy.

During a lookup, the local copy is checked for a newer month at most once a day, and
change files are applied automatically (seconds). A lookup never downloads the full file:
if change files can't bridge the gap, it says to run `--update --full`. Without a local
copy, the section is empty with a note. Skip it with `--skip property`. The first titles
also go to the LLM as material (where the company's sites are).

## News

Recent headlines that name the company (default: the last 90 days, up to 20 articles).

- **Sources**: the Bing News RSS feed and the GDELT news API (both free, no key), plus
  the Guardian's API if `GUARDIAN_API_KEY` is set (free key from
  https://open-platform.theguardian.com/). Google News is not used: its robots.txt
  disallows its feed. GDELT is rate-limited and sometimes unavailable; that's noted, not fatal.
- **Matching**: the search uses the brand (from the website's domain, or a distinctive
  first word of the name) and the registered name. A headline is kept only if it names
  the company; everyday-word brands like "Next" must appear capitalised.
- **Judging** (if an LLM is enabled): one call rates every headline's tone (`sentiment`:
  -1, 0 or 1) and topic (deal, results, leadership, legal, expansion or closure...), and
  whether it is really about the company. Headlines it doubts are kept with
  `relevant: false` rather than dropped, because small models misjudge some genuine
  stories (e.g. "Nubank not pursuing Monzo takeover"). Small local models also tend to
  rate almost everything neutral.
- Only headline, link, publisher, date and the feed's snippet are kept; article text
  is never downloaded.

```sh
uv run informant lookup 00502851 --news-days 30   # a shorter window
uv run informant lookup 00502851 --no-news        # skip news
```

## Cache

Crawled pages and LLM answers are kept in `.informant_cache/` (set `INFORMANT_CACHE_DIR`
to move it), so a repeat lookup takes seconds instead of minutes, and a run that failed
part-way picks up where it stopped.

- **Pages** are reused for 7 days (`INFORMANT_CACHE_DAYS`). Each page in the profile records
  `fetched_at` (when it was really downloaded) and `cached`.
- **LLM answers** are reused whenever the model, the prompt and the text sent are all
  identical. Change any of them (pick another model, or the page changes) and a fresh call
  is made, so old companies can be re-extracted with a better model without re-crawling.

```sh
uv run informant lookup 00502851 --refresh    # re-download pages (unchanged pages reuse LLM answers)
uv run informant lookup 00502851 --no-cache   # ignore the cache completely
uv run informant cache                        # where it is and how big
uv run informant cache --clear                # empty it (--pages or --llm for one half)
```

`INFORMANT_CACHE=off` turns it off. The cache holds copies of public web pages; it's
ignored by git.

## Change tracking

Every save also keeps a dated copy of the profile in `history/<company number>/` next to
it (the newest 50 per company). The first time, the profile already saved becomes the
starting point, so changes show from the next lookup. After each lookup the CLI lists
what changed since the previous one:

```
uv run informant changes 09461711                     # latest lookup vs the one before
uv run informant changes 09461711 --since 2026-10-01  # vs the last lookup on or before a date
```

Changes are read section by section: name, status, registered office, SIC codes,
appointments and resignations, people with significant control, new filings, overdue
flags, new accounts and restated figures, charges (new or satisfied), share capital
filings, the owner chain, risk flags, the LEI record, contract awards, donations and the
accounts' statement on them, property titles bought or sold (title by title when all are
listed, else the count; group companies' counts), open roles, the email provider, subdomains and services, the
website's technology, products, customers and news. Timestamps and sources are ignored.
A section is compared only when both lookups checked it, so a `--no-web` run doesn't
report the website as gone; those are listed under `not_compared`.

`lookup --json` includes the comparison as `changes` (null for a first lookup), and each
`index.json` entry has `lookups`, `previous_lookup_at` and `changes_since_previous`.
`INFORMANT_HISTORY=off` turns it off.

## Relationship graph

`informant graph` reads every saved profile in the folder and writes `graph.json`: one
list of organisations (nodes) and one of links between them (edges), each edge with its
evidence, the source data and which profiles reported it.

| Edge | From |
|------|------|
| `owns` | the PSC ownership chain, the LEI direct parent, LEI subsidiaries |
| `ultimate_parent_of` | the LEI ultimate parent |
| `shares_officers` | current officers in common (Companies House; undirected) |
| `supplies` | named customers, and public-sector buyers (with award count and value won alone) |
| `invests_in` | funding-round investors and organisational shareholders |
| `donated_to` | donations to parties and campaign groups (the company's and its group's) |
| `co_owns_property_with` | organisations on the same Land Registry titles (undirected) |
| `shares_analytics_with` | saved companies whose sites carry the same analytics ID (undirected) |

Only organisations are nodes, never people: shared officers are an edge between the two
companies (their names, from Companies House, are the evidence), and donations to
individual politicians are left out. Nodes with a company number have the id
`ch:<number>`; a name-only mention (an investor, a customer) joins a numbered node with
exactly the same legal name, else stays `org:`, `body:` (public buyer) or `party:`.
Saved companies have `saved: true`.

```bash
uv run informant graph                    # build graph.json, show counts per link type
uv run informant graph 00502851           # one company's links, and paths to other saved companies
uv run informant graph 00502851 --hops 3  # search further
```

With two saved profiles that never mention each other, it still finds the connection,
e.g. Greggs and Softcat share a director. Paths go through any node, so two companies
selling to the same council, or donating to the same party, are connected in two steps.
Profiles saved with older schemas are read too (sections that no longer fit are left out).

## Output format

Defined in [src/informant/schema.py](src/informant/schema.py). Every section is
always present (empty when not yet populated), and every section carries
`sources` with a URL and `retrieved_at` timestamp so consumers can judge freshness.

| Section          | Source                 | Status  |
|------------------|------------------------|---------|
| identity         | Companies House        | done    |
| classification   | Companies House (SIC)  | done    |
| locations        | Companies House        | done    |
| people           | Companies House only   | done    |
| filings          | Companies House        | done    |
| financials       | filed accounts (iXBRL) | done    |
| capital          | Companies House        | done    |
| charges          | Companies House        | done    |
| ownership        | Companies House (PSC)  | done    |
| related_companies| Companies House        | done    |
| risk             | computed from the above| done    |
| website          | company website        | done    |
| products         | website + LLM          | done    |
| history          | website/Wikipedia + LLM| done    |
| funding          | website/Wikipedia + LLM| done    |
| key_facts        | website/Wikipedia + LLM| done    |
| tech_stack       | website                | done    |
| wikipedia        | Wikipedia + Wikidata   | done    |
| news             | Bing, GDELT, Guardian  | done    |
| web_mentions     | Tavily web search      | done    |
| customers        | LLM + Companies House  | done    |
| hiring           | public job boards (ATS)| done    |
| lei              | GLEIF                  | done    |
| overseas_parent  | SEC, filings.xbrl.org, Brreg | done |
| public_contracts | Contracts Finder, Find a Tender | done |
| political_donations | Electoral Commission | done   |
| domain           | DNS, cert logs, Wayback| done    |
| property         | HM Land Registry (CCOD)| done    |

## Using TheInformant from other programs

TheInformant is a standalone console program, and can also be driven by other
programs such as a GUI, in one of two ways.

### 1. Run it as a command (any language)

Add `--json` to any command. Then:

- **stdout** carries exactly one JSON object: `{"ok": true, ...}`, or
  `{"ok": false, "error": {"code": "...", "message": "..."}}`.
- It **never prompts** for input.
- The **exit code** says what happened:

  | Exit | `error.code` | Meaning |
  |---|---|---|
  | 0 | | success |
  | 1 | `internal_error` | unexpected bug |
  | 2 | `not_found` | no company matches |
  | 3 | `config_error` | missing or invalid settings (API key, model, options) |
  | 4 | `upstream_error` | Companies House or the network failed |

```sh
informant search "greggs" --json                 # {"results": [{company_number, title, status, ...}]}
informant lookup 00502851 --json --progress      # result on stdout, progress lines on stderr
informant lookup 00502851 --json --out-file D:/data/greggs.json
informant list --json                            # every saved profile, from index.json
informant model --json                           # model menu; `model qwen3:4b --json` sets it
informant version --json                         # program + output schema version
informant schema                                 # JSON Schema of the profile format
informant --env-file C:/path/informant.env lookup ...   # use a different settings file
```

`lookup --json` returns `path`, `index`, `matched_by` (`number` or `search`),
`alternatives` (other search matches), `warnings`, and the full `profile`.

**Progress.** With `--progress`, each step writes one JSON line to stderr:
`{"event": "progress", "stage": "crawl", "status": "done", "message": "5 pages read", "data": {...}, "ts": "..."}`.
Stages, in order: `resolve`, `companies_house`, `registry_details`, `wikipedia`,
`website_discovery`, `crawl`, `extract`, `llm`, `accounts_parents` (only when there is a note to read),
`accounts_scan`, `accounts_pdf`, `accounts_reasons`, `parent_reasons`, `overseas_parent`, `overseas_reasons`,
`news`, `save`. Status is `started`, `done`,
`skipped` or `failed`. `registry_details` also sends `progress` events naming each
step ("Reading filed accounts", "Tracing ownership"...).
During staged extraction, the `llm` stage also sends `progress` events with
`data.part` and `data.parts` ("Reading part 2 of 5", then "Combining notes").

**Output folder.** Profiles go to `--out <folder>`, or `INFORMANT_OUTPUT_DIR`, or
`./output`. Files are written atomically (to a temporary file, then renamed),
so readers never see half-written files. Each folder has an `index.json` listing
every profile (number, name, status, sectors, website, generated time, file name).
If the index goes missing, it's rebuilt from the profile files.

### 2. Import it (Python)

```python
from informant.pipeline import research_company
from informant.storage import save_profile

result = research_company("00502851", progress=lambda e: print(e.to_dict()))
path, index = save_profile(result.profile, out_dir=Path("D:/data"))
```

Failures raise `informant.errors.InformantError` subclasses, which carry the
same `code` and `exit_code` as above.

**One OpenBLAS thread.** `import informant` sets `OPENBLAS_NUM_THREADS=1` for your whole
process (and programs it starts) unless it is already set. Without it, loading numpy (the OCR
libraries do) reserves about 32 MB of private memory per processor, about 600 MB on a 20-thread
machine; the OCR does no matrix maths that would use the threads. If your own program needs
multithreaded numpy, set the variable yourself. It has no effect if numpy was imported before
informant. Measure with `scripts/blas_memory.py`.

## Tests and checks

```sh
uv run pytest            # tests: every service is mocked, no API keys or network needed
uv run ruff check src tests
```

GitHub Actions runs both on Linux and Windows for every push, plus a weekly
`pip-audit` scan of the locked dependencies for known vulnerabilities, and Dependabot
proposes dependency updates. Install with `uv sync --locked` so packages always match
the hashes in `uv.lock`.
