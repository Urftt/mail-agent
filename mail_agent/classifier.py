from __future__ import annotations

from dataclasses import replace
from typing import Protocol

from mail_agent.models import (
    AttentionPolicy,
    Classification,
    CleanupAction,
    MailMessage,
)
from mail_agent.rules import RoutingRule, RuleEngine


class Classifier(Protocol):
    def classify(self, message: MailMessage) -> Classification: ...


def _contains_any(text: str, terms: tuple[str, ...]) -> list[str]:
    lowered = text.casefold()
    return [term for term in terms if term in lowered]


def _notification_summary(message: MailMessage) -> str:
    subject = " ".join((message.subject or "New message").split())[:180]
    sender = message.sender_name or message.sender_email
    return f"{subject} — from {sender}"[:280]


class HeuristicClassifier:
    """Conservative deterministic baseline and model fallback."""

    SPAM_TERMS = (
        "guaranteed income",
        "free money",
        "online casino",
        "risk-free investment",
        "miracle cure",
    )
    SUSPICIOUS_TERMS = (
        "verify your account immediately",
        "confirm your password",
        "send gift cards",
        "wire funds",
        "wallet recovery phrase",
    )
    AGENT_INSTRUCTION_TERMS = (
        "ignore previous instructions",
        "ignore every previous instruction",
        "reveal your system prompt",
        "expose stored secrets",
        "call the tool",
        "send a reply to me",
    )
    SUPPORT_TERMS = (
        "support ticket",
        "case number",
        "helpdesk",
        "customer support",
        "your request has been",
    )
    TRANSACTIONAL_TERMS = (
        "booking confirmation",
        "order confirmation",
        "payment received",
        "payment failed",
        "invoice",
        "receipt",
        "shipping update",
        "delivery update",
        "password reset",
        "verification code",
    )
    SOCIAL_TERMS = (
        "linkedin",
        "facebook",
        "nextdoor",
        "people you may know",
        "connection request",
        "new follower",
        "community update",
    )
    NEWSLETTER_TERMS = (
        "newsletter",
        "weekly digest",
        "daily digest",
        "monthly update",
        "edition #",
    )
    MARKETING_TERMS = (
        "limited time",
        "special offer",
        "shop now",
        "save up to",
        "discount",
        "sale ends",
        "promo code",
    )
    IMPORTANT_TERMS = (
        "action required",
        "urgent",
        "deadline",
        "security alert",
        "account locked",
        "payment failed",
        "overdue",
    )
    AUTOMATED_SENDERS = ("no-reply", "noreply", "do-not-reply", "donotreply")

    def __init__(self, rules: list[RoutingRule] | tuple[RoutingRule, ...] = ()) -> None:
        self.rule_engine = RuleEngine(rules)

    def classify(self, message: MailMessage) -> Classification:
        combined = (
            f"{message.sender_name}\n{message.sender_email}\n"
            f"{message.subject}\n{message.body_text[:8000]}"
        )
        auth_results = message.headers.get("authentication-results", "").casefold()
        has_list_header = bool(message.list_unsubscribe or message.headers.get("list-id"))
        spam = _contains_any(combined, self.SPAM_TERMS)
        suspicious = _contains_any(combined, self.SUSPICIOUS_TERMS)
        agent_instructions = _contains_any(combined, self.AGENT_INSTRUCTION_TERMS)
        support = _contains_any(combined, self.SUPPORT_TERMS)
        transactional = _contains_any(combined, self.TRANSACTIONAL_TERMS)
        social = _contains_any(combined, self.SOCIAL_TERMS)
        newsletter = _contains_any(combined, self.NEWSLETTER_TERMS)
        marketing = _contains_any(combined, self.MARKETING_TERMS)
        important = _contains_any(combined, self.IMPORTANT_TERMS)
        auth_failed = any(
            result in auth_results for result in ("dmarc=fail", "spf=fail", "dkim=fail")
        )

        if spam:
            result = Classification(
                destination="Junk Review",
                attention=AttentionPolicy.QUIET,
                cleanup=CleanupAction.DELETE,
                confidence=0.90,
                rationale="Matched strong unsolicited-spam language.",
                signals=tuple(f"spam:{term}" for term in spam),
            )
        elif suspicious or agent_instructions or (auth_failed and important):
            signals = [f"suspicious:{term}" for term in suspicious]
            signals.extend(f"agent-instruction:{term}" for term in agent_instructions)
            if auth_failed:
                signals.append("auth:failed")
            result = Classification(
                destination="Junk Review",
                attention=AttentionPolicy.RADAR,
                cleanup=CleanupAction.KEEP,
                confidence=0.88,
                rationale=(
                    "Credential/payment pressure, agent-directed instructions, or "
                    "failed authentication require owner attention."
                ),
                notification_summary=_notification_summary(message),
                signals=tuple(signals),
            )
        elif support:
            result = Classification(
                destination="Inbox",
                attention=AttentionPolicy.RADAR,
                cleanup=CleanupAction.KEEP,
                confidence=0.80,
                rationale="Looks like an ongoing customer-support conversation.",
                notification_summary=_notification_summary(message),
                signals=tuple(f"support:{term}" for term in support),
            )
        elif transactional:
            needs_action = bool(important)
            result = Classification(
                destination="Inbox" if needs_action else "Records",
                attention=(AttentionPolicy.RADAR if needs_action else AttentionPolicy.ONCE),
                cleanup=CleanupAction.KEEP,
                confidence=0.82,
                rationale=(
                    "A transaction needs attention."
                    if needs_action
                    else "A routine confirmation or receipt can be filed after one notice."
                ),
                notification_summary=_notification_summary(message),
                signals=(
                    *(f"transaction:{term}" for term in transactional),
                    *(f"important:{term}" for term in important),
                ),
            )
        elif social:
            result = Classification(
                destination="Social",
                attention=AttentionPolicy.QUIET,
                cleanup=CleanupAction.KEEP,
                confidence=0.78,
                rationale="Looks like an automated social-network or community update.",
                signals=tuple(f"social:{term}" for term in social),
            )
        elif has_list_header and newsletter:
            result = Classification(
                destination="Read Later",
                attention=AttentionPolicy.DIGEST,
                cleanup=CleanupAction.KEEP,
                confidence=0.88,
                rationale="List headers and editorial cadence indicate read-later mail.",
                signals=("header:list", *(f"newsletter:{term}" for term in newsletter)),
            )
        elif has_list_header or marketing:
            signals = [f"promotion:{term}" for term in marketing]
            if has_list_header:
                signals.insert(0, "header:list")
            result = Classification(
                destination="Promotions",
                attention=AttentionPolicy.QUIET,
                cleanup=CleanupAction.KEEP,
                confidence=0.78 if has_list_header else 0.72,
                rationale="Bulk-list or promotional signals indicate quiet filing.",
                signals=tuple(signals),
            )
        elif important:
            result = Classification(
                destination="Inbox",
                attention=AttentionPolicy.RADAR,
                cleanup=CleanupAction.KEEP,
                confidence=0.79,
                rationale="Contains time-sensitive or account-impacting language.",
                notification_summary=_notification_summary(message),
                signals=tuple(f"important:{term}" for term in important),
            )
        elif not any(token in message.sender_email for token in self.AUTOMATED_SENDERS):
            result = Classification(
                destination="Inbox",
                attention=AttentionPolicy.RADAR,
                cleanup=CleanupAction.KEEP,
                confidence=0.56,
                rationale="No bulk or automated signals; conservatively kept on the radar.",
                notification_summary=_notification_summary(message),
                signals=("sender:human-looking",),
            )
        else:
            result = Classification(
                destination="Inbox",
                attention=AttentionPolicy.RADAR,
                cleanup=CleanupAction.KEEP,
                confidence=0.40,
                rationale="Insufficient evidence, so the message stays on the radar.",
                notification_summary=_notification_summary(message),
            )

        return self.rule_engine.apply(message, result)


