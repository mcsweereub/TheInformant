"""Insights written on request: the brief, the checks on the answer, and saving them into the
profile file without disturbing anything else. A fake `complete`; no real LLM calls."""

import json

from informant.llm.backends.base import Completion
from informant.llm.insights import (
    DraftInsight,
    InsightsDraft,
    _worked_out,
    build_brief,
    write_insights,
)
from informant.pipeline import generate_insights
from informant.schema import (
    CompanyProfile,
    FinancialPeriod,
    Financials,
    Identity,
    Insights,
    Officer,
    People,
    SignificantControl,
)
from informant.storage import save_insights, save_profile


def profile() -> CompanyProfile:
    return CompanyProfile(
        query="x",
        identity=Identity(name="STADIUM SUPPORT SERVICES LIMITED", company_number="05272405", status="active"),
        financials=Financials(periods=[FinancialPeriod(period_end="2025-10-31", net_assets=2184000, employees=24)]),
        people=People(
            officers=[Officer(name="HUDSON, Laura Louise", role="director")],
            significant_control=[SignificantControl(name="Sss Capital Holdings Limited", kind="corporate-entity-person-with-significant-control"),
                                 SignificantControl(name="Mr Kevin John Hudson", kind="individual-person-with-significant-control")],
        ),
    )


def fake(draft, model="ollama/test"):
    calls = []

    def complete(system, user, schema):
        calls.append((system, user, schema))
        return Completion(data=draft, model=model)

    complete.calls = calls
    return complete


def test_brief_has_facts_but_no_individual_names():
    brief = build_brief(profile())
    assert "STADIUM SUPPORT SERVICES LIMITED" in brief and "GBP 2,184,000" in brief and "employees 24" in brief
    assert "Sss Capital Holdings Limited" in brief  # corporate owner
    assert "Hudson" not in brief and "HUDSON" not in brief  # individuals only as counts
    assert "Individuals with significant control (current): 1" in brief


def test_figures_worked_out_from_the_brief_are_checked_not_dropped():
    f = {28026.0, 3889.0, 853.0, 2148700000.0, 2014400000.0}
    assert _worked_out("28,026 + 3,889 + 853 = 32,768", f) == "32768"
    assert _worked_out("(£2,148,700,000 - £2,014,400,000) / 2,014,400,000 * 100 = 6.7%", f) == "6"
    assert _worked_out("28,026 + 3,889 = 32,768", f) is None  # wrong
    assert _worked_out("28,026 + 4,742 = 32,768", f) is None  # 4,742 isn't in the brief
    for bad in ("__import__('os') = 1", "853 ** 853 = 1", "853 / 0 = 1", "= 5", "853", "9" * 300 + " = 9"):
        assert _worked_out(bad, f) is None

    draft = InsightsDraft(summary="Fine.", calculations=["2,184,000 / 24 = 91,000", "2,184,000 * 24 = 777,777"], insights=[
        DraftInsight(topic="financials", title="Assets per head", detail="About 91,000 for each employee."),
        DraftInsight(topic="financials", title="Nonsense", detail="It comes to 777,777.")])
    assert [i.title for i in write_insights(profile(), fake(draft)).items] == ["Assets per head"]


def test_answers_naming_people_or_inventing_figures_are_dropped():
    draft = InsightsDraft(summary="A facilities firm with growing net assets of GBP 2,184,000.", insights=[
        DraftInsight(topic="financials", title="Assets growing", detail="Net assets reached 2,184,000.", tone="positive"),
        DraftInsight(topic="ownership", title="Family run", detail="Laura Hudson runs it.", tone="neutral"),
        DraftInsight(topic="financials", title="Big turnover", detail="Turnover was 9,999,999.", tone="weird"),
    ], questions=["Who is Kevin Hudson?", "Why is turnover not reported?"])
    out = write_insights(profile(), fake(draft))

    assert out.summary.startswith("A facilities firm") and out.model == "ollama/test"
    assert [i.title for i in out.items] == ["Assets growing"]
    assert out.questions == ["Why is turnover not reported?"]
    assert any("naming an individual" in n for n in out.notes)
    assert any("9,999,999" in n for n in out.notes)


def test_failed_call_is_a_note_and_a_failed_progress_event():
    events = []

    def complete(system, user, schema):
        return Completion(data=None, model="claude-x", notes=["credit balance is too low"])

    import informant.pipeline as pipeline

    original = pipeline.make_complete
    pipeline.make_complete = lambda cache=None: (complete, "claude")
    try:
        out = generate_insights(profile(), progress=events.append)
    finally:
        pipeline.make_complete = original
    assert out.items == [] and "credit balance is too low" in out.notes[0]
    assert [(e.stage, e.status) for e in events] == [("insights", "started"), ("insights", "failed")]


def test_save_insights_edits_only_that_key(tmp_path, monkeypatch):
    monkeypatch.setenv("INFORMANT_HISTORY", "off")
    path, _ = save_profile(profile(), out_dir=tmp_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["legacy_section"] = {"kept": True}  # something the current model doesn't know
    path.write_text(json.dumps(raw), encoding="utf-8")

    save_insights(tmp_path, "05272405", Insights(summary="Short summary."))
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["insights"]["summary"] == "Short summary."
    assert saved["legacy_section"] == {"kept": True}
    assert saved["identity"]["name"] == "STADIUM SUPPORT SERVICES LIMITED"
