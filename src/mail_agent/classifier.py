"""Classify an email into a triage category using a local Gemma 4 model via Ollama.

Read-only: this only produces a judgment. Acting on it comes later.
"""

from __future__ import annotations

from enum import Enum

import ollama
from pydantic import BaseModel, Field

from mail_agent.mailbox import EmailSummary

MODEL = "gemma4:e4b-it-qat"


class Category(str, Enum):
    IMPORTANT = "important"  # needs your attention or action soon
    PERSONAL = "personal"  # a real human, not urgent
    TRANSACTIONAL = "transactional"  # receipts, orders, confirmations, account notices
    NEWSLETTER = "newsletter"  # content you opted into
    MARKETING = "marketing"  # promotional / sales
    SOCIAL = "social"  # notifications from social platforms
    JUNK = "junk"  # spam, phishing, unwanted


class Importance(str, Enum):
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


class Classification(BaseModel):
    category: Category
    importance: Importance
    unsubscribe_recommended: bool = Field(
        description="True only for marketing/newsletter mail the user likely no longer wants."
    )
    reason: str = Field(description="One short sentence justifying the category.")


_SYSTEM = """You are an email triage assistant. Classify a single email into exactly one \
category and judge how important it is to the user. Be decisive.

Categories:
- important: needs the user's attention or action soon (personal/work, time-sensitive, \
security alerts, bills due, anything a human is waiting on).
- personal: from a real person but not urgent.
- transactional: receipts, order/shipping updates, confirmations, routine account notices.
- newsletter: content the user opted into (digests, updates from sites they follow).
- marketing: promotional or sales email, often with an unsubscribe link.
- social: notifications from social media or community platforms.
- junk: spam, phishing, scams, or clearly unwanted mail.

Set unsubscribe_recommended=true only for marketing/newsletter mail that looks unwanted. \
Never recommend unsubscribing from important, personal, or transactional mail.
Respond ONLY with the structured fields."""


def classify(
    email: EmailSummary, model: str = MODEL, memory_hint: str | None = None
) -> Classification:
    """Classify one email. Returns a validated Classification.

    `memory_hint` is an optional note from sender history (see memory.py) that
    is appended to the prompt so past decisions inform the current one.
    """
    content = email.for_prompt()
    if memory_hint:
        content += f"\n\nMemory: {memory_hint}"
    response = ollama.chat(
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": content},
        ],
        format=Classification.model_json_schema(),
        options={
            "temperature": 0.0,
            # Our prompts are ~2KB; the model defaults to a 128K context and
            # sizes its KV cache to match. Cap it so CPU inference stays fast.
            # (Don't set num_predict: with structured-output grammar a token
            # cap makes the model emit nothing — let it finish naturally.)
            "num_ctx": 4096,
        },
    )
    return Classification.model_validate_json(response["message"]["content"])
