import json

from informant.llm.backends import claude_code


def test_report_hub_usage(tmp_path, monkeypatch):
    out = tmp_path / "u.jsonl"
    monkeypatch.setenv("HUB_USAGE_FILE", str(out))
    claude_code.report_hub_usage({"result": "x", "usage": {"input_tokens": 3, "output_tokens": 4}}, "claude-opus-5-6")
    line = json.loads(out.read_text().strip())
    assert line["output_tokens"] == 4 and line["feature"] == "research" and line["cost_usd"] is None
