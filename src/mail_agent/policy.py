"""Turn a classification (+ memory) into intended triage actions.

Deterministic and transparent on purpose: given a category and sender history,
decide what *should* happen. Whether it actually executes is the caller's
concern — in shadow / local-only mode nothing here runs against the mailbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from mail_agent.classifier import Category, Classification, Importance
from mail_agent.mailbox import EmailSummary
from mail_agent.memory import SenderReputation


@dataclass
class Action:
    type: str  # label | move | delete | unsubscribe | notify
    target: str  # label name / folder / reason
    reason: str

    def as_dict(self) -> dict:
        return {"type": self.type, "target": self.target, "reason": self.reason}


@dataclass
class Decision:
    category: Category
    importance: Importance
    actions: list[Action] = field(default_factory=list)
    corrected_by_memory: bool = False


# Category -> label name written (conceptually) into Proton.
_LABELS = {
    Category.IMPORTANT: "ai/important",
    Category.PERSONAL: "ai/personal",
    Category.TRANSACTIONAL: "ai/transactional",
    Category.NEWSLETTER: "ai/newsletter",
    Category.MARKETING: "ai/marketing",
    Category.SOCIAL: "ai/social",
    Category.JUNK: "ai/junk",
}


def decide(
    classification: Classification,
    email: EmailSummary,
    sender: SenderReputation | None,
) -> Decision:
    """Compute intended actions. Memory corrections override the model."""
    category = classification.category
    corrected = False

    # A user correction for this sender wins over the model's guess.
    if sender and sender.corrected_category:
        try:
            category = Category(sender.corrected_category)
            corrected = True
        except ValueError:
            pass

    actions: list[Action] = [
        Action("label", _LABELS[category], f"classified as {category.value}")
    ]

    if category == Category.JUNK:
        actions.append(
            Action("delete", "Trash", "junk/spam — move to Trash (queued for review)")
        )
    elif category in (Category.MARKETING, Category.NEWSLETTER):
        if classification.unsubscribe_recommended and email.has_list_unsubscribe:
            actions.append(
                Action(
                    "unsubscribe",
                    "List-Unsubscribe header",
                    "unwanted bulk mail with one-click unsubscribe (queued for review)",
                )
            )

    # Notify on anything that needs the user's attention.
    if category == Category.IMPORTANT or classification.importance == Importance.HIGH:
        actions.append(
            Action("notify", "important", classification.reason or "needs your attention")
        )

    return Decision(
        category=category,
        importance=classification.importance,
        actions=actions,
        corrected_by_memory=corrected,
    )
