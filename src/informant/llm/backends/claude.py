"""Claude (Anthropic API, paid). Needs ANTHROPIC_API_KEY.
INFORMANT_MODEL / INFORMANT_EFFORT override model and effort."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING

from pydantic import BaseModel

from ..budget import TOTAL_CHAR_LIMIT
from ..models import claude_model
from ..result import ExtractionResult
from ..single import extract_single
from .base import KEY_PROBLEM, Completion

# The anthropic library takes about 60 MB, so it's imported by the calls that use it, not on start.
if TYPE_CHECKING:
    import anthropic

DEFAULT_EFFORT = "low"  # extraction from supplied text is a simple task


# Whether each key tried in this run worked (memory only, never written anywhere).
_key_works: dict[str, bool] = {}


def key_state() -> str:
    """missing, ok, rejected, or unknown (set, but not tried yet in this run)."""
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        return "missing"
    return {True: "ok", False: "rejected", None: "unknown"}[_key_works.get(key)]


def _note_key(works: bool) -> None:
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if key:
        _key_works[key] = works


def list_models(client: anthropic.Anthropic | None = None) -> tuple[str, list[str]]:
    """(key state, model names the API offers). Reading the list is free, so this is also how
    a key is tested without spending anything."""
    if client is None and key_state() == "missing":
        return "missing", []
    import anthropic

    try:
        client = client or anthropic.Anthropic(timeout=20, max_retries=1)
        names = [m.id for m in client.models.list(limit=100).data]
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        _note_key(False)
        return "rejected", []
    except anthropic.AnthropicError:
        return "unknown", []
    _note_key(True)
    return "ok", names


def complete(system: str, user: str, schema: type[BaseModel],
             client: anthropic.Anthropic | None = None) -> Completion:
    """One structured call: returns an instance of `schema`, or None with a reason."""
    model = claude_model()
    effort = os.environ.get("INFORMANT_EFFORT", DEFAULT_EFFORT)
    own_client = client is None
    if own_client and key_state() in ("missing", "rejected"):
        what = "is not set" if key_state() == "missing" else "was rejected"
        return Completion(None, model, [f"ANTHROPIC_API_KEY {what}; LLM extraction skipped"],
                          problem=KEY_PROBLEM)
    import anthropic

    started = time.monotonic()
    try:
        client = client or anthropic.Anthropic()
        response = client.beta.messages.parse(
            model=model,
            max_tokens=16000,
            # If a safety classifier declines, the API retries on a fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": effort},
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
        )
    except anthropic.AuthenticationError:
        if own_client:
            _note_key(False)
        return Completion(None, model, ["Anthropic API key rejected; LLM extraction skipped"],
                          problem=KEY_PROBLEM)
    except anthropic.APIStatusError as e:
        return Completion(None, model, [f"LLM request failed ({e.status_code}): {e.message}"])
    except anthropic.APIConnectionError:
        return Completion(None, model, ["could not reach the Anthropic API; LLM extraction skipped"])
    except anthropic.AnthropicError as e:  # e.g. no credentials configured
        return Completion(None, model, [f"LLM extraction skipped: {e}"])

    elapsed = time.monotonic() - started
    if response.stop_reason == "refusal":
        return Completion(None, response.model, ["LLM declined this request"], elapsed)
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        return Completion(None, response.model, ["LLM output was incomplete; skipped"], elapsed)
    return Completion(response.parsed_output, response.model, [], elapsed)


def extract_with_claude(company_name: str, pages: list,
                        client: anthropic.Anthropic | None = None) -> ExtractionResult:
    """Single-call extraction: all pages in one request (no caching)."""
    return extract_single(
        company_name, pages, lambda s, u, schema: complete(s, u, schema, client), TOTAL_CHAR_LIMIT)
