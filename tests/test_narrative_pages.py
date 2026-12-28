"""Which pages hold the company's own explanation of its results. All page texts are invented."""

from informant.sources.accounts_pdf import narrative_pages

COVER = "Example Widgets Limited\nAnnual report and financial statements\n52 weeks to 1 April 2025"
CONTENTS = ("Contents\nStrategic report 2\nDirectors' report 6\nIndependent auditor's report 8\n"
            "Profit and loss account 10\nBalance sheet 11")
STRATEGIC = "Strategic report\nTurnover rose because we opened two depots."
DIRECTORS = "Directors' report\nThe directors present their report on the strategic report's matters."
AUDIT = ("Independent auditor's report to the members of Example Widgets Limited\nOpinion\n"
         "We have audited the financial statements.\n"
         "In our opinion the strategic report is consistent with them.\nStrategic report\n")
STATEMENT = "Profit and loss account\n" + "\n".join(f"Line {i} 1,{i:03d} 2,{i:03d}" for i in range(12))
NOTE = "3 Turnover\nAn analysis by market:\nUnited Kingdom 12,345 11,002\nEurope 2,000 1,900"
FILLER = "We made more widgets this year."


def numbers(pages, topic="narrative"):
    return [p.number for p in pages if topic in p.topics]


def test_everything_before_the_auditors_report_plus_the_turnover_note():
    pages, notes = narrative_pages([COVER, CONTENTS, STRATEGIC, DIRECTORS, AUDIT, STATEMENT, NOTE])
    assert numbers(pages) == [1, 2, 3, 4]
    assert numbers(pages, "turnover_note") == [7]
    assert notes == []


def test_numbered_sections_inside_the_strategic_report_do_not_end_it():
    sections = ["6 Strategic report\n6.1 Our year", "7 Our markets\nSales fell abroad.",
                "8. Risks\nSteel prices."]
    pages, _ = narrative_pages([COVER, *sections, AUDIT, STATEMENT])
    assert numbers(pages) == [1, 2, 3, 4]


def test_mentions_of_the_auditors_report_are_not_its_heading():
    mention = ("Strategic report\nThe work of the auditor is described in the\n"
               "independent auditor's report on page 8.\nIndependent auditor's report on page 8.\n"
               "We have audited our suppliers.")
    pages, notes = narrative_pages([COVER, mention, DIRECTORS, AUDIT, STATEMENT])
    assert numbers(pages) == [1, 2, 3]
    assert notes == []


def test_a_list_of_sections_is_not_the_auditors_report():
    index = "Annual report\nStrategic report\nIndependent auditor's report\nAccounts"
    pages, _ = narrative_pages([COVER, index, STRATEGIC, AUDIT, STATEMENT])
    assert numbers(pages) == [1, 2, 3]


def test_no_auditors_report_falls_back_to_the_first_statement():
    pages, notes = narrative_pages([COVER, CONTENTS, STRATEGIC, DIRECTORS, STATEMENT, NOTE])
    assert numbers(pages) == [1, 2, 3, 4]
    assert numbers(pages, "turnover_note") == [6]
    assert "no auditor's report" in notes[0]


def test_no_landmark_at_all_keeps_the_document():
    pages, notes = narrative_pages([COVER, STRATEGIC])
    assert numbers(pages) == [1, 2]
    assert "whole document" in notes[0]


def test_long_front_part_is_cut_to_the_strategic_report():
    signed = "Outlook is good.\nThis report was approved by the board on 1 June and signed on its behalf by"
    texts = [COVER, CONTENTS, *[FILLER] * 3, STRATEGIC, *[FILLER] * 10, signed, DIRECTORS,
             *[FILLER] * 30, AUDIT, STATEMENT]
    pages, notes = narrative_pages(texts)
    assert numbers(pages) == list(range(6, 18))
    assert notes == []


def test_long_front_part_ends_at_the_next_section_without_an_approval_block():
    texts = [COVER, STRATEGIC, *[FILLER] * 10, DIRECTORS, *[FILLER] * 40, AUDIT]
    pages, _ = narrative_pages(texts)
    assert numbers(pages) == list(range(2, 13))


def test_long_front_part_without_a_strategic_report_heading_is_kept():
    pages, notes = narrative_pages([*[FILLER] * 45, AUDIT])
    assert len(pages) == 45
    assert "kept it all" in notes[0]