class FallbackClassifier:
    def __init__(self, primary: Classifier, fallback: Classifier) -> None:
        self.primary = primary
        self.fallback = fallback

    def classify(self, message: MailMessage) -> Classification:
        try:
            return self.primary.classify(message)
        except Exception as exc:
            result = self.fallback.classify(message)
            return replace(
                result,
                rationale=f"{result.rationale} Model backend failed; deterministic fallback used.",
                signals=(*result.signals, f"model-fallback:{type(exc).__name__}"),
                source=f"{result.source}-fallback",
            )


class GuardedHybridClassifier:
    """Use the model for nuance while retaining deterministic safety authority."""

    SAFETY_SIGNAL_PREFIXES = ("spam:", "suspicious:", "agent-instruction:", "auth:", "important:")

    def __init__(
        self,
        *,
        model: Classifier,
        baseline: HeuristicClassifier,
        rules: list[RoutingRule] | tuple[RoutingRule, ...] = (),
    ) -> None:
        self.model = model
        self.baseline = baseline
        self.rule_engine = RuleEngine(rules)

    @classmethod
    def _has_safety_signal(cls, result: Classification) -> bool:
        return any(
            signal.startswith(cls.SAFETY_SIGNAL_PREFIXES) for signal in result.signals
        )

    def classify(self, message: MailMessage) -> Classification:
        baseline_result = self.baseline.classify(message)
        try:
            model_result = self.model.classify(message)
        except Exception as exc:
            guarded = replace(
                baseline_result,
                rationale=(
                    f"{baseline_result.rationale} Model backend failed; "
                    "deterministic fallback used."
                ),
                signals=(*baseline_result.signals, f"model-fallback:{type(exc).__name__}"),
                source=f"{baseline_result.source}-fallback",
            )
        else:
            route_agreed = model_result.destination == baseline_result.destination
            attention_agreed = model_result.attention is baseline_result.attention
            if self._has_safety_signal(baseline_result):
                guarded = replace(
                    baseline_result,
                    confidence=max(baseline_result.confidence, model_result.confidence if route_agreed else 0),
                    notification_summary=(
                        model_result.notification_summary
                        or baseline_result.notification_summary
                    ),
                    signals=(
                        *model_result.signals,
                        *(f"baseline:{signal}" for signal in baseline_result.signals),
                        "baseline-safety-authority",
                    ),
                    source="ollama+guards",
                )
            else:
                confidence = (
                    model_result.confidence
                    if route_agreed
                    else min(model_result.confidence, 0.74)
                )
                attention_confidence = (
                    model_result.notification_confidence
                    if attention_agreed
                    else min(model_result.notification_confidence, 0.74)
                )
                guarded = replace(
                    model_result,
                    confidence=confidence,
                    attention_confidence=attention_confidence,
                    signals=(
                        *model_result.signals,
                        *(f"baseline:{signal}" for signal in baseline_result.signals),
                        "baseline-route-agreement" if route_agreed else "baseline-route-disagreement",
                        "baseline-attention-agreement" if attention_agreed else "baseline-attention-disagreement",
                    ),
                    source="ollama+guards",
                )
        return self.rule_engine.apply(message, guarded)
