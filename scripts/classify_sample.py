"""Milestone 2: classify a sample of recent INBOX mail and print a table.

Read-only. Nothing is labeled, moved, or deleted. Lets us eyeball accuracy
before giving the agent any tools.

Run with:  uv run python scripts/classify_sample.py [N]
"""

import sys
import time

from mail_agent.classifier import classify
from mail_agent.mailbox import connect, fetch_recent


def main() -> None:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 25

    with connect() as client:
        print(f"Fetching {limit} most recent INBOX messages ...")
        emails = fetch_recent(client, limit=limit)

    print(f"Classifying {len(emails)} messages with the local model ...\n")
    header = f"{'CATEGORY':<14} {'IMP':<7} {'U':<2} {'FROM':<28} SUBJECT"
    print(header)
    print("-" * len(header))

    counts: dict[str, int] = {}
    t0 = time.time()
    for em in emails:
        c = classify(em)
        counts[c.category.value] = counts.get(c.category.value, 0) + 1
        unsub = "x" if c.unsubscribe_recommended else " "
        sender = (em.from_name or em.from_addr)[:27]
        subject = (em.subject or "(no subject)")[:50]
        print(f"{c.category.value:<14} {c.importance.value:<7} {unsub:<2} {sender:<28} {subject}")

    dt = time.time() - t0
    print("\nTotals:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if emails:
        print(f"{dt:.1f}s for {len(emails)} emails ({dt / len(emails):.1f}s each)")


if __name__ == "__main__":
    main()
