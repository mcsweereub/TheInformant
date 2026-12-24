"""Run the configured backend over a company's material, in one call or in stages.

Strategy (INFORMANT_LLM_STRATEGY or --llm-strategy):
  single  everything in one call
  staged  notes per part, then a merge call (see staged.py)
  auto    Claude (Claude Code or the API): single (its context is huge, and fewer calls cost less).
          Ollama: single when the text fits comfortably, otherwise staged.

Pass an LlmCache to answer repeated, identical calls from disk.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from ..errors import ConfigError
from ..progress import ProgressFn
from .backends import claude, claude_code, ollama
from .backends.base import KEY_PROBLEM, CompleteFn, Completion, with_cache
from .budget import OLLAMA_TOTAL_CHAR_LIMIT, TOTAL_CHAR_LIMIT
from .models import CLAUDE_BACKENDS, choose_backend, claude_model
from .result import ExtractionResult
from .single import extract_single
from .staged import extract_staged, needs_staging

if TYPE_CHECKING:
    import anthropic

STRATEGIES = ("auto", "single", "staged")
OLLAMA_SINGLE_LIMIT = 12_000  # above this (after removing repeats), auto goes staged


def choose_strategy(backend: str, pages: list, requested: str | None = None) -> str:
    strategy = (requested or os.environ.get("INFORMANT_LLM_STRATEGY") or "auto").strip().lower()
    if strategy not in STRATEGIES:
        raise ConfigError(f"LLM strategy must be auto, single or staged, not {strategy!r}.")
    if strategy != "auto":
        return strategy
    if backend in CLAUDE_BACKENDS:
        return "single"
    return "staged" if needs_staging(pages, OLLAMA_SINGLE_LIMIT) else "single"


def _model_id(backend: str) -> str:
    """Identifies the configured model for cache keys (before any call is made)."""
    if backend == "claude_code":
        return f"claude_code/{claude_model()}"
    if backend == "claude":
        model = claude_model()
        effort = os.environ.get("INFORMANT_EFFORT", claude.DEFAULT_EFFORT)
        return f"claude/{model}/effort={effort}"
    return ollama.model_label()


def _through_claude_code(refused: Completion, system, user, schema) -> Completion:
    """The API key doesn't work: use your Claude plan instead, if Claude Code is installed.
    Only ever in this direction. Nothing switches to the paid API by itself."""
    if claude_code.find_cli() is None:
        return refused
    c = claude_code.complete(system, user, schema)
    if c.data is not None:
        c.notes.append("the Anthropic API key doesn't work, so your Claude plan was used "
                       "through Claude Code instead")
    return c


def make_complete(client: anthropic.Anthropic | None = None,
                  cache=None) -> tuple[CompleteFn, str]:
    """The configured backend as a `complete(system, user, schema)` function, cached
    if a cache is given. Returns (complete, backend name). Use this for any LLM
    call, so every feature shares the same model choice and cache."""
    backend = "claude" if client is not None else choose_backend()
    complete: CompleteFn
    if backend == "claude":
        def complete(system, user, schema):
            c = claude.complete(system, user, schema, client)
            if c.problem == KEY_PROBLEM and client is None:
                return _through_claude_code(c, system, user, schema)
            return c
    elif backend == "claude_code":
        complete = claude_code.complete
    else:
        complete = ollama.complete
    if cache is not None:
        complete = with_cache(complete, cache, _model_id(backend))
    return complete, backend


def extract_with_llm(company_name: str, pages: list,
                     client: anthropic.Anthropic | None = None, *,
                     strategy: str | None = None,
                     progress: ProgressFn | None = None,
                     cache=None) -> ExtractionResult:
    """Run whichever backend is configured. Passing an Anthropic client forces Claude."""
    complete, backend = make_complete(client, cache)
    chosen = choose_strategy(backend, pages, strategy)

    if chosen == "single":
        limit = TOTAL_CHAR_LIMIT if backend in CLAUDE_BACKENDS else OLLAMA_TOTAL_CHAR_LIMIT
        return extract_single(company_name, pages, complete, limit)
    return extract_staged(company_name, pages, complete, progress)
