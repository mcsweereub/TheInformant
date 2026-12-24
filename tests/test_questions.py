"""Asking the user during a lookup: when it asks, what it does with the answer, and that it
always carries on without one."""

from __future__ import annotations

import json

import pytest

from informant import pipeline
from informant.pipeline import NO_WEBSITE, ask_open_questions, resolve_company
from informant.questions import Option, Question, put
from informant.schema import CompanyProfile, Identity, OpenQuestion, UserAnswer
from informant.sources.companies_house import SearchHit
from informant.sources.website.discovery import Discovery
from informant.storage import load_saved_profile, save_answer, save_profile


class Register:
    def __init__(self, *hits):
        self.hits = [SearchHit(n, t, s, "Leeds", "2010-01-01") for n, t, s in hits]

    def search(self, query, limit=5):
        return self.hits


TWO = Register(("00000001", "ACME LTD", "dissolved"), ("00000002", "ACME LIMITED", "active"))


def never(question):
    raise AssertionError(f"asked: {question.text}")


def answering(*answers):
    asked: list[Question] = []

    def ask(question):
        asked.append(question)
        return answers[len(asked) - 1]

    ask.asked = asked
    return ask


def test_a_name_that_fits_several_companies_is_asked_about():
    ask = answering("00000002")
    number, how, others = resolve_company(TWO, "Acme", ask=ask)
    assert number == "00000002" and how == "search" and [h.company_number for h in others] == ["00000001"]
    assert [o.value for o in ask.asked[0].options] == ["00000001", "00000002"]
    assert "dissolved" in ask.asked[0].options[0].detail


def test_skipping_or_nobody_there_uses_the_top_match():
    assert resolve_company(TWO, "Acme", ask=answering(None))[0] == "00000001"
    assert resolve_company(TWO, "Acme")[0] == "00000001"


def test_a_typed_number_wins_and_a_clear_match_isnt_asked_about():
    assert resolve_company(TWO, "Acme", ask=answering("09461711"))[:2] == ("09461711", "number")
    clear = Register(("00000002", "ACME LIMITED", "active"), ("00000003", "ACME TOOLS LTD", "active"))
    assert resolve_company(clear, "acme ltd", ask=never)[0] == "00000002"


def profile(**kw) -> CompanyProfile:
    return CompanyProfile(query="x", identity=Identity(name="ACME LIMITED", company_number="00000002"), **kw)


NOT_FOUND = dict(url=None, via=None, confidence=None)


@pytest.mark.parametrize(("typed", "url"), [
    ("acme.co.uk", "https://acme.co.uk"), ("http://www.acme.com/uk", "http://www.acme.com/uk"),
    (NO_WEBSITE, None), ("no idea", None), (None, None)])
def test_a_missing_website_is_asked_for(typed, url):
    p = profile()
    found = pipeline._confirm_site(p, answering(typed))(Discovery(**NOT_FOUND))
    assert found.url == url and (found.via == "user") == bool(url)
    kept = [a.answer for a in p.answers]
    assert kept == ([url] if url else [NO_WEBSITE] if typed == NO_WEBSITE else [])


def test_a_doubtful_website_is_confirmed_once():
    doubtful = Discovery(url="https://acme.com", via="domain_guess", confidence="medium")
    p = profile()
    found = pipeline._confirm_site(p, answering("Yes, that's it"))(doubtful)
    assert (found.url, found.via, found.confidence) == ("https://acme.com", "user", "high")
    # next time the earlier answer is used, and a site proved by its content is never asked about
    assert pipeline._confirm_site(p, never)(Discovery(**NOT_FOUND)).url == "https://acme.com"
    sure = Discovery(url="https://other.com", via="wikidata", confidence="high")
    assert pipeline._confirm_site(profile(), never)(sure) is sure


def test_open_questions_become_answers_and_the_rest_wait():
    p = profile(open_questions=[OpenQuestion(id="detail-a", question="A?", options=["Own", "Lease"]),
                                OpenQuestion(id="detail-b", question="B?")])
    ask_open_questions(p, answering("own", None))
    assert [(a.id, a.answer) for a in p.answers] == [("detail-a", "Own")]
    assert [q.id for q in p.open_questions] == ["detail-b"]
    assert "A?\nOwn" in pipeline._answers_material(p)[0].text


def test_put_refuses_an_answer_that_isnt_an_option():
    q = Question("q", "?", options=[Option("1", "One")], free_text=False)
    assert put(answering("two"), q) is None and put(answering("one"), q) == "1" and put(None, q) is None


def test_a_saved_question_can_be_answered_later(tmp_path):
    path, _ = save_profile(profile(open_questions=[OpenQuestion(id="detail-b", question="B?")]), out_dir=tmp_path)
    raw = json.loads(path.read_text(encoding="utf-8")) | {"from_the_future": 1}
    path.write_text(json.dumps(raw), encoding="utf-8")
    save_answer(tmp_path, "00000002", "detail-b", "Yes")
    saved = load_saved_profile(tmp_path, "00000002")[0]
    assert saved.open_questions == [] and saved.answers[0].answer == "Yes"
    assert json.loads(path.read_text(encoding="utf-8"))["from_the_future"] == 1  # nothing else touched
    with pytest.raises(KeyError):
        save_answer(tmp_path, "00000002", "detail-b", "Again")


def test_answers_and_insights_carry_over_to_the_next_lookup(monkeypatch):
    from types import SimpleNamespace

    old = profile(answers=[UserAnswer(id="detail-a", question="A?", answer="Own")])
    old.insights.summary = "Earlier."
    fresh = profile()
    monkeypatch.setattr(pipeline, "fetch_company", lambda *a, **k: SimpleNamespace(
        identity=fresh.identity, classification=fresh.classification, locations=[], people=fresh.people,
        filings=fresh.filings, raw=None))
    monkeypatch.setattr(pipeline, "add_risk_flags", lambda *a: None)
    seen = []
    monkeypatch.setattr(pipeline, "extract_from_material", lambda p, material, **k: seen.extend(material))
    result = pipeline.research_company("00000002", web=False, ch_client=object(),
                                       load_previous=lambda n: old if n == "00000002" else None)
    assert result.profile.answers == old.answers and result.profile.insights.summary == "Earlier."
    assert [m.kind for m in seen] == ["user"] and "Own" in seen[0].text


def test_asking_in_the_terminal(monkeypatch):
    from informant.cli import common

    q = Question("company", "Which [one]?", why="Two fit.", options=[Option("00000001", "One", "Leeds"), Option("00000002", "Two")])
    for typed, value in (("2", "00000002"), ("", None), ("Something else", "Something else"), ("7", "7")):
        monkeypatch.setattr(common.typer, "prompt", lambda *a, _t=typed, **k: _t)
        assert common.ask_in_terminal(q) == value
