"""Findings, measures and unclear points: the open-ended part of the extraction, and its checks."""

from __future__ import annotations

import json
from datetime import date

from informant.llm.accounts import FactsExtraction, FiguresExtraction, extract_accounts
from informant.llm.backends.base import Completion
from informant.llm.evidence import (
    ExtractedFinding,
    ExtractedMeasure,
    ExtractedUnclear,
    check_evidence,
    quoted,
    words_of,
)
from informant.llm.insights import DraftInsight, InsightsDraft, build_brief
from informant.llm.prompts import SYSTEM_PROMPT, WebsiteExtraction
from informant.llm.result import ExtractionResult
from informant.schema import CompanyProfile, Identity, Officer, People
from informant.sources.accounts_pdf import PdfPage
from informant.sources.website.research import _merge_llm

TEXT = """We don’t charge by the hour. Clients pay a “slice” of what we save them.
In 2025 we served 1.2m covers across 41 kitchens, and every kitchen will be
gas-free by 2028. Head chef Jane Smith leads the team."""


def finding(**kw):
    return ExtractedFinding(**{"topic": "pricing", "finding": "It charges a share of the savings.",
                               "quote": "Clients pay a \"slice\" of what we save them", **kw})


def measure(**kw):
    return ExtractedMeasure(**{"name": "covers served", "value": "1.2m", "period": "2025",
                               "quote": "In 2025 we served 1.2m covers", **kw})


def test_quotes_match_whatever_the_punctuation_and_line_breaks():
    source = words_of(TEXT)
    assert quoted("every kitchen will be gas-free by 2028", source)
    assert quoted("We don't charge … a slice of what we save", source)
    assert not quoted("every kitchen is gas-free", source)
    assert not quoted("by 2028", source)  # too short to prove anything


def test_only_what_the_quote_proves_is_kept():
    notes: list[str] = []
    findings, measures = check_evidence(
        [finding(), finding(), finding(finding="Made up.", quote="we are the market leader in Europe"),
         finding(finding="It has 99 kitchens.")],
        [measure(), measure(name="kitchens", value="41", quote="1.2m covers across 41 kitchens"),
         measure(value="3.4m")], TEXT, notes)
    assert [f.finding for f in findings] == ["It charges a share of the savings."]
    assert [(m.name, m.value) for m in measures] == [("covers served", "1.2m"), ("kitchens", "41")]
    assert len(notes) == 1 and "dropped 4" in notes[0]


def profile() -> CompanyProfile:
    return CompanyProfile(query="x", identity=Identity(name="SLICE LIMITED", company_number="00000009"),
                          people=People(officers=[Officer(name="SMITH, Jane", role="director")]))


def extraction(**kw) -> WebsiteExtraction:
    base = dict(summary="Runs kitchens.", business_model="B2B", sectors=["Other"], tags=[], target_markets=[],
                products=[], offices=[], key_facts=[], milestones=[], funding_rounds=[], shareholders=[],
                customers=[])
    return WebsiteExtraction(**{**base, **kw})


def test_findings_reach_the_profile_and_the_insights_brief_without_people():
    p = profile()
    page = "https://slice.example/about"
    _merge_llm(p, ExtractionResult(extraction(
        findings=[finding(source_page=page),
                  finding(finding="Jane Smith leads the kitchens.", quote="Head chef Jane Smith leads the team")],
        measures=[measure(source_page=page)],
        unclear=[ExtractedUnclear(question="Are the 41 kitchens its own?", options=["Own", "Clients'"]),
                 ExtractedUnclear(question="Does Jane Smith own it?")])), [page])
    assert [f.topic for f in p.findings] == ["pricing"] and p.findings[0].sources[0].url == page
    assert [q.question for q in p.open_questions] == ["Are the 41 kitchens its own?"]
    brief = build_brief(p)
    assert "In its own words" in brief and '"covers served": 1.2m (2025)' in brief
    assert "Are the 41 kitchens its own?" in brief and "Jane" not in brief


def test_an_insight_topic_the_model_invents_is_kept():
    draft = InsightsDraft(summary="", insights=[
        DraftInsight(topic="Pricing model", title="t", detail="d"),
        DraftInsight(topic="Public records", title="t", detail="d")])
    assert [d.topic for d in draft.insights] == ["distinctive", "public_records"]


def test_accounts_give_findings_too():
    page = PdfPage(1, "Our strategy\nWe lease 14 aircraft to regional airlines and will exit cargo by 2027.",
                   ["strategy"])

    def complete(system, user, schema):
        if schema is FiguresExtraction:
            return Completion(FiguresExtraction(years=[]), "test")
        return Completion(FactsExtraction(
            principal_activities="", auditor="", ultimate_controlling_party="", employees="",
            smallest_group_parent=dict(name="", registered_office="", copies_from=""),
            largest_group_parent=dict(name="", registered_office="", copies_from=""),
            substantial_shareholders=[],
            findings=[finding(finding="It will stop cargo by 2027.", quote="will exit cargo by 2027")],
            measures=[measure(name="aircraft on lease", value="14 aircraft", quote="We lease 14 aircraft")]), "test")

    r = extract_accounts("X", [page], date(2025, 12, 31), complete)
    assert r.findings[0].finding.startswith("It will stop") and r.measures[0].name == "aircraft on lease"


def test_the_request_fits_on_a_windows_command_line():
    """Claude Code gets the prompt and schema as arguments; Windows allows 32,767 characters."""
    schema = json.dumps(WebsiteExtraction.model_json_schema(), separators=(",", ":"))
    assert len(SYSTEM_PROMPT) + 2 * len(schema) < 30_000  # each quote mark may be escaped
