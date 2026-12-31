"""Reading the ultimate parent from the wording of accounts. Company names are invented
unless the wording is copied from a real filing."""

import pytest

from informant.sources.parent_statement import choose, find_statements

OWN = "EXAMPLE UK LIMITED"


def read(text):
    statement, clash = choose(find_statements(text, OWN))
    return (statement.name, statement.country) if statement else (None, None)


@pytest.mark.parametrize(("text", "name", "country"), [
    ("The ultimate parent company is Nippon Widget Corporation, a company incorporated in Japan.",
     "Nippon Widget Corporation", "JP"),
    ("The ultimate parent undertaking and controlling party is Acme Holdings Inc., which is "
     "incorporated in the United States of America.", "Acme Holdings Inc.", "US"),
    ("The Company's ultimate controlling party is Hanil Electronics Co., Ltd, incorporated in "
     "the Republic of Korea.", "Hanil Electronics Co., Ltd", "KR"),
    ("Widget Motor Corporation, a company incorporated in Japan, is the ultimate parent company.",
     "Widget Motor Corporation", "JP"),
    ("The directors regard Muster AG, a company registered in Germany, as the ultimate parent "
     "company and controlling party.", "Muster AG", "DE"),
    ("The immediate parent is Example Europe Limited. The ultimate parent company is Muster AG, "
     "Germany.", "Muster AG", "DE"),
    ("The ultimate parent company, incorporated in Switzerland, is Alpen Holding.",
     "Alpen Holding", "CH"),
    ("The ultimate parent company is Grande Cuisine S.A. (incorporated in France). Copies of its "
     "accounts are available from Paris.", "Grande Cuisine S.A.", "FR"),
    ("Its ultimate parent undertaking is Bigco, Incorporated, a US corporation.",
     "Bigco, Incorporated", "US"),
    ("The company is a subsidiary of Acme Europe BV. The ultimate holding company is Stichting "
     "Meubel Foundation. It is registered in the Netherlands.", "Stichting Meubel Foundation", "NL"),
    # Wording from a real filing (read by OCR), where no country is given.
    ("ULTIMATE PARENT COMPANY AND ULTIMATE CONTROLLING PARTY\nThe immediate parent and ultimate "
     "parent Company is Warburtons 1876 Limited. Copies of the financial statements may be "
     "obtained. The directors are of the opinion that there is no ultimate controlling party.",
     "Warburtons 1876 Limited", None),
    ("These accounts are included in the financial statements of its ultimate parent, Widget\n"
     "Group plc, which may be obtained from Companies House.", "Widget Group plc", None),
])
def test_stock_wordings(text, name, country):
    assert read(text) == (name, country)


@pytest.mark.parametrize("text", [
    "The company's ultimate parent company maintains long-term debt finance.",
    "The directors are of the opinion that there is no ultimate controlling party.",
    "The ultimate controlling party is Mr J Bloggs.",
    "The ultimate controlling party is Joe Bloggs.",
    "The ultimate controlling party is the Bloggs family.",
    "The ultimate parent company is incorporated in Japan.",
    "Until 3 May 2024 the ultimate parent company was Old Owner Inc.",
    "Fees payable for the audit of the ultimate parent undertakings expensed in these accounts.",
    "The ultimate parent company is Example UK Limited.",
    "We buy parts from a firm whose ultimate parent is Other Supplier Inc.",
    "The ultimate UK parent company is Middle Holdings Limited.",
])
def test_nothing_is_guessed(text):
    assert find_statements(text, OWN) == []


@pytest.mark.parametrize("text", [
    "We are a subsidiary of Middle Ltd, the ultimate parent of which is Top Inc.",
    "We are a subsidiary of Middle Ltd, the ultimate parent being Top Inc.",
    "The immediate parent is Middle Ltd, the ultimate parent is Top Inc.",
    "The directors consider Top Inc to be the ultimate parent company.",
])
def test_an_intermediate_named_beside_the_parent_is_not_taken(text):
    name, country = read(text)
    assert (name.rstrip("."), country) == ("Top Inc", None)


def test_two_different_parents_give_none():
    found = find_statements("The ultimate parent company is Alpha Inc. Note 30: the ultimate "
                            "parent company is Beta Inc.", OWN)
    statement, clash = choose(found)
    assert statement is None and clash == ["Alpha Inc.", "Beta Inc."]


def test_a_parent_sentence_counts_before_a_controlling_party_one():
    assert read("The ultimate parent company is Alpha Inc. The ultimate controlling party is "
                "Beta Foundation.") == ("Alpha Inc.", None)


def test_the_sentence_is_kept_as_evidence():
    [found] = find_statements("Note 25. The ultimate parent company is Alpha Inc, incorporated in "
                              "Canada. Next note.", OWN)
    assert found.sentence == "The ultimate parent company is Alpha Inc, incorporated in Canada."