def test_accounting_policy_headed_turnover_is_not_the_note():
    policy = "Turnover\nTurnover is recognised when goods are delivered.\nStocks are held at cost."
    refused = "4 Turnover\nThe directors consider that an analysis would be seriously prejudicial."
    pages, _ = narrative_pages([STRATEGIC, AUDIT, STATEMENT, policy, refused])
    assert numbers(pages, "turnover_note") == [5]


def test_note_heading_near_the_foot_takes_the_next_page():
    foot = "\n".join(["Some policy text."] * 8) + "\n5 Segmental analysis\nUK 1,000 900\nEurope 2,000 1,800"
    pages, _ = narrative_pages([STRATEGIC, AUDIT, STATEMENT, foot, "Asia 3,000 2,700"])
    assert numbers(pages, "turnover_note") == [4, 5]


def test_auditors_report_naming_every_statement_is_still_found():
    opinion = ("Independent auditor's report to the\nmembers of Example Widgets Limited\nOpinion\n"
               "We have audited the balance sheet, profit and loss account, statement of cash flows,\n"
               "statement of comprehensive income and notes, and read the strategic report.")
    pages, notes = narrative_pages([STRATEGIC, DIRECTORS, opinion, STATEMENT])
    assert numbers(pages) == [1, 2]
    assert notes == []


def test_governance_subheading_inside_a_long_strategic_report_does_not_end_it():
    climate = "Example Widgets\nStrategic report (continued)\nGovernance\nThe board reviews climate risk."
    lower = "\n".join(["We plan ahead."] * 8) + "\nGovernance\nA committee meets."
    texts = [COVER, STRATEGIC, climate, lower, FILLER, DIRECTORS, *[FILLER] * 40, AUDIT]
    pages, _ = narrative_pages(texts)
    assert numbers(pages) == [2, 3, 4, 5]


def test_turnover_note_without_a_table_counts_but_the_statement_line_does_not():
    statement = STATEMENT.replace("Line 0", "Turnover\nLine 0")
    one_market = "4. Analysis of turnover\nAll turnover arose within the United Kingdom."
    pages, _ = narrative_pages([STRATEGIC, AUDIT, statement, one_market])
    assert numbers(pages, "turnover_note") == [4]


def test_other_wordings_of_the_approval_block_and_directors_report_end_a_long_strategic_report():
    signed = "Outlook is good.\nAPPROVED BY AND SIGNED ON BEHALF OF THE BOARD OF DIRECTORS"
    texts = [COVER, STRATEGIC, FILLER, signed, *[FILLER] * 40, AUDIT]
    assert numbers(narrative_pages(texts)[0]) == [2, 3, 4]
    report = "Report of the directors\nThe directors present their report."
    texts = [COVER, STRATEGIC, FILLER, report, *[FILLER] * 40, AUDIT]
    assert numbers(narrative_pages(texts)[0]) == [2, 3]


def test_a_note_number_misread_with_a_comma_is_still_found():
    note = "4, Revenue\nThe company operates within one business segment, in the United Kingdom."
    pages, _ = narrative_pages([STRATEGIC, AUDIT, STATEMENT, note])
    assert numbers(pages, "turnover_note") == [4]


def test_a_charitys_auditors_report_is_addressed_to_its_trustees():
    audit = AUDIT.replace("to the members of", "to the Trustees of")
    pages, notes = narrative_pages([COVER, STRATEGIC, audit, STATEMENT])
    assert numbers(pages) == [1, 2] and notes == []


def test_a_heading_lost_from_the_auditors_first_page_is_found_on_the_next():
    opinion = "Opinion\nWe have audited the financial statements."
    later = "Independent auditor's report to the members of Example Widgets Limited\nResponsibilities of directors"
    pages, notes = narrative_pages([COVER, STRATEGIC, opinion, later, STATEMENT])
    assert numbers(pages) == [1, 2] and notes == []


def test_auditors_report_after_the_notes():
    note = "2.1 Segmental reporting\nUnited Kingdom 12,345 11,002\nEurope 2,000 1,900"
    pages, _ = narrative_pages([STRATEGIC, DIRECTORS, STATEMENT, note, AUDIT])
    assert numbers(pages, "turnover_note") == [4]


