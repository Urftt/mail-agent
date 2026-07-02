"""CLI entry point: run triage, review the destructive-action queue, teach
the agent corrections, inspect its memory."""

from __future__ import annotations

import argparse
import json

from . import review as review_mod
from .agent import TriageAgent
from .config import Config
from .llm import OllamaClient
from .memory import Memory
from .models import Category
from .notify import notifier_from_config


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="mail-agent",
        description="Agentic triage for Proton Mail. Never sends mail; destructive "
        "actions are queued for your approval.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="triage new mail")
    p_run.add_argument("--recent", type=int, help="re-triage the last N messages instead of only new ones")
    p_run.add_argument("--folder", default="INBOX")
    p_run.add_argument(
        "--live-labels",
        action="store_true",
        help="actually apply ai-* labels in the mailbox (default: dry-run, log only)",
    )

    p_review = sub.add_parser("review", help="inspect and resolve the queued destructive actions")
    review_sub = p_review.add_subparsers(dest="review_command")
    review_sub.add_parser("list", help="show pending actions (default)")
    p_approve = review_sub.add_parser("approve", help="execute queued action(s)")
    p_approve.add_argument("ids", type=int, nargs="+")
    p_reject = review_sub.add_parser("reject", help="dismiss queued action(s); teaches the agent to back off")
    p_reject.add_argument("ids", type=int, nargs="+")

    p_correct = sub.add_parser("correct", help="teach the agent the right category for a sender")
    p_correct.add_argument("sender", help="email address")
    p_correct.add_argument("category", choices=[c.value for c in Category])
    p_correct.add_argument("--note", default="")

    sub.add_parser("stats", help="show what the agent has learned and done")

    args = parser.parse_args()
    cfg = Config.from_env()
    memory = Memory(cfg.db_path)
    try:
        dispatch(args, cfg, memory)
    finally:
        memory.close()


def dispatch(args: argparse.Namespace, cfg: Config, memory: Memory) -> None:
    match args.command:
        case "run":
            agent = TriageAgent(
                cfg,
                memory,
                OllamaClient(cfg.ollama_url, cfg.ollama_model),
                notifier_from_config(cfg),
                live_labels=args.live_labels,
            )
            report = agent.run(folder=args.folder, recent=args.recent)
            if report.processed:
                cats = ", ".join(f"{k}: {v}" for k, v in sorted(report.by_category.items()))
                print(
                    f"\nDone. {report.processed} triaged ({cats}); "
                    f"{report.notified} notification(s), {report.queued} queued for review, "
                    f"{report.labeled} label(s) applied."
                )
                if report.queued:
                    print("Run `mail-agent review` to approve or reject queued actions.")
        case "review":
            _review(args, cfg, memory)
        case "correct":
            memory.set_correction(args.sender, Category(args.category), args.note)
            print(f"Noted: mail from {args.sender.lower()} is {args.category} from now on.")
        case "stats":
            print(json.dumps(memory.stats(), indent=2))


def _review(args: argparse.Namespace, cfg: Config, memory: Memory) -> None:
    command = getattr(args, "review_command", None) or "list"
    if command == "list":
        pending = memory.pending_actions()
        if not pending:
            print("Review queue is empty.")
            return
        print(f"{len(pending)} pending action(s):\n")
        for a in pending:
            extra = f" → {a.payload['url']}" if a.kind == "unsubscribe" else ""
            print(f"  #{a.id:<4} {a.kind:<12} {a.sender:<40.40} {a.subject:<50.50}{extra}")
        print("\nUse `mail-agent review approve <id>…` or `mail-agent review reject <id>…`.")
        return
    for action_id in args.ids:
        action = memory.get_action(action_id)
        if action is None or action.status != "pending":
            print(f"  #{action_id}: not a pending action, skipped.")
            continue
        if command == "approve":
            outcome = review_mod.execute(cfg, memory, action)
            print(f"  #{action_id} {action.kind} {action.sender}: {outcome}")
        else:
            review_mod.reject(memory, action)
            print(f"  #{action_id} {action.kind} {action.sender}: rejected (agent will back off)")


if __name__ == "__main__":
    main()
