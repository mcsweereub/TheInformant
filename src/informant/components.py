"""The programs The Informant uses besides its Python packages, and installing them.

`uv sync` brings the Python packages. The rest is looked after here, so one command
(`informant setup`) or one button in the GUI gets a new PC ready:
  * browser: Playwright's headless Chromium, for websites built with JavaScript. Each Playwright
    version wants its own build, so run setup again after an update (Orpheus's scripts do).
  * tesseract: reads scanned accounts (OCR).
  * claude_code: the AI steps, on your Claude plan. Its own installer keeps it up to date.
Two things only you can do are reported, never attempted: signing in to Claude, and getting a
Companies House key.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values

from .llm.backends import claude_code
from .sources.accounts_pdf import tesseract_path

INSTALLABLE = ("browser", "tesseract", "claude_code")
CHECK_TIMEOUT = 30
INSTALL_TIMEOUT = 1200  # a slow connection, or Windows waiting for permission
_BROWSER_ARGS = ("--only-shell", "chromium")  # the windowless build only: about half the download
_COMPLETE = "INSTALLATION_COMPLETE"  # Playwright's marker for a finished download
# https://claude.com/claude-code: the installer checks the download's checksum itself.
_CLAUDE_WINDOWS = "irm https://claude.ai/install.ps1 | iex"
_CLAUDE_OTHER = "curl -fsSL https://claude.ai/install.sh | bash"

Run = Callable[..., subprocess.CompletedProcess]


@dataclass
class Component:
    id: str
    name: str
    purpose: str
    state: Literal["ok", "missing", "needs_you"]  # needs_you: nothing to install, something to do
    detail: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def project_home() -> Path | None:
    """The Informant's own folder when it runs from a source checkout (which the GUI's does too)."""
    home = Path(__file__).resolve().parents[2]
    return home if (home / ".env.example").is_file() else None


def _call(run: Run, args: list[str], timeout: int, env: dict | None = None) -> tuple[int, str]:
    """(exit code, output). Never raises: a program that can't be started counts as failed."""
    try:
        p = run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                stdin=subprocess.DEVNULL, env=env, creationflags=claude_code._flags())
    except subprocess.TimeoutExpired:
        return 1, f"gave up after {timeout // 60 or 1} min"
    except OSError as e:
        return 1, f"couldn't start {Path(args[0]).name} ({e.__class__.__name__})"
    return p.returncode, f"{p.stdout or ''}\n{p.stderr or ''}".strip()


def _playwright(*args: str) -> list[str]:
    return [sys.executable, "-m", "playwright", "install", *args]


def browser_installed(run: Run = subprocess.run) -> bool:
    """Is the browser build this Playwright version wants downloaded, and finished?"""
    code, text = _call(run, _playwright("--dry-run", *_BROWSER_ARGS), CHECK_TIMEOUT)
    folders = re.findall(r"^\s*Install location:\s*(.+?)\s*$", text, re.M)
    return code == 0 and bool(folders) and all((Path(f) / _COMPLETE).is_file() for f in folders)


def _signed_in(cli: str, run: Run) -> bool | None:
    """Whether Claude Code has a Claude login; None if this version can't say."""
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    _, text = _call(run, [cli, "auth", "status"], CHECK_TIMEOUT, env)
    try:
        return bool(json.loads(text[text.index("{"):text.rindex("}") + 1])["loggedIn"])
    except (ValueError, KeyError, TypeError):
        return None


def _browser(run: Run) -> Component:
    return Component("browser", "Web browser (Chromium)", "reads websites built with JavaScript",
                     "ok" if browser_installed(run) else "missing")


def _tesseract(run: Run) -> Component:
    return Component("tesseract", "Tesseract", "reads scanned accounts",
                     "ok" if tesseract_path() else "missing")


def _claude(run: Run) -> Component:
    c = Component("claude_code", "Claude Code", "runs the AI steps on your Claude plan", "ok")
    cli = claude_code.find_cli()
    if not cli:
        c.state = "missing"
    elif _signed_in(cli, run) is False:
        c.state, c.detail = "needs_you", "open a terminal, run `claude` and sign in"
    return c


def _key(run: Run) -> Component:
    c = Component("companies_house_key", "Companies House key", "needed for every lookup", "ok")
    home = project_home()
    env_file = home / ".env" if home else Path(".env")
    if not (os.environ.get("COMPANIES_HOUSE_API_KEY") or dotenv_values(env_file).get("COMPANIES_HOUSE_API_KEY")):
        c.state = "needs_you"
        c.detail = ("get a free REST key at https://developer.company-information.service.gov.uk/ "
                    f"and put it in {env_file}")
    return c


def check(run: Run = subprocess.run) -> list[Component]:
    """What's there and what isn't. Changes nothing; about a second."""
    with ThreadPoolExecutor() as pool:
        return list(pool.map(lambda f: f(run), (_browser, _tesseract, _claude, _key)))


def _tesseract_command() -> list[str] | None:
    if sys.platform != "win32" or not shutil.which("winget"):
        return None
    return ["winget", "install", "--id", "UB-Mannheim.TesseractOCR", "-e", "--silent",
            "--accept-source-agreements", "--accept-package-agreements", "--disable-interactivity"]


def _claude_command() -> list[str]:
    if sys.platform == "win32":
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _CLAUDE_WINDOWS]
    return ["bash", "-c", _CLAUDE_OTHER]


def install(component: str, run: Run = subprocess.run) -> str | None:
    """Install one of INSTALLABLE. None if it's there afterwards, else what went wrong."""
    if component == "browser":
        command, there = _playwright(*_BROWSER_ARGS), lambda: browser_installed(run)
    elif component == "tesseract":
        command, there = _tesseract_command(), lambda: tesseract_path() is not None
        if command is None:
            return "install Tesseract with your system's package manager (on Windows, winget is needed)"
    elif component == "claude_code":
        command, there = _claude_command(), lambda: claude_code.find_cli() is not None
    else:
        raise ValueError(f"unknown component {component!r}")
    _, text = _call(run, command, INSTALL_TIMEOUT)
    if there():  # judged by the result: winget, for one, reports "already installed" as an error
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[-3:])[:400] or "the installer finished but it still can't be found"


def create_env_file() -> Path | None:
    """Start a .env from the example if there isn't one, so there's a place for the key.
    Never touches an existing file."""
    home = project_home()
    if home is None:
        return None
    target = home / ".env"
    try:
        with open(target, "x", encoding="utf-8") as f:
            f.write((home / ".env.example").read_text(encoding="utf-8"))
    except FileExistsError:
        return None
    return target


def install_missing(run: Run = subprocess.run, *,
                    on_start: Callable[[Component], None] = lambda c: None) -> tuple[list[Component], dict[str, str]]:
    """Install whatever is missing, one at a time (two installers at once get in each other's
    way on Windows). Returns (how things stand now, {component id: what went wrong})."""
    create_env_file()
    errors: dict[str, str] = {}
    for c in check(run):
        if c.state == "missing":
            on_start(c)
            if problem := install(c.id, run):
                errors[c.id] = problem
    return check(run), errors
