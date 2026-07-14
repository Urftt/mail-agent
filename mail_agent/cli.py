from __future__ import annotations

import argparse
import getpass
import json
import re
import socket
import sqlite3
import sys
from email.message import EmailMessage
from pathlib import Path
from typing import Sequence
from urllib.request import urlopen

from mail_agent.config import Settings, write_env_file
from mail_agent.db import Database
from mail_agent.evaluation import evaluate_classifier
from mail_agent.models import AttentionPolicy, CleanupAction, ProcessResult
from mail_agent.operations import build_bridge, build_classifier, scan_mail
from mail_agent.parser import parse_message
from mail_agent.policy import DecisionPolicy, PolicyConfig
from mail_agent.rules import RoutingRule
from mail_agent.service import MailTriageService


def _json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("value must be greater than zero")
    return parsed


def _database(settings: Settings, override: str | None) -> Database:
    return Database(override or settings.db_path)


def _result_dict(result: ProcessResult, *, subject: str, sender: str) -> dict[str, object]:
    return {
        "message_id": result.database_message_id,
        "sender": sender,
        "subject": subject,
        "confidence": round(result.classification.confidence, 3),
        "attention": result.classification.attention.value,
        "attention_confidence": round(
            result.classification.notification_confidence, 3
        ),
        "cleanup": result.classification.cleanup.value,
        "destination": result.classification.destination,
        "rationale": result.classification.rationale,
        "classifier": result.classification.source,
        "route": result.plan.action,
        "route_status": result.route_status,
        "notification_status": result.notification_status,
    }


def _sample_messages() -> list[bytes]:
    samples: list[EmailMessage] = []

    marketing = EmailMessage()
    marketing["From"] = "Example Shop <news@shop.example>"
    marketing["To"] = "owner@example.net"
    marketing["Subject"] = "Summer sale: save up to 40%"
    marketing["Message-ID"] = "<marketing-1@example>"
    marketing["List-ID"] = "Example Shop News <news.shop.example>"
    marketing["List-Unsubscribe"] = "<https://shop.example/unsubscribe/opaque-token>"
    marketing.set_content("Special offer for subscribers. Shop now while the sale lasts.")
    samples.append(marketing.as_bytes())

    support = EmailMessage()
    support["From"] = "Example Shop Support <support@shop.example>"
    support["To"] = "owner@example.net"
    support["Subject"] = "Re: Support ticket 1842"
    support["Message-ID"] = "<support-2@example>"
    support["In-Reply-To"] = "<support-1@example>"
    support.set_content("Your request has been reviewed. Could you send the order number?")
    samples.append(support.as_bytes())

    important = EmailMessage()
    important["From"] = "Bank Security <alerts@bank.example>"
    important["To"] = "owner@example.net"
    important["Subject"] = "Action required: payment failed"
    important["Message-ID"] = "<important-1@example>"
    important.set_content("A recurring payment failed. Please review it in the official app.")
    samples.append(important.as_bytes())
    return samples


def command_init(args: argparse.Namespace, settings: Settings) -> int:
    with _database(settings, args.db) as database:
        _json({"database": database.path, "status": "initialized"})
    return 0


def command_configure(args: argparse.Namespace, settings: Settings) -> int:
    path = Path(args.path).expanduser()
    if path.exists() and not args.force:
        raise ValueError(f"{path} already exists; use --force to replace it")
    username = input("Proton Bridge IMAP username: ").strip()
    password = getpass.getpass("Proton Bridge IMAP password: ")
    write_env_file(
        path,
        settings=settings,
        username=username,
        password=password,
        classifier="ollama",
    )
    _json({"path": str(path), "status": "configured", "mode": "0600"})
    return 0


def command_demo(args: argparse.Namespace, settings: Settings) -> int:
    database_path = args.db or ":memory:"
    with Database(database_path) as database:
        classifier = build_classifier(settings, database, args.classifier)
        policy = DecisionPolicy(PolicyConfig(dry_run=True))
        service = MailTriageService(database=database, classifier=classifier, policy=policy)
        results = []
        for index, raw in enumerate(_sample_messages(), start=1):
            message = parse_message(raw, uid=f"demo-{index}")
            result = service.process(message)
            results.append(
                _result_dict(result, subject=message.subject, sender=message.sender_email)
            )
        _json(results)
    return 0


def command_evaluate(args: argparse.Namespace, settings: Settings) -> int:
    with Database(":memory:") as database:
        classifier = build_classifier(settings, database, args.classifier)
        selected = set(args.case) if args.case else None
        _json(evaluate_classifier(classifier, case_names=selected))
    return 0


