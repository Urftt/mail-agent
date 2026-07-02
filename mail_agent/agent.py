"""The triage loop: fetch new mail, classify (corrections first, LLM second),
run policy, act within the current autonomy tier, remember everything."""

from __future__ import annotations

from dataclasses import dataclass, field

from .classifier import classify
from .config import Config
from .llm import OllamaClient
from .mailbox import Mailbox
from .memory import Memory
from .models import Classification, EmailMessage, ProposedAction
from .notify import Notifier
from .policy import decide


@dataclass
class RunReport:
    processed: int = 0
    by_category: dict[str, int] = field(default_factory=dict)
    queued: int = 0
    notified: int = 0
    labeled: int = 0


class TriageAgent:
    def __init__(
        self,
        cfg: Config,
        memory: Memory,
        llm: OllamaClient,
        notifier: Notifier,
        live_labels: bool = False,
    ):
        self.cfg = cfg
        self.memory = memory
        self.llm = llm
        self.notifier = notifier
        self.live_labels = live_labels

    def run(self, folder: str = "INBOX", recent: int | None = None) -> RunReport:
        report = RunReport()
        with Mailbox(self.cfg) as box:
            after_uid = self.memory.last_uid(folder)
            messages = box.fetch_new(folder, after_uid=after_uid, recent=recent)
            if not messages:
                print(f"No new mail in {folder} (last seen UID {after_uid}).")
                return report
            mode = "LIVE labels" if self.live_labels else "dry-run"
            print(f"Triaging {len(messages)} message(s) from {folder} [{mode}]…")
            for i, msg in enumerate(messages, 1):
                cls = self._classify(msg)
                actions = decide(msg, cls, self.memory.sender_stats(msg.sender))
                self._execute(box, msg, cls, actions, report)
                self.memory.record_sighting(msg.sender, cls.category)
                self.memory.log_decision(msg, cls, [a.kind for a in actions])
                # Persist progress per message so an interrupted run never
                # re-triages (or worse, re-queues) what it already handled.
                if recent is None:
                    self.memory.set_last_uid(folder, msg.uid)
                report.processed += 1
                report.by_category[cls.category.value] = (
                    report.by_category.get(cls.category.value, 0) + 1
                )
                flag = "❗" if cls.urgent else "  "
                summary = ", ".join(a.describe() for a in actions)
                print(
                    f"[{i}/{len(messages)}]{flag}{cls.category.value:<14} "
                    f"({cls.confidence:.2f}, {cls.source}) {msg.sender:<40.40} "
                    f"{msg.subject:<50.50} → {summary}"
                )
            if recent is not None:
                # Backfill runs still advance the high-water mark.
                top = max(m.uid for m in messages)
                if top > self.memory.last_uid(folder):
                    self.memory.set_last_uid(folder, top)
        return report

    def _classify(self, msg: EmailMessage) -> Classification:
        corrected = self.memory.correction_for(msg.sender)
        if corrected is not None:
            return Classification(
                category=corrected,
                urgent=False,
                confidence=1.0,
                reason="user correction for this sender",
                source="correction",
            )
        return classify(self.llm, msg)

    def _execute(
        self,
        box: Mailbox,
        msg: EmailMessage,
        cls: Classification,
        actions: list[ProposedAction],
        report: RunReport,
    ) -> None:
        for action in actions:
            match action.kind:
                case "label" if self.live_labels:
                    box.apply_label(msg.folder, msg.uid, action.detail["label"])
                    report.labeled += 1
                case "label":
                    pass  # dry-run: decision is logged, mailbox untouched
                case "notify":
                    self.notifier.send(
                        title=f"{cls.category.value}: {msg.subject[:80]}",
                        message=f"From {msg.sender_name or msg.sender}\n{cls.reason}",
                        priority=action.detail.get("priority", "default"),
                    )
                    report.notified += 1
                case "queue_delete" | "queue_unsubscribe":
                    kind = action.kind.removeprefix("queue_")
                    if self.memory.enqueue(kind, msg, action.detail) is not None:
                        report.queued += 1
