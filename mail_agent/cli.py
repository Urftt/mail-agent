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
    for name, help_text in (
        ("approve", "execute queued action(s)"),
        ("reject", "dismiss queued action(s); teaches the agent to back off"),
    ):
        p = review_sub.add_parser(name, help=help_text)
        p.add_argument("ids", type=int, nargs="*")
        p.add_argument("--sender", help="resolve all pending actions from this address")

    p_dec = sub.add_parser("decisions", help="audit recent classification decisions")
    p_dec.add_argument("--last", type=int, default=50)
    p_dec.add_argument("--category", choices=[c.value for c in Category])

    p_correct = sub.add_parser("correct", help="teach the agent the right category for a sender")
    p_correct.add_argument("sender", help="email address")
    p_correct.add_argument("category", choices=[c.value for c in Category])
    p_correct.add_argument("--note", default="")

    sub.add_parser("stats", help="show what the agent has learned and done")

    p_web = sub.add_parser("web", help="local review UI (loopback only)")
    p_web.add_argument("--port", type=int, default=8765)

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
        case "decisions":
            _decisions(args, memory)
        case "correct":
            memory.set_correction(args.sender, Category(args.category), args.note)
            print(f"Noted: mail from {args.sender.lower()} is {args.category} from now on.")
        case "stats":
            print(json.dumps(memory.stats(), indent=2))
        case "web":
            from .web import create_app

            print(f"Review UI on http://127.0.0.1:{args.port}")
            create_app(cfg).run(host="127.0.0.1", port=args.port)


def _review(args: argparse.Namespace, cfg: Config, memory: Memory) -> None:
    command = getattr(args, "review_command", None) or "list"
    if command == "list":
        pending = memory.pending_actions()
        if not pending:
            print("Review queue is empty.")
            return
        print(f"{len(pending)} pending action(s):\n")
        for a in sorted(pending, key=lambda a: (a.kind, a.sender, a.id)):
            print(f"  #{a.id:<4} {a.kind:<12} {a.sender:<40.40} {a.subject:<50.50}")
        print(
            "\nUse `mail-agent review approve|reject <id>… [--sender addr]`. "
            "Rejecting teaches the agent to back off for that sender."
        )
        return
    pairs = [(i, memory.get_action(i)) for i in args.ids]
    if args.sender:
        pairs += [(a.id, a) for a in memory.pending_for_sender(args.sender)]
    if not pairs:
        raise SystemExit("Give one or more action ids and/or --sender.")
    for action_id, action in pairs:
        if action is None or action.status != "pending":
            print(f"  #{action_id}: not a pending action, skipped.")
            continue
        if command == "approve":
            outcome = review_mod.execute(cfg, memory, action)
            print(f"  #{action.id} {action.kind} {action.sender}: {outcome}")
        else:
            review_mod.reject(memory, action)
            print(f"  #{action.id} {action.kind} {action.sender}: rejected (agent will back off)")


def _decisions(args: argparse.Namespace, memory: Memory) -> None:
    rows = memory.recent_decisions(limit=args.last, category=args.category)
    if not rows:
        print("No decisions logged yet. Run `mail-agent run` first.")
        return
    print(f"Last {len(rows)} decision(s), newest first:\n")
    for r in reversed(rows):
        flag = "❗" if r["urgent"] else "  "
        print(
            f"{flag}{r['category']:<14} ({r['confidence']:.2f}, {r['source']:<10}) "
            f"{r['sender']:<40.40} {r['subject']:<55.55}"
        )
    print(
        "\nDisagree with one? `mail-agent correct <sender> <category>` — "
        "your word permanently overrides the model for that sender."
    )


if __name__ == "__main__":
    main()