def test_an_untitled_list_of_sections_is_not_the_start_of_a_long_strategic_report():
    listing = "About us\n53 Strategic report\n60 Independent auditor's report\n75 Accounts"
    texts = [COVER, listing, *[FILLER] * 45, STRATEGIC, FILLER, AUDIT]
    assert numbers(narrative_pages(texts)[0]) == [48, 49]


def test_section_numbers_under_a_policy_heading_are_not_amounts():
    policy = "2.5 Revenue\nRevenue is recognised on delivery.\n2.6 Cost of sales\nCosts follow.\n2.7 Taxation"
    pages, _ = narrative_pages([STRATEGIC, AUDIT, STATEMENT, policy])
    assert numbers(pages, "turnover_note") == []


def test_specks_after_a_note_heading_are_ignored():
    pages, _ = narrative_pages([STRATEGIC, AUDIT, STATEMENT, NOTE.replace("3 Turnover", "1, Revenue _ .")])
    assert numbers(pages, "turnover_note") == [4]


def test_a_table_under_a_second_heading_on_the_page_counts():
    page = "\n".join(["2.2 Revenue", *["The policy is described here."] * 30,
                      "2.2.1 Disaggregation of revenue from contracts with customers",
                      "Grocery 7,967 7,443", "Home 1,977 1,978"])
    pages, _ = narrative_pages([STRATEGIC, AUDIT, STATEMENT, page, FILLER])
    assert 4 in numbers(pages, "turnover_note")


def long_report(at: dict[int, str], pages: int = 60) -> list[str]:
    """A long front part, then the auditor's report: `at` maps page numbers to their text."""
    return [at.get(n, FILLER) for n in range(1, pages + 1)] + [AUDIT, STATEMENT]


def test_long_report_also_keeps_the_statements_and_financial_review_outside_the_strategic_report():
    texts = long_report({
        3: "CHAIRMAN'S STATEMENT\nSales rose.",
        4: "CHAIRMAN'S STATEMENT continued\nCosts rose too.",
        8: "Our year\nCHIEF EXECUTIVE\nOFFICER'S REVIEW\nWe opened depots.",
        20: "STRATEGIC REPORT", 22: "Directors' report",
        30: "20 / Example Widgets\nFinancial Review\nMargins fell.",
    })
    pages, notes = narrative_pages(texts)
    # each statement, and the page it may run on to
    assert numbers(pages) == [3, 4, 5, 8, 9, 20, 21, 30, 31]
    assert notes == []


def test_untitled_pages_between_titled_pages_of_one_section_are_kept():
    texts = long_report({3: "Chair's statement", 6: "Chair's statement (continued)", 20: "Strategic report",
                         21: "Directors' report"})
    assert numbers(narrative_pages(texts)[0]) == [3, 4, 5, 6, 7, 20]


def test_lists_of_sections_and_committee_letters_are_not_the_statements():
    texts = long_report({
        2: "Inside this report\n8 Chair's statement\n10 Chief Executive's review",
        15: "Strategic report", 16: "Directors' report",
        30: "Remuneration Committee report\nChair's letter",
        35: "The work is described in the\nfinancial review on page 30.",
    })
    assert numbers(narrative_pages(texts)[0]) == [15]


def test_no_heading_stops_where_the_strategic_report_was_approved():
    approved = "Viability\nThe Strategic Report was approved by the Board on 3 March\nand signed."
    pages, notes = narrative_pages(long_report({30: approved}))
    assert numbers(pages) == list(range(1, 31))
    assert notes == []


def test_approval_sentence_ends_a_report_past_the_next_section_rule():
    texts = long_report({
        2: "Strategic report", 12: "Governance\nHow the board manages climate risk.",
        30: "This Strategic Report, which was approved by the Board, is on pages 1 to 30.",
    })
    assert numbers(narrative_pages(texts)[0]) == list(range(2, 31))


def test_a_wrapped_mention_low_on_a_page_is_not_the_strategic_report_heading():
    mention = "\n".join(["Directors' report", *["Other matters are set out in the"] * 10,
                         "Strategic report", "which begins this document."])
    pages, notes = narrative_pages(long_report({50: mention}))
    assert numbers(pages) == list(range(1, 61))
    assert "kept it all" in notes[0]


