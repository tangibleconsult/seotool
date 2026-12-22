"""
One place for every Claude call that writes copy people will read: rewrites, outreach emails, intro emails, review
replies, Google posts, content briefs. They all use the best writing model (Claude Opus 5.5) so the content never gets
worse than what the site has today. Set WRITING_MODEL to override it.

write(system, prompt)                 -> text, or "" with a reason logged
write_json(system, prompt, schema)    -> dict, or None
Both return quietly when the Anthropic key or package is missing, so every caller has a non-AI fallback.
"""

from __future__ import annotations

import json
import os

WRITING_MODEL = os.environ.get("WRITING_MODEL", "claude-opus-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Price per million tokens (input, output), for the cost notes in the app. Checked Dec 2026.
PRICES = {"claude-opus-5-5": (4.00, 20.00), "claude-sonnet-5-5": (2.00, 10.00), "claude-haiku-5-5": (0.10, 0.50)}


def ready():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        return False
    return True


def _client():
    import anthropic
    return anthropic.Anthropic()


def create(log=print, **kw):
    """messages.create on the writing model with the server-side refusal fallback. Returns the response or None."""
    if not ready():
        log("  Claude skipped: add the Anthropic key on Connections (and pip install anthropic).")
        return None
    import anthropic
    kw.setdefault("max_tokens", 16000)
    kw.setdefault("output_config", {})
    kw["output_config"].setdefault("effort", "medium")
    model = kw.pop("model", None) or WRITING_MODEL
    extra = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if model.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable")) else {}
    try:
        api = _client().beta.messages if extra else _client().messages
        resp = api.create(model=model, **extra, **kw)
    except anthropic.AuthenticationError:
        log("  Claude stopped: the Anthropic key isn't valid.")
        return None
    except anthropic.RateLimitError:
        log("  Claude is rate limited right now. Try again in a minute.")
        return None
    except anthropic.APIStatusError as e:
        log(f"  Claude error {e.status_code}: {e.message}")
        return None
    except anthropic.APIConnectionError as e:
        log(f"  Claude connection error: {e}")
        return None
    if resp.stop_reason == "refusal":
        log("  Claude declined this one.")
        return None
    return resp


def text_of(resp):
    return "".join(b.text for b in (resp.content if resp else []) if getattr(b, "type", "") == "text").strip()


def write(system, prompt, log=print, effort="medium", max_tokens=8000):
    return text_of(create(log, system=system, max_tokens=max_tokens, output_config={"effort": effort},
                          messages=[{"role": "user", "content": prompt}]))


def write_json(system, prompt, schema, log=print, effort="medium", max_tokens=16000):
    resp = create(log, system=system, max_tokens=max_tokens,
                  output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
                  messages=[{"role": "user", "content": prompt}])
    t = text_of(resp)
    if not t:
        return None
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        log("  Claude's answer wasn't valid JSON; skipped.")
        return None


def strict(props, required=None):
    """Small helper for JSON schemas: an object with these properties, all required, nothing extra."""
    return {"type": "object", "additionalProperties": False, "required": required or list(props), "properties": props}
