"""Which LLM backend and model to use, and the list offered by `informant model`.

INFORMANT_LLM picks the backend: "claude_code" (your Claude plan through Claude Code),
"claude" (the paid API), "ollama", or "auto" (the default: Claude Code if it's installed,
else the API if ANTHROPIC_API_KEY is set, else Ollama). INFORMANT_MODEL and OLLAMA_MODEL
pick the model for each backend; HUB_CLAUDE_MODEL (set by MyHub when it starts the module)
takes the place of INFORMANT_MODEL.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import httpx

DEFAULT_MODEL = "claude-opus-5-6"
DEFAULT_OLLAMA_MODEL = "qwen3:4b"  # gemma4:12b timed out (>15 min) on a CPU-only laptop
DEFAULT_OLLAMA_HOST = "http://localhost:11434"

# Claude models always offered; `informant model --check` (or "Check for new models" in the
# GUI) adds whatever else your plan has by then (see catalogue.py).
CLAUDE_MODELS: list[tuple[str, str]] = [
    ("claude-opus-5-6", "most capable"),
    ("claude-sonnet-5-6", "balanced, faster"),
    ("claude-haiku-5-5", "quickest and lightest"),
]


@dataclass
class ModelOption:
    backend: str  # claude_code / claude / ollama
    model: str
    notes: str


BACKENDS = ("claude_code", "claude", "ollama")
CLAUDE_BACKENDS = ("claude_code", "claude")
CLAUDE_CODE_NOTE = "your Claude plan via Claude Code, no API key"


def claude_code_installed() -> bool:
    from .backends.claude_code import find_cli

    return find_cli() is not None


def choose_backend() -> str:
    choice = os.environ.get("INFORMANT_LLM", "auto").strip().lower().replace("-", "_")
    if choice in BACKENDS:
        return choice
    if claude_code_installed():
        return "claude_code"
    return "claude" if os.environ.get("ANTHROPIC_API_KEY") else "ollama"


def claude_model() -> str:
    """The Claude model: the one MyHub gave this module (HUB_CLAUDE_MODEL, set when the hub starts it),
    else INFORMANT_MODEL, else the default."""
    hub = (os.environ.get("HUB_CLAUDE_MODEL") or "").strip()
    if re.fullmatch(r"[A-Za-z0-9._:-]{1,100}", hub):
        return hub
    return os.environ.get("INFORMANT_MODEL", DEFAULT_MODEL)


def current_model() -> tuple[str, str]:
    backend = choose_backend()
    if backend in CLAUDE_BACKENDS:
        return backend, claude_model()
    return backend, os.environ.get("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL)


def ollama_host() -> str:
    host = os.environ.get("OLLAMA_HOST", DEFAULT_OLLAMA_HOST).rstrip("/")
    return host if host.startswith("http") else "http://" + host


def list_ollama_models(http: httpx.Client | None = None) -> list[ModelOption] | None:
    """Installed local models, or None if Ollama isn't running."""
    try:
        if http is None:
            resp = httpx.get(f"{ollama_host()}/api/tags", timeout=5)
        else:
            resp = http.get(f"{ollama_host()}/api/tags")
        resp.raise_for_status()
    except (httpx.HTTPError, ValueError):
        return None
    options = []
    for m in resp.json().get("models", []):
        d = m.get("details") or {}
        size_gb = (m.get("size") or 0) / 1e9
        bits = [x for x in (d.get("parameter_size"), d.get("quantization_level")) if x]
        bits.append(f"{size_gb:.1f} GB" if size_gb else "")
        options.append(ModelOption("ollama", m["name"], "free, local: " + ", ".join(b for b in bits if b)))
    return options


def model_options() -> tuple[list[ModelOption], bool]:
    """All selectable models, and whether Ollama was reachable."""
    local = list_ollama_models()
    return claude_options() + (local or []), local is not None


def claude_options() -> list[ModelOption]:
    """Claude models through Claude Code (your plan) first, then through the paid API."""
    from .catalogue import load_check

    check = load_check()
    notes = dict(CLAUDE_MODELS)

    def options(backend: str, found: list[str], route: str) -> list[ModelOption]:
        names = _by_family(list(dict.fromkeys(list(notes) + found)))
        return [ModelOption(backend, m, f"{notes[m]}; {route}" if m in notes else route) for m in names]

    return (options("claude_code", check.claude_code if check else [], CLAUDE_CODE_NOTE)
            + options("claude", check.api if check else [], "paid, needs a working API key"))


def _by_family(names: list[str]) -> list[str]:
    """Opus, Sonnet, Haiku, then anything else; newest first within each."""
    def key(name: str) -> tuple:
        family = next((i for i, f in enumerate(("opus", "sonnet", "haiku")) if f in name), 9)
        return family, tuple(-int(n) for n in re.findall(r"\d+", name))

    return sorted(names, key=key)