def test_a_governance_navigation_tab_does_not_end_the_strategic_report():
    tabbed = "STRATEGIC REPORT\nGOVERNANCE\nFINANCIAL STATEMENTS\nOur markets"
    overview = "STRATEGIC REPORT GOVERNANCE\nFINANCIAL STATEMENTS\nGOVERNANCE OVERVIEW"
    texts = long_report({2: "Strategic report", 3: tabbed, 4: tabbed.replace("STRATEGIC REPORT", "H STRATEGIC REPORT"),
                         20: overview})
    assert numbers(narrative_pages(texts)[0]) == list(range(2, 20))


def test_auditors_report_headed_with_the_firms_name_is_found():
    audit = "KPMG LLP\u2019s Independent auditor's report\nOur opinion\nIn our opinion the accounts are true."
    pages, notes = narrative_pages([STRATEGIC, DIRECTORS, audit, STATEMENT])
    assert numbers(pages) == [1, 2]
    assert notes == []


def test_a_strategic_report_tab_late_in_the_document_does_not_drop_the_report_before_it():
    texts = long_report({50: "Strategic report\nOther information\nCulture"})
    assert numbers(narrative_pages(texts)[0]) == list(range(1, 61))


def test_reviewed_and_approved_ends_the_strategic_report():
    approved = "Our strategic report on pages 2 to 30has been reviewed and approved by the Board."
    texts = long_report({2: "Strategic report", 30: approved})
    assert numbers(narrative_pages(texts)[0]) == list(range(2, 31))


def note_numbers(*after_audit: str) -> list[int]:
    """Turnover note pages; the first page given here is page 4."""
    return numbers(narrative_pages([STRATEGIC, AUDIT, STATEMENT, *after_audit])[0], "turnover_note")


TABLE = "Depots abroad\nUnited Kingdom 12,345 11,002\nEurope 2,000 1,900"


def test_a_table_pushed_to_the_next_page_by_its_introduction_is_found():
    intro = "\n".join(["Earlier policies."] * 8 + ["3 Segmental reporting", "How we split the business."])
    assert note_numbers(intro, TABLE, FILLER) == [4, 5]


def test_a_table_far_below_its_heading_counts():
    page = "\n".join(["2 Segmental information", *["How we split the business."] * 40, TABLE])
    assert note_numbers(page) == [4]


def test_an_unnumbered_policy_does_not_borrow_the_next_pages_table():
    assert note_numbers("Revenue\nRevenue is recognised on delivery.", TABLE) == []


def test_one_reportable_segment_answers_without_a_table_even_with_the_number_misread():
    note = "L.Revenue\nThe Group has one reportable segment, which sells widgets."
    assert note_numbers(note) == [4]
    assert note_numbers(note.replace("reportable", "operating").replace("L.", "1.")) == [4]


def test_glossary_and_five_year_record_are_not_the_note():
    glossary = "SHAREHOLDER INFORMATION\nGLOSSARY OF ALTERNATIVE\nSegmental information\n" + TABLE
    record = "GROUP FINANCIAL RECORD\n2025 2024\nRevenue\n" + TABLE
    five = "Five-year summary\nSegmental analysis\n" + TABLE
    assert note_numbers(glossary, record, five) == []
    assert note_numbers("1. Operating segments\n" + TABLE, FILLER, glossary) == [4]


def test_a_numbered_note_is_preferred_to_a_bare_revenue_line():
    row = "Revenue\nWidgets 12,345 11,002\nSprockets 2,000 1,900"
    assert note_numbers(row, FILLER, "2 Segmental information\n" + TABLE) == [6]


def test_a_continuation_headed_only_by_its_revenue_row_is_kept():
    row = "Revenue\nWidgets 12,345 11,002\nSprockets 2,000 1,900"
    assert note_numbers("2 Segmental analysis\n" + TABLE, row) == [4, 5]
    cont = "2 Segmental information continued\n" + TABLE
    assert note_numbers("2 Segmental information\n" + TABLE, cont) == [4, 5]


def test_a_sentence_starting_with_revenue_and_profit_is_not_a_heading():
    prose = "revenue and profit from these depots are included within results\n" + TABLE
    assert note_numbers(prose) == []


def test_revenue_and_operating_costs_is_a_note_heading():
    assert note_numbers("2.3 Revenue and operating costs\n" + TABLE) == [4]


def test_the_note_is_found_when_the_first_readable_statement_comes_after_it():
    note = "1. Operating segments\n" + TABLE
    pages, _ = narrative_pages([STRATEGIC, AUDIT, FILLER, note, STATEMENT])
    assert numbers(pages, "turnover_note") == [4]
