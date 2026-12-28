# Group parents from tagged accounts: test on random subsidiaries

28 December 2026. Until now `group_note` and `extract_group_parents` had only seen invented text.

## The sample

- Filings from Companies House's public daily accounts files (18, 19, 22, 23 and 24 December 2026,
  about 180,000 iXBRL filings), in a seeded random order. No API key.
- A subsidiary is a company whose public control page shows an active corporate owner with more
  than half. The test never reads the accounts, so it can't favour notes the pattern finds.
- **any**: 50 subsidiaries of any size (526 companies looked at).
- **large**: 30 more with filings of 200 kB or more (88 looked at), because few small companies
  have the note.

Each filing was read "by hand" by the AI doing this work (not by a person): every line about a
parent or group accounts, plus a sweep of every filing with no passage for any sentence about
consolidated or group accounts. The reader used `claude-opus-5-6` through Claude Code.

A "note" here means text saying who draws up group accounts that include the company. A line such
as "the controlling party is X" is not one, and the reader is meant to return nothing for it.

## Results

|                                    | any (50) | large (30) | total (80) |
|------------------------------------|---------:|-----------:|-----------:|
| Filings with a note                |        5 |          9 |         14 |
| **Before the fixes**               |          |            |            |
| Right parent                       |        5 |          5 |         10 |
| Passage found, reader gave nothing |        0 |          2 |          2 |
| Note missed by the pattern         |        0 |          2 |          2 |
| Wrong names                        |        0 |          0 |          0 |
| Wrong addresses                    |        0 |          0 |          0 |
| **After the fixes**                |          |            |            |
| Right parent                       |        5 |          9 |         14 |
| Wrong names                        |        0 |          0 |          0 |
| Wrong addresses                    |        0 |          0 |          0 |

"After" is measured on the same filings the fixes were made from, so it shows the faults are gone,
not how often the next 80 filings will be read correctly. With 14 notes, "no wrong names" is weak
evidence about the true error rate.

No filing without a note produced a parent. One large filing had a passage but no parent note (a
group's own accounts), and the reader rightly returned nothing.

## Faults found and fixed

| Fault | Seen in | Fix |
|---|---|---|
| "consolidated into the financial statements of X" not matched | 13631334 | new pattern branch |
| "The parent company X prepared consolidated financial statements" not matched | 07613794 | new pattern branch |
| "smallest identifiable group of assets" (impairment policy) taken as a note, and ranked first when the text is cut to length | NI042009, SC841313 | excluded |
| "included in the consolidated accounts of X" with no "smallest" or "largest": sometimes nothing came back | NI042009, 09147859 | the prompt now says: give X as the smallest, leave the largest empty |
| "the company's website" given as the address for copies (appeared once the missed note was found) | 13631334 | a mention of a website with no web address is dropped |
| A name with no three-letter word ("BP p.l.c.") was always thrown away | not in the sample; found reading the code | the whole name must appear in the text |
| Passages cached by the old pattern would be kept until the next year's accounts | code | the cache holds a version number |

The prompt rule is shared with the scanned-accounts reader, which was not re-tested.

## Still not handled

- Only the passages go to the model. In NI042009 the parent's office is printed in a separate
  "controlling party" note, so it is left empty.
- The second pattern branch stops at a full stop, so "group accounts of X Co. Ltd. are available"
  can be missed if no other wording matches. Not seen in the sample.
- "Largest" is left empty when a note names one parent without saying which it is, even when that
  parent is plainly the top one (Halma).

## Running it again

The daily files are only kept online for about 60 days, so a later run draws a different sample.
`OUT` should be an empty folder outside the source tree (`.nightshift-tmp` or similar).

```
uv run python scripts/group_note_sample/list_daily.py
uv run python scripts/group_note_sample/download_zips.py OUT/zips 2026-12-22 2026-12-23
uv run python scripts/group_note_sample/sample.py OUT/zips OUT/docs
uv run python scripts/group_note_sample/read.py OUT/docs OUT/read.json
uv run python scripts/group_note_sample/by_hand.py OUT/docs any
uv run python scripts/group_note_sample/sweep.py OUT/docs
```

## The 14 filings with a note

any: 02371124, 04625112, OC438974, SC841313, 04301104. large: NI042009, SC028084, SC253997,
00988034, 13631334, 00723352, 07613794, 09147859, 05492810.
