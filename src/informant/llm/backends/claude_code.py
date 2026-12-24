"""Claude through your own Claude Code (your Claude plan, no API key).

Runs `claude -p` with every tool and MCP server switched off, so it can only read the prompt and
reply, and asks for the answer in the schema with --json-schema. ANTHROPIC_API_KEY is removed from
its environment, so it always uses your Claude login rather than the API.

CLAUDE_CLI points at claude / claude.exe if it isn't found; INFORMANT_CLAUDE_TIMEOUT (seconds, default
600) bounds one call. The model is claude_model() (HUB_CLAUDE_MODEL from MyHub, else INFORMANT_MODEL).
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ..models import claude_model
from .base import Completion

DEFAULT_TIMEOUT = 600.0


def find_cli() -> str | None:
    """CLAUDE_CLI, then `claude` on PATH, the native installer, then the newest VS Code extension's binary."""
    env = os.environ.get("CLAUDE_CLI")
    if env and Path(env).is_file():
        return env
    on_path = shutil.which("claude")
    if on_path:
        return on_path
    home = Path.home()
    exe = "claude.exe" if sys.platform == "win32" else "claude"
    native = home / ".local" / "bin" / exe
    if native.is_file():
        return str(native)
    found: list[str] = []
    for ext_dir in (".vscode", ".vscode-insiders", ".cursor"):
        found += glob.glob(str(home / ext_dir / "extensions" / "anthropic.claude-code-*" / "resources" / "native-binary" / exe))

    def version(p: str) -> tuple[int, ...]:
        m = re.search(r"claude-code-(\d+)\.(\d+)\.(\d+)", p)
        return tuple(int(x) for x in m.groups()) if m else (0,)

    return max(found, key=version) if found else None


def _sandbox() -> Path:
    """An empty working folder, so Claude Code picks up no project files or CLAUDE.md."""
    d = Path(tempfile.gettempdir()) / "informant-claude-code"
    d.mkdir(exist_ok=True)
    return d


def _timeout() -> float:
    try:
        return max(30.0, float(os.environ.get("INFORMANT_CLAUDE_TIMEOUT") or DEFAULT_TIMEOUT))
    except ValueError:
        return DEFAULT_TIMEOUT


def report_hub_usage(data: dict, model: str) -> None:
    """Note one call in the file MyHub names in HUB_USAGE_FILE, for its usage meter.
    Token counts and cost only: never the prompt or the answer."""
    path = os.environ.get("HUB_USAGE_FILE")
    usage = data.get("usage")
    if not path or not isinstance(usage, dict):
        return

    def n(key: str) -> int:
        try:
            return max(0, int(usage.get(key) or 0))
        except (TypeError, ValueError):
            return 0

    cost = data.get("total_cost_usd")
    line = {"at": datetime.now(UTC).isoformat(), "model": model, "feature": "research",
            "input_tokens": n("input_tokens"), "output_tokens": n("output_tokens"),
            "cache_read_tokens": n("cache_read_input_tokens"), "cache_write_tokens": n("cache_creation_input_tokens"),
            "cost_usd": cost if isinstance(cost, (int, float)) else None}
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError:
        pass


def cli_version(cli: str, run=subprocess.run) -> str | None:
    """'2.1.356', or None if it can't be asked."""
    try:
        proc = run([cli, "--version"], capture_output=True, text=True, encoding="utf-8", timeout=20,
                   creationflags=_flags())
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"\d+(?:\.\d+)+", proc.stdout or "")
    return m.group(0) if m else None


def _flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]


def call_cli(cli: str, model: str, system: str, user: str, *, extra: tuple[str, ...] = (),
             timeout: float, run=subprocess.run) -> tuple[dict, str | None]:
    """One `claude -p` call with no tools, no MCP servers and no API key in its environment.
    Returns (its JSON answer, None) or ({}, what went wrong)."""
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    args = [cli, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
            "--no-session-persistence", "--model", model, "--system-prompt", system, *extra]
    try:
        proc = run(args, input=user, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
                   cwd=str(_sandbox()), env=env, creationflags=_flags())
    except subprocess.TimeoutExpired:
        return {}, f"Claude Code didn't answer within {timeout / 60:.0f} minutes"
    except OSError as e:
        return {}, f"couldn't start Claude Code ({e.__class__.__name__})"
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    report_hub_usage(data, model)
    if proc.returncode != 0 or data.get("is_error"):
        detail = str(data.get("result") or (proc.stderr or "").strip()[:300] or f"exit code {proc.returncode}")
        if re.search(r"log(?:ged)? ?in|auth|sign(?:ed)? ?in", detail, re.I):
            detail += " (open Claude Code once and sign in with your Claude account)"
        return {}, f"Claude Code failed: {detail}"
    return data, None


def complete(system: str, user: str, schema: type[BaseModel], *,
             cli: str | None = None, run=subprocess.run) -> Completion:
    """One structured call: returns an instance of `schema`, or None with a reason."""
    model = claude_model()
    label = f"claude-code/{model}"
    cli = cli or find_cli()
    if not cli:
        return Completion(None, label, ["Claude Code isn't installed (or set CLAUDE_CLI to claude.exe); "
                                        "LLM extraction skipped"])
    started = time.monotonic()
    data, error = call_cli(
        cli, model, system, user, timeout=_timeout(), run=run,
        extra=("--json-schema", json.dumps(schema.model_json_schema(), separators=(",", ":"))))
    elapsed = time.monotonic() - started
    if error:
        return Completion(None, label, [error], elapsed)

    answer = data.get("structured_output")
    if answer is None:  # older Claude Code: the JSON comes back as the reply text
        text = str(data.get("result") or "")
        m = re.search(r"\{.*\}", text, re.S)
        try:
            answer = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            answer = None
    if answer is None:
        return Completion(None, label, ["Claude Code didn't return the expected JSON; skipped"], elapsed)
    try:
        return Completion(schema.model_validate(answer), label, [], elapsed)
    except ValidationError:
        return Completion(None, label, ["Claude Code's answer didn't match the expected shape; skipped"], elapsed)
