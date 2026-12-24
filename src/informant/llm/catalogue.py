"""Finding out which Claude models exist right now, so a new one needs no code change.

Claude Code accepts short names ("opus", "sonnet"...) that always mean the newest model of
that family, and its JSON answer says which model replied. One tiny question per family
therefore gives the current model names on your Claude plan, with no API key. If an API key
is set and works, Anthropic's own model list (free to read) is added.

Claude Code only knows the models its installed version ships with: `claude update` first if
a model you've read about is missing.

The answer is kept in <data dir>/models.json and joins the built-in list in models.py.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ..schema import utcnow
from ..storage import write_atomic
from .backends import claude_code

if TYPE_CHECKING:
    import anthropic

FAMILIES = ("opus", "sonnet", "haiku", "fable")
FILE_NAME = "models.json"
PROBE_TIMEOUT = 90
_MODEL_ID = re.compile(r"^claude-[a-z0-9.-]{1,80}$")
_VERSION_DATE = re.compile(r"-20\d{6}$")


@dataclass
class ModelCheck:
    checked_at: str | None = None
    claude_code: list[str] = field(default_factory=list)  # usable on your plan
    api: list[str] = field(default_factory=list)  # usable with the API key
    unavailable: dict[str, str] = field(default_factory=dict)  # family -> why not
    new: list[str] = field(default_factory=list)  # not known before this check
    api_key: str = "missing"  # missing, ok, rejected or unknown (couldn't ask)
    cli_version: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def catalogue_path() -> Path:
    return Path(os.environ.get("INFORMANT_DATA_DIR") or ".informant_data") / FILE_NAME


def load_check() -> ModelCheck | None:
    """The last check, or None if there hasn't been one (or the file is damaged)."""
    try:
        raw = json.loads(catalogue_path().read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        check = ModelCheck(**{k: raw[k] for k in ModelCheck.__dataclass_fields__ if k in raw})
        check.claude_code = [m for m in check.claude_code if _MODEL_ID.match(m)]
        check.api = [m for m in check.api if _MODEL_ID.match(m)]
        return check
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _clean(name: str) -> str | None:
    """'claude-opus-5-6[1m]' -> 'claude-opus-5-6'; None if it isn't a Claude model name."""
    name = _VERSION_DATE.sub("", name.split("[")[0].strip().lower())
    return name if _MODEL_ID.match(name) else None


def probe_family(cli: str, family: str, run=subprocess.run) -> tuple[str | None, str | None]:
    """(newest model of this family on your plan, None) or (None, why it can't be used)."""
    data, error = claude_code.call_cli(cli, family, "Reply with the word OK.", "OK?", run=run,
                                       timeout=PROBE_TIMEOUT)
    if error:
        return None, error
    names = [n for n in (_clean(m) for m in (data.get("modelUsage") or {})) if n]
    # A call can also touch a small helper model, so take the one from the family we asked for.
    match = next((n for n in names if family in n), None)
    return (match, None) if match else (None, "Claude Code didn't say which model answered")


def check_models(known: list[str], *, run=subprocess.run, cli: str | None = None,
                 client: anthropic.Anthropic | None = None) -> ModelCheck:
    """Ask Claude Code (and the API, if a key is set) which models there are; save and return it.
    `known` = every model already offered, so new ones can be pointed out."""
    from .backends import claude

    check = ModelCheck(checked_at=utcnow().isoformat())
    cli = cli or claude_code.find_cli()
    before = load_check()
    if cli:
        check.cli_version = claude_code.cli_version(cli, run=run)
        with ThreadPoolExecutor(max_workers=len(FAMILIES)) as pool:
            answers = list(pool.map(lambda f: probe_family(cli, f, run), FAMILIES))
        for family, (model, why) in zip(FAMILIES, answers, strict=True):
            if model:
                check.claude_code.append(model)
            else:
                check.unavailable[family] = why or "no answer"
        if not check.claude_code:
            check.notes.append("Claude Code answered for no model: open it once and check you're signed in")
    else:
        check.notes.append("Claude Code isn't installed, so your plan's models couldn't be checked")

    check.api_key, check.api = claude.list_models(client)
    check.api = [m for m in dict.fromkeys(_clean(m) or "" for m in check.api) if m]
    if not (check.claude_code or check.api):
        if before:  # nothing learned (offline?): keep what the last check found
            check.claude_code, check.api = before.claude_code, before.api
        return check
    check.new = [m for m in dict.fromkeys(check.claude_code + check.api) if m not in known]
    try:
        write_atomic(catalogue_path(), json.dumps(check.to_dict(), indent=2))
    except OSError as e:
        check.notes.append(f"the list couldn't be saved ({e.__class__.__name__})")
    return check
