"""Deterministic policy: classification + memory -> proposed actions.

This is the safety boundary. The LLM never chooses actions; these rules do.
Destructive intents (delete, unsubscribe) only ever become queue entries —
executing them requires explicit user approval via `mail-agent review`.
"""

from __future__ import annotations

from .memory import SenderStats
from .models import Category, Classification, EmailMessage, ProposedAction
from .unsubscribe import one_click_url

# Below this confidence we don't even queue a delete; mail just gets labeled.
DELETE_CONFIDENCE_FLOOR = 0.6

LABELS = {
    Category.PERSONAL: "ai-personal",
    Category.WORK: "ai-work",
    Category.ACCOUNT: "ai-account",
    Category.TRANSACTIONAL: "ai-transactional",
    Category.NEWSLETTER: "ai-newsletter",
    Category.MARKETING: "ai-marketing",
    Category.JUNK: "ai-junk",
}

NOTIFY_CATEGORIES = {Category.PERSONAL, Category.WORK, Category.ACCOUNT}


def decide(
    msg: EmailMessage, cls: Classification, stats: SenderStats
) -> list[ProposedAction]:
    actions = [ProposedAction("label", {"label": LABELS[cls.category]})]

    if cls.urgent:
        actions.append(ProposedAction("notify", {"priority": "high"}))
    elif cls.category in NOTIFY_CATEGORIES:
        actions.append(ProposedAction("notify", {"priority": "default"}))

    if cls.category is Category.JUNK and _delete_ok(cls, stats):
        actions.append(ProposedAction("queue_delete", {}))

    if cls.category in (Category.MARKETING, Category.JUNK):
        url = one_click_url(msg.list_unsubscribe, msg.list_unsubscribe_post)
        if url:
            actions.append(ProposedAction("queue_unsubscribe", {"url": url}))

    return actions


def _delete_ok(cls: Classification, stats: SenderStats) -> bool:
    if cls.source == "correction":
        return True  # the user themself said this sender is junk
    if stats.rejected_actions > 0:
        return False  # user has vetoed actions on this sender before; back off
    return cls.confidence >= DELETE_CONFIDENCE_FLOOR
