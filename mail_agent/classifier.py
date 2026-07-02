"""LLM classification. The model's only job is to classify — it proposes no
actions. Small local models are reliable classifiers and unreliable
tool-callers, so the policy layer (policy.py) owns all decisions."""

from __future__ import annotations

from .llm import OllamaClient
from .models import Category, Classification, EmailMessage

_BODY_SNIPPET_CHARS = 1200

_SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": [c.value for c in Category]},
        "urgent": {"type": "boolean"},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "reason": {"type": "string"},
    },
    "required": ["category", "urgent", "confidence", "reason"],
}

_SYSTEM = """You are an email triage classifier for a personal mailbox. \
Mail may be in Dutch or English. Classify each email into exactly one category:

- personal: a real human wrote this to the owner personally (friends, family, acquaintances)
- work: professional correspondence addressed to the owner (clients, colleagues, recruiters with a genuinely personal message)
- account: security alerts, login codes, password resets, verification mails, terms-of-service or privacy-policy changes
- transactional: receipts, order and shipping confirmations, invoices, bookings, appointment confirmations
- newsletter: periodic content the owner likely subscribed to (digests, blogs, community updates)
- marketing: promotions, discounts, product announcements, re-engagement mails ("we miss you")
- junk: spam, scams, phishing, unsolicited cold outreach, obvious mass-mail garbage

Set urgent=true only if the owner should look at this today (security incidents, \
deadlines, a human waiting for an answer, time-critical logistics). Marketing and \
newsletters are never urgent. Routine terms-of-service, privacy-policy, or price-change \
announcements are account mail but NOT urgent. Keep reason to one short sentence."""


def classify(llm: OllamaClient, msg: EmailMessage) -> Classification:
    unsub = "yes" if msg.list_unsubscribe else "no"
    user = (
        f"From: {msg.sender_name} <{msg.sender}>\n"
        f"Subject: {msg.subject}\n"
        f"Date: {msg.date}\n"
        f"Has List-Unsubscribe header: {unsub}\n"
        f"Body (may be truncated):\n{msg.body_text[:_BODY_SNIPPET_CHARS]}"
    )
    raw = llm.chat_json(_SYSTEM, user, _SCHEMA)
    return Classification(
        category=Category(raw["category"]),
        urgent=bool(raw["urgent"]),
        confidence=max(0.0, min(1.0, float(raw["confidence"]))),
        reason=str(raw["reason"]).strip(),
        source="llm",
    )
