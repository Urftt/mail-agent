from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from mail_agent.bridge import ProtonBridgeClient
from mail_agent.classifier import (
    CategoryRouteClassifier,
    GuardedHybridClassifier,
    HeuristicClassifier,
)
from mail_agent.config import Settings
from mail_agent.db import Database
from mail_agent.lock import ScanLock
from mail_agent.models import MailMessage, ProcessResult
from mail_agent.notifications import build_notifier
from mail_agent.ollama import OllamaClassifier
from mail_agent.policy import DecisionPolicy, PolicyConfig
from mail_agent.service import MailTriageService


@dataclass(frozen=True, slots=True)
class ScannedMessage:
    message: MailMessage
    result: ProcessResult


def build_classifier(
    settings: Settings,
    database: Database,
    override: str | None = None,
):
    rules = database.load_rules()
    category_routes = database.load_category_routes()
    name = override or settings.classifier
    if name == "heuristic":
        classifier = HeuristicClassifier(rules)
    elif name == "ollama":
        classifier = GuardedHybridClassifier(
            model=OllamaClassifier(
                base_url=settings.ollama_url,
                model=settings.ollama_model,
                timeout_seconds=settings.ollama_timeout_seconds,
            ),
            baseline=HeuristicClassifier(),
            rules=rules,
        )
    else:
        raise ValueError(f"unsupported classifier: {name}")
    return CategoryRouteClassifier(classifier, category_routes)


def build_policy(settings: Settings, *, execute_requested: bool) -> DecisionPolicy:
    if execute_requested and settings.dry_run:
        raise ValueError(
            "Execution requires both --execute and MAIL_AGENT_DRY_RUN=false. "
            "This two-step gate prevents accidental mailbox mutations."
        )
    return DecisionPolicy(
        PolicyConfig(
            dry_run=not execute_requested,
            allowed_destinations=settings.allowed_destinations,
            important_threshold=settings.important_threshold,
            route_threshold=settings.route_threshold,
            trash_spam=settings.trash_spam,
            trash_destination=settings.trash_destination,
        )
    )


def build_bridge(settings: Settings) -> ProtonBridgeClient:
    username, password = settings.require_imap_credentials()
    return ProtonBridgeClient(
        host=settings.imap_host,
        port=settings.imap_port,
        username=username,
        password=password,
        mailbox=settings.imap_mailbox,
        security=settings.imap_security,
        verify_tls=settings.imap_verify_tls,
        fetch_byte_limit=settings.max_message_bytes,
    )


def scan_mail(
    settings: Settings,
    *,
    database_path: str | None = None,
    limit: int = 25,
    classifier_override: str | None = None,
    reprocess: bool = False,
    execute_requested: bool = False,
    progress_callback: Callable[[int, int], None] | None = None,
) -> list[ScannedMessage]:
    if not 1 <= limit <= 250:
        raise ValueError("scan limit must be between 1 and 250")

    policy = build_policy(settings, execute_requested=execute_requested)
    selected_database_path = database_path or settings.db_path
    lock_path = f"{Path(selected_database_path).expanduser()}.scan.lock"
    scanned: list[ScannedMessage] = []

    with ScanLock(lock_path), Database(selected_database_path) as database:
        classifier = build_classifier(settings, database, classifier_override)
        notifier = build_notifier(
            mode=settings.notification_mode,
            ntfy_url=settings.ntfy_url,
            telegram_bot_token=settings.telegram_bot_token,
            telegram_chat_id=settings.telegram_chat_id,
        )
        service = MailTriageService(
            database=database,
            classifier=classifier,
            policy=policy,
            notifier=notifier,
        )
        with build_bridge(settings) as bridge:
            unseen_uids = bridge.unseen_uids()
            if reprocess:
                selected_uids = unseen_uids[:limit]
            else:
                selected_uids = [
                    uid
                    for uid in unseen_uids
                    if not database.has_uid(
                        mailbox=settings.imap_mailbox,
                        external_uid=uid,
                    )
                ][:limit]
            total = len(selected_uids)
            if progress_callback is not None:
                progress_callback(0, total)
            for processed, message in enumerate(
                bridge.fetch_messages(selected_uids), start=1
            ):
                result = service.process(
                    message,
                    mover=bridge if execute_requested else None,
                )
                scanned.append(ScannedMessage(message=message, result=result))
                if progress_callback is not None:
                    progress_callback(processed, total)

    return scanned
