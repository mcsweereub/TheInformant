"""Which route and model is used: the check for new models, and what happens when the API key
doesn't work. No real calls."""

from __future__ import annotations

import json
import subprocess
import sys
from types import SimpleNamespace

import anthropic
import pytest
from pydantic import BaseModel

from informant.llm import make_complete
from informant.llm.backends import claude, claude_code
from informant.llm.backends.base import Completion
from informant.llm.catalogue import catalogue_path, check_models, load_check
from informant.llm.models import DEFAULT_MODEL, claude_options, current_model


class Answer(BaseModel):
    summary: str


@pytest.fixture(autouse=True)
def fresh_key_memory(monkeypatch):
    monkeypatch.setattr(claude, "_key_works", {})
    for k in ("INFORMANT_LLM", "INFORMANT_MODEL", "HUB_CLAUDE_MODEL"):
        monkeypatch.delenv(k, raising=False)


REPLIES = {"opus": "claude-opus-5-6[1m]", "sonnet": "claude-sonnet-6", "haiku": "claude-haiku-5-5-20260915"}


def fake_cli(args, **kw):
    assert "ANTHROPIC_API_KEY" not in (kw.get("env") or {})
    if "--version" in args:
        return subprocess.CompletedProcess(args, 0, stdout="2.1.356 (Claude Code)", stderr="")
    family = args[args.index("--model") + 1]
    if family not in REPLIES:
        out = {"is_error": True, "result": "Fable needs usage credits"}
        return subprocess.CompletedProcess(args, 1, stdout=json.dumps(out), stderr="")
    used = {"claude-haiku-5-5": {}, REPLIES[family]: {}}  # a helper model may be listed too
    return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"result": "OK", "modelUsage": used}), stderr="")


def test_new_models_are_found_without_a_key_and_offered(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    known = [o.model for o in claude_options()]
    check = check_models(known, run=fake_cli, cli="claude")
    assert check.claude_code == ["claude-opus-5-6", "claude-sonnet-6", "claude-haiku-5-5"]
    assert check.new == ["claude-sonnet-6"] and check.api_key == "missing"
    assert check.unavailable == {"fable": "Claude Code failed: Fable needs usage credits"}
    assert check.cli_version == "2.1.356"
    assert load_check().claude_code == check.claude_code
    offered = [o.model for o in claude_options() if o.backend == "claude_code"]
    assert offered.index("claude-sonnet-6") < offered.index("claude-sonnet-5-6") < offered.index("claude-haiku-5-5")
    assert "claude-sonnet-6" not in [o.model for o in claude_options() if o.backend == "claude"]


def test_a_check_that_learns_nothing_keeps_the_last_list():
    check_models([], run=fake_cli, cli="claude")
    before = catalogue_path().read_text(encoding="utf-8")

    def offline(args, **kw):
        raise OSError
    check = check_models([], run=offline, cli="claude")
    assert "claude-sonnet-6" in check.claude_code and check.new == []
    assert catalogue_path().read_text(encoding="utf-8") == before


def test_a_damaged_list_is_ignored():
    catalogue_path().parent.mkdir(parents=True, exist_ok=True)
    catalogue_path().write_text('{"claude_code": ["--dangerous", "claude-x-1"]}', encoding="utf-8")
    assert load_check().claude_code == ["claude-x-1"]
    catalogue_path().write_text("[]", encoding="utf-8")
    assert load_check() is None and claude_options()


def test_the_default_is_opus_5_6_through_claude_code(monkeypatch):
    monkeypatch.setattr(claude_code, "find_cli", lambda: "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-set-but-not-used")
    assert current_model() == ("claude_code", "claude-opus-5-6") and DEFAULT_MODEL == "claude-opus-5-6"


@pytest.mark.parametrize("key", ["", "sk-rejected"])
def test_a_missing_or_rejected_key_falls_back_to_claude_code(monkeypatch, key):
    import httpx

    monkeypatch.setenv("INFORMANT_LLM", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    calls = []

    def refuse(**kw):
        calls.append(1)
        request = httpx.Request("POST", "https://api.anthropic.com")
        raise anthropic.AuthenticationError("no", response=httpx.Response(401, request=request), body=None)

    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(parse=refuse))))
    monkeypatch.setattr(claude_code, "find_cli", lambda: "claude")
    monkeypatch.setattr(claude_code, "complete", lambda s, u, schema: Completion(Answer(summary="ok"), "claude-code/x"))
    complete, _ = make_complete()
    for _ in range(2):
        c = complete("s", "u", Answer)
        assert c.data.summary == "ok" and c.model == "claude-code/x" and "Claude plan" in c.notes[-1]
    assert len(calls) == (1 if key else 0)  # a rejected key isn't tried again and again
    assert claude.key_state() == ("rejected" if key else "missing")

    monkeypatch.setattr(claude_code, "find_cli", lambda: None)
    assert complete("s", "u", Answer).data is None  # nothing to fall back to


def test_claude_code_never_falls_back_to_the_paid_api(monkeypatch):
    monkeypatch.setenv("INFORMANT_LLM", "claude_code")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-set")
    monkeypatch.setattr(claude_code, "find_cli", lambda: None)
    monkeypatch.setattr(claude, "complete", lambda *a, **k: pytest.fail("used the paid API"))
    assert make_complete()[0]("s", "u", Answer).data is None


def test_claude_library_loads_only_when_used():
    """It takes about 60 MB, and the module's server imports informant.llm every time it starts."""
    code = "import sys, informant.llm, informant.pipeline; sys.exit('anthropic' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