def command_doctor(args: argparse.Namespace, settings: Settings) -> int:
    checks: dict[str, object] = {
        "safety": {
            "dry_run": settings.dry_run,
            "allowed_destinations": sorted(settings.allowed_destinations),
            "smtp_capability": False,
        }
    }
    try:
        with socket.create_connection(
            (settings.imap_host, settings.imap_port), timeout=2.0
        ):
            checks["bridge"] = {
                "reachable": True,
                "credentials_present": bool(
                    settings.imap_user and settings.imap_password
                ),
            }
    except OSError as exc:
        checks["bridge"] = {"reachable": False, "error": type(exc).__name__}
    try:
        with urlopen(f"{settings.ollama_url.rstrip('/')}/api/tags", timeout=3.0) as response:
            raw_payload = response.read(1_000_001)
            if len(raw_payload) > 1_000_000:
                raise RuntimeError("Ollama tag response exceeded 1 MB")
            payload = json.loads(raw_payload.decode("utf-8"))
        model_names = [model.get("name") for model in payload.get("models", [])]
        checks["ollama"] = {
            "reachable": True,
            "configured_model": settings.ollama_model,
            "model_installed": settings.ollama_model in model_names,
            "models": model_names,
        }
    except Exception as exc:
        checks["ollama"] = {"reachable": False, "error": type(exc).__name__}
    with _database(settings, args.db) as database:
        checks["database"] = {"reachable": True, "path": database.path}
    _json(checks)
    return 0


def command_list_mailboxes(args: argparse.Namespace, settings: Settings) -> int:
    with build_bridge(settings) as bridge:
        _json(bridge.list_mailboxes())
    return 0


def command_ui(args: argparse.Namespace, settings: Settings) -> int:
    from mail_agent.web import run_web_ui

    return run_web_ui(
        settings=settings,
        database_path=args.db,
        port=args.port,
        open_browser=not args.no_open,
    )


def command_scan(args: argparse.Namespace, settings: Settings) -> int:
    scanned = scan_mail(
        settings,
        database_path=args.db,
        limit=args.limit,
        classifier_override=args.classifier,
        reprocess=args.reprocess,
        execute_requested=args.execute,
    )
    _json(
        [
            _result_dict(
                item.result,
                subject=item.message.subject,
                sender=item.message.sender_email,
            )
            for item in scanned
        ]
    )
    return 0


def command_decisions(args: argparse.Namespace, settings: Settings) -> int:
    with _database(settings, args.db) as database:
        _json(database.list_decisions(limit=args.limit))
    return 0


def command_rule_add(args: argparse.Namespace, settings: Settings) -> int:
    rule = RoutingRule(
        name=args.name,
        field=args.field,
        pattern=args.pattern,
        destination=args.destination,
        attention=AttentionPolicy(args.attention),
        cleanup=CleanupAction(args.cleanup),
        priority=args.priority,
    )
    # Validate both the field and regex before persisting.
    re.compile(rule.pattern, re.IGNORECASE)
    if rule.field not in {
        "sender_email",
        "sender_domain",
        "subject",
        "body",
    } and not rule.field.startswith("header:"):
        raise ValueError("unsupported routing-rule field")
    with _database(settings, args.db) as database:
        rule_id = database.add_rule(rule)
    _json({"rule_id": rule_id, "status": "created"})
    return 0


def command_rule_list(args: argparse.Namespace, settings: Settings) -> int:
    with _database(settings, args.db) as database:
        _json(database.list_rules())
    return 0


def command_feedback(args: argparse.Namespace, settings: Settings) -> int:
    attention = AttentionPolicy(args.attention)
    cleanup = CleanupAction(args.cleanup)
    with _database(settings, args.db) as database:
        message = database.get_message(args.message_id)
        if message is None:
            raise ValueError(f"message {args.message_id} does not exist")
        feedback_id = database.add_feedback(
            message_id=args.message_id,
            correct_destination=args.destination,
            correct_attention=attention,
            correct_cleanup=cleanup,
            note=args.note,
        )
        rule_id: int | None = None
        if args.learn_from:
            if args.learn_from == "sender_email":
                raw_value = str(message["sender_email"])
            elif args.learn_from == "sender_domain":
                raw_value = str(message["sender_email"]).rpartition("@")[2]
            elif args.learn_from == "subject":
                raw_value = str(message["subject"])
            else:
                raise ValueError("unsupported learning field")
            if not raw_value:
                raise ValueError(f"message has no value for {args.learn_from}")
            rule = RoutingRule(
                name=args.rule_name or f"feedback-{args.message_id}-{args.learn_from}",
                field=args.learn_from,
                pattern=f"^{re.escape(raw_value)}$",
                destination=args.destination,
                attention=attention,
                cleanup=cleanup,
                priority=args.priority,
            )
            rule_id = database.add_rule(rule)
    _json({"feedback_id": feedback_id, "learned_rule_id": rule_id})
    return 0


