"""The Claude Code backend: runs `claude -p` with no tools, no API key, and the schema as --json-schema."""

from __future__ import annotations

import json
import subprocess

from pydantic import BaseModel

from informant.llm import make_complete
from informant.llm.backends import claude_code


class Answer(BaseModel):
    summary: str
    staff: int | None = None


def fake(stdout: dict | str, code: int = 0, seen: dict | None = None):
    def run(args, **kw):
        if seen is not None:
            seen["args"], seen["kw"] = args, kw
        out = stdout if isinstance(stdout, str) else json.dumps(stdout)
        return subprocess.CompletedProcess(args, code, stdout=out, stderr="")
    return run


def test_structured_answer_and_safe_invocation(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("HUB_CLAUDE_MODEL", "claude-haiku-5-5")
    seen: dict = {}
    run = fake({"is_error": False, "result": "", "structured_output": {"summary": "Makes widgets", "staff": 40}}, seen=seen)
    c = claude_code.complete("sys prompt", "page text", Answer, cli="claude", run=run)
    assert c.data == Answer(summary="Makes widgets", staff=40)
    assert c.model == "claude-code/claude-haiku-5-5" and c.notes == []
    a = seen["args"]
    assert a[a.index("--tools") + 1] == "" and "--strict-mcp-config" in a and "-p" in a
    assert a[a.index("--model") + 1] == "claude-haiku-5-5"
    assert json.loads(a[a.index("--json-schema") + 1])["properties"]["summary"]["type"] == "string"
    assert "ANTHROPIC_API_KEY" not in seen["kw"]["env"]
    assert seen["kw"]["input"] == "page text"


def test_falls_back_to_json_in_reply_text():
    run = fake({"is_error": False, "result": 'Here you go: {"summary": "Bakery"}'})
    assert claude_code.complete("s", "u", Answer, cli="claude", run=run).data == Answer(summary="Bakery")


def test_failures_become_notes():
    not_signed_in = claude_code.complete("s", "u", Answer, cli="claude",
                                         run=fake({"is_error": True, "result": "Not logged in"}, code=1))
    assert not_signed_in.data is None and "sign in" in not_signed_in.notes[0]
    wrong_shape = claude_code.complete("s", "u", Answer, cli="claude",
                                       run=fake({"is_error": False, "structured_output": {"staff": "lots"}}))
    assert wrong_shape.data is None and "shape" in wrong_shape.notes[0]

    def slow(args, **kw):
        raise subprocess.TimeoutExpired(args, 1)
    assert "didn't answer" in claude_code.complete("s", "u", Answer, cli="claude", run=slow).notes[0]


def test_missing_cli_is_a_note(monkeypatch):
    monkeypatch.setattr(claude_code, "find_cli", lambda: None)
    c = claude_code.complete("s", "u", Answer)
    assert c.data is None and "isn't installed" in c.notes[0]


def test_make_complete_routes_to_claude_code(monkeypatch):
    monkeypatch.setenv("INFORMANT_LLM", "claude_code")
    complete, backend = make_complete()
    assert backend == "claude_code" and complete is claude_code.complete
