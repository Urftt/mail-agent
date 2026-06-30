"""Milestone 3: run the triage loop in shadow / local-only mode.

Nothing is executed against the mailbox. Decisions + intended actions are
logged to SQLite (data/mail_agent.sqlite) and printed.

Usage:
  uv run python scripts/triage_run.py            # new mail since last run
  uv run python scripts/triage_run.py --recent 25  # most recent 25 (re-runnable)
"""

import argparse

from mail_agent.triage import run


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recent", type=int, metavar="N",
                    help="classify the N most recent messages instead of only-new")
    ap.add_argument("-n", "--limit", type=int, default=25, help="max messages to process")
    args = ap.parse_args()

    incremental = args.recent is None
    limit = args.recent if args.recent is not None else args.limit

    mode = "new since last run" if incremental else f"most recent {limit}"
    print(f"Triage ({mode}), shadow mode — nothing is executed.\n")

    items = run(incremental=incremental, limit=limit)
    if not items:
        print("No messages to triage.")
        return

    review_queue: list[str] = []
    notifications: list[str] = []

    for it in items:
        em, dec = it.email, it.decision
        flags = []
        if it.memory_hint:
            flags.append("mem")
        if dec.corrected_by_memory:
            flags.append("corrected")
        flag_str = f"  [{','.join(flags)}]" if flags else ""
        sender = (em.from_name or em.from_addr)[:30]
        print(f"{dec.category.value:<13} {dec.importance.value:<6} {sender:<32} "
              f"{(em.subject or '(no subject)')[:46]}{flag_str}")

        for a in dec.actions:
            if a.type in ("delete", "unsubscribe"):
                review_queue.append(f"  [{a.type}] {sender}: {em.subject[:50]}")
            elif a.type == "notify":
                notifications.append(f"  {sender}: {em.subject[:50]} — {a.reason[:60]}")

    print(f"\n{'=' * 60}")
    print(f"Notifications ({len(notifications)}):")
    print("\n".join(notifications) if notifications else "  (none)")
    print(f"\nReview queue — destructive actions awaiting approval ({len(review_queue)}):")
    print("\n".join(review_queue) if review_queue else "  (none)")


if __name__ == "__main__":
    main()
