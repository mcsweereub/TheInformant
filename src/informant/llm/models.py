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

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_OLLAMA_MODEL = "qwen3:4b"  # gemma4:12b timed out (>15 min) on a CPU-only laptop
DEFAULT_OLLAMA_HOST = "http://localhost:11434"

# Claude models offered by `informant model`, with rough cost per company
# (~20k input + ~1.5k output tokens).
CLAUDE_MODELS: list[tuple[str, str]] = [
    ("claude-opus-5-5", "most capable, about 9p per company"),
    ("claude-sonnet-5-5", "balanced, about 4p per company"),
    ("claude-haiku-5-5", "cheapest Claude, about 0.3p per company"),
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
    return ([ModelOption("claude_code", m, CLAUDE_CODE_NOTE) for m, _ in CLAUDE_MODELS]
            + [ModelOption("claude", m, f"API: {n}") for m, n in CLAUDE_MODELS])