def command_thread(args: argparse.Namespace, settings: Settings) -> int:
    with _database(settings, args.db) as database:
        message = database.get_message(args.message_id)
        if message is None:
            raise ValueError(f"message {args.message_id} does not exist")
        _json(database.thread_history(str(message["thread_key"]), limit=args.limit))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mail-agent",
        description="Local-first Proton Mail triage agent POC",
    )
    parser.add_argument("--db", help="override the SQLite database path")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="initialize the SQLite database")
    init_parser.set_defaults(handler=command_init)

    configure_parser = subparsers.add_parser(
        "configure", help="securely create a local .env from Bridge credentials"
    )
    configure_parser.add_argument("--path", default=".env")
    configure_parser.add_argument("--force", action="store_true")
    configure_parser.set_defaults(handler=command_configure)

    demo_parser = subparsers.add_parser("demo", help="classify synthetic mail safely")
    demo_parser.add_argument("--classifier", choices=("heuristic", "ollama"), default="heuristic")
    demo_parser.set_defaults(handler=command_demo)

    evaluate_parser = subparsers.add_parser(
        "evaluate", help="score a classifier against synthetic boundary cases"
    )
    evaluate_parser.add_argument(
        "--classifier", choices=("heuristic", "ollama"), default="heuristic"
    )
    evaluate_parser.add_argument(
        "--case",
        action="append",
        help="run only this named case; may be supplied more than once",
    )
    evaluate_parser.set_defaults(handler=command_evaluate)

    doctor_parser = subparsers.add_parser(
        "doctor", help="check local dependencies without logging in"
    )
    doctor_parser.set_defaults(handler=command_doctor)

    mailboxes_parser = subparsers.add_parser("mailboxes", help="list Bridge mailboxes")
    mailboxes_parser.set_defaults(handler=command_list_mailboxes)

    ui_parser = subparsers.add_parser("ui", help="open the local review and teaching UI")
    ui_parser.add_argument("--port", type=_positive_int, default=8765)
    ui_parser.add_argument(
        "--no-open",
        action="store_true",
        help="start the local UI without opening the browser",
    )
    ui_parser.set_defaults(handler=command_ui)

    scan_parser = subparsers.add_parser("scan", help="classify unseen Bridge mail")
    scan_parser.add_argument("--limit", type=_positive_int, default=25)
    scan_parser.add_argument("--classifier", choices=("heuristic", "ollama"))
    scan_parser.add_argument("--reprocess", action="store_true")
    scan_parser.add_argument(
        "--execute",
        action="store_true",
        help="request allowlisted mailbox moves (also requires DRY_RUN=false)",
    )
    scan_parser.set_defaults(handler=command_scan)

    decisions_parser = subparsers.add_parser("decisions", help="show the audit trail")
    decisions_parser.add_argument("--limit", type=_positive_int, default=50)
    decisions_parser.set_defaults(handler=command_decisions)

    rule_parser = subparsers.add_parser("rule", help="manage deterministic routing rules")
    rule_subparsers = rule_parser.add_subparsers(dest="rule_command", required=True)
    rule_add = rule_subparsers.add_parser("add")
    rule_add.add_argument("--name", required=True)
    rule_add.add_argument(
        "--field",
        required=True,
        help="sender_email, sender_domain, subject, body, or header:<name>",
    )
    rule_add.add_argument("--pattern", required=True, help="case-insensitive regular expression")
    rule_add.add_argument("--destination", required=True)
    rule_add.add_argument(
        "--attention",
        required=True,
        choices=tuple(policy.value for policy in AttentionPolicy),
    )
    rule_add.add_argument(
        "--cleanup",
        default=CleanupAction.KEEP.value,
        choices=tuple(action.value for action in CleanupAction),
    )
    rule_add.add_argument("--priority", type=int, default=100)
    rule_add.set_defaults(handler=command_rule_add)
    rule_list = rule_subparsers.add_parser("list")
    rule_list.set_defaults(handler=command_rule_list)

    feedback_parser = subparsers.add_parser(
        "feedback", help="correct and optionally teach a decision"
    )
    feedback_parser.add_argument("message_id", type=int)
    feedback_parser.add_argument("--destination", required=True)
    feedback_parser.add_argument(
        "--attention",
        required=True,
        choices=tuple(policy.value for policy in AttentionPolicy),
    )
    feedback_parser.add_argument(
        "--cleanup",
        default=CleanupAction.KEEP.value,
        choices=tuple(action.value for action in CleanupAction),
    )
    feedback_parser.add_argument("--note", default="")
    feedback_parser.add_argument(
        "--learn-from", choices=("sender_email", "sender_domain", "subject")
    )
    feedback_parser.add_argument("--rule-name")
    feedback_parser.add_argument("--priority", type=int, default=100)
    feedback_parser.set_defaults(handler=command_feedback)

    thread_parser = subparsers.add_parser(
        "thread", help="show locally grouped conversation history"
    )
    thread_parser.add_argument("message_id", type=int)
    thread_parser.add_argument("--limit", type=_positive_int, default=10)
    thread_parser.set_defaults(handler=command_thread)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        return int(args.handler(args, settings))
    except (ValueError, RuntimeError, OSError, re.error, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
