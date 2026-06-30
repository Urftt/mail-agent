"""The triage loop: fetch mail, recall sender memory, classify, decide, record.

Shadow / local-only mode: intended actions are computed and logged to SQLite,
but nothing is executed against the Proton mailbox.
"""

from __future__ import annotations

from dataclasses import dataclass

from mail_agent import memory
from mail_agent.classifier import classify
from mail_agent.mailbox import EmailSummary, connect, fetch_new, fetch_recent
from mail_agent.policy import Decision, decide


@dataclass
class TriageItem:
    email: EmailSummary
    decision: Decision
    memory_hint: str | None


def triage_emails(emails: list[EmailSummary], conn) -> list[TriageItem]:
    """Run the full loop over already-fetched emails, recording to `conn`."""
    items: list[TriageItem] = []
    for em in emails:
        sender = memory.get_sender(conn, em.from_addr) if em.from_addr else None
        hint = sender.hint() if sender else None

        classification = classify(em, memory_hint=hint)
        decision = decide(classification, em, sender)

        # Memory updates with the *effective* category (after any correction).
        memory.update_sender(conn, em.from_addr, em.from_name, decision.category.value)
        memory.record_decision(
            conn,
            folder="INBOX",
            uid=em.uid,
            from_addr=em.from_addr,
            from_name=em.from_name,
            subject=em.subject,
            category=decision.category.value,
            importance=decision.importance.value,
            unsubscribe=classification.unsubscribe_recommended,
            reason=classification.reason,
            actions=[a.as_dict() for a in decision.actions],
            executed=False,  # local-only: nothing runs against the mailbox
        )
        items.append(TriageItem(email=em, decision=decision, memory_hint=hint))
    return items


def run(folder: str = "INBOX", incremental: bool = True, limit: int = 25) -> list[TriageItem]:
    """Fetch and triage mail. Incremental processes only UIDs since last run."""
    state_key = f"last_uid:{folder}"
    with memory.connect() as conn:
        with connect() as client:
            if incremental:
                last_uid = int(memory.get_state(conn, state_key) or 0)
                emails = fetch_new(client, folder, last_uid=last_uid, max_count=limit)
            else:
                emails = fetch_recent(client, folder, limit=limit)

        items = triage_emails(emails, conn)

        if emails:
            highest = max(e.uid for e in emails)
            prev = int(memory.get_state(conn, state_key) or 0)
            memory.set_state(conn, state_key, str(max(highest, prev)))
    return items
