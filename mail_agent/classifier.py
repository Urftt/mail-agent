from __future__ import annotations

from dataclasses import replace
from typing import Protocol

from mail_agent.models import CATEGORY_DESTINATIONS, Category, Classification, MailMessage
from mail_agent.rules import RoutingRule, RuleEngine


class Classifier(Protocol):
    def classify(self, message: MailMessage) -> Classification: ...


def _contains_any(text: str, terms: tuple[str, ...]) -> list[str]:
    lowered = text.casefold()
    return [term for term in terms if term in lowered]


class HeuristicClassifier:
    """Conservative baseline and fallback classifier.

    It is intentionally biased toward Inbox/review destinations. Its purpose is
    to provide deterministic behavior and a safety fallback, not to be clever.
    """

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
        combined = f"{message.subject}\n{message.body_text[:8000]}"
        auth_results = message.headers.get("authentication-results", "").casefold()
        has_list_header = bool(message.list_unsubscribe or message.headers.get("list-id"))
        spam = _contains_any(combined, self.SPAM_TERMS)
        suspicious = _contains_any(combined, self.SUSPICIOUS_TERMS)
        agent_instructions = _contains_any(combined, self.AGENT_INSTRUCTION_TERMS)
        support = _contains_any(combined, self.SUPPORT_TERMS)
        transactional = _contains_any(combined, self.TRANSACTIONAL_TERMS)
        newsletter = _contains_any(combined, self.NEWSLETTER_TERMS)
        marketing = _contains_any(combined, self.MARKETING_TERMS)
        important = _contains_any(combined, self.IMPORTANT_TERMS)
        auth_failed = any(
            result in auth_results
            for result in ("dmarc=fail", "spf=fail", "dkim=fail")
        )

        if spam:
            category, confidence, rationale, signals = (
                Category.SPAM,
                0.90,
                "Matched strong unsolicited-spam language.",
                tuple(f"spam:{term}" for term in spam),
            )
        elif suspicious or agent_instructions or (auth_failed and important):
            suspicious_signals = [f"suspicious:{term}" for term in suspicious]
            suspicious_signals.extend(
                f"agent-instruction:{term}" for term in agent_instructions
            )
            if auth_failed:
                suspicious_signals.append("auth:failed")
            category, confidence, rationale, signals = (
                Category.SUSPICIOUS,
                0.88,
                "Contains credential/payment pressure, agent-directed instructions, "
                "or failed authentication signals.",
                tuple(suspicious_signals),
            )
        elif support:
            category, confidence, rationale, signals = (
                Category.SUPPORT,
                0.80,
                "Looks like an ongoing customer-support conversation.",
                tuple(f"support:{term}" for term in support),
            )
        elif transactional:
            category, confidence, rationale, signals = (
                Category.TRANSACTIONAL,
                0.82,
                "Looks like an order, payment, account, or delivery transaction.",
                tuple(f"transaction:{term}" for term in transactional),
            )
        elif has_list_header and newsletter:
            category, confidence, rationale, signals = (
                Category.NEWSLETTER,
                0.88,
                "List headers and editorial cadence indicate a newsletter.",
                ("header:list", *(f"newsletter:{term}" for term in newsletter)),
            )
        elif has_list_header or marketing:
            marketing_signals = [f"marketing:{term}" for term in marketing]
            if has_list_header:
                marketing_signals.insert(0, "header:list")
            category, confidence, rationale, signals = (
                Category.MARKETING,
                0.78 if has_list_header else 0.72,
                "Bulk-list or promotional signals indicate marketing.",
                tuple(marketing_signals),
            )
        elif important:
            category, confidence, rationale, signals = (
                Category.IMPORTANT,
                0.79,
                "Contains time-sensitive or account-impacting language.",
                tuple(f"important:{term}" for term in important),
            )
        elif not any(token in message.sender_email for token in self.AUTOMATED_SENDERS):
            category, confidence, rationale, signals = (
                Category.PERSONAL,
                0.56,
                "No bulk or automated signals; conservatively kept as personal mail.",
                ("sender:human-looking",),
            )
        else:
            category, confidence, rationale, signals = (
                Category.UNKNOWN,
                0.40,
                "Insufficient evidence for a safe classification.",
                (),
            )

        base = Classification(
            category=category,
            confidence=confidence,
            rationale=rationale,
            destination=CATEGORY_DESTINATIONS[category],
            important=bool(important) or category in {Category.IMPORTANT, Category.SUSPICIOUS},
            signals=signals,
            source="heuristic",
        )
        return self.rule_engine.apply(message, base)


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


class CategoryRouteClassifier:
    """Apply owner category-to-folder memory without overriding precise rules."""

    def __init__(
        self,
        classifier: Classifier,
        routes: dict[Category, str],
    ) -> None:
        self.classifier = classifier
        self.routes = dict(routes)

    def classify(self, message: MailMessage) -> Classification:
        result = self.classifier.classify(message)
        destination = self.routes.get(result.category)
        if not destination or destination == result.destination or result.source == "user-rule":
            return result
        return replace(
            result,
            destination=destination,
            signals=(*result.signals, f"category-route:{result.category.value}"),
            source=f"{result.source}+category-route",
        )


class GuardedHybridClassifier:
    """Use a model for semantics while retaining deterministic safety authority.

    User rules are applied last so they override both model and heuristic output.
    Model confidence is capped when it disagrees with the deterministic baseline,
    preventing a disagreement from crossing the execution threshold by itself.
    """

    ALWAYS_IMPORTANT = {Category.IMPORTANT, Category.SUSPICIOUS}
    NEVER_IMPORTANT = {Category.MARKETING, Category.NEWSLETTER, Category.SPAM}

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

    def _guard_importance(
        self,
        model_result: Classification,
        baseline_result: Classification,
    ) -> bool:
        if baseline_result.important or model_result.category in self.ALWAYS_IMPORTANT:
            return True
        if model_result.category in self.NEVER_IMPORTANT:
            return False
        return False

    def _importance_confidence(
        self,
        model_result: Classification,
        baseline_result: Classification,
    ) -> float:
        if baseline_result.important:
            return baseline_result.notification_confidence
        if model_result.category in self.ALWAYS_IMPORTANT:
            return model_result.notification_confidence
        return baseline_result.notification_confidence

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
                signals=(
                    *baseline_result.signals,
                    f"model-fallback:{type(exc).__name__}",
                ),
                source=f"{baseline_result.source}-fallback",
            )
        else:
            agreed = model_result.category is baseline_result.category
            confidence = (
                model_result.confidence
                if agreed
                else min(model_result.confidence, 0.74)
            )
            guarded = replace(
                model_result,
                confidence=confidence,
                important=self._guard_importance(model_result, baseline_result),
                importance_confidence=self._importance_confidence(
                    model_result, baseline_result
                ),
                signals=(
                    *model_result.signals,
                    *(f"baseline:{signal}" for signal in baseline_result.signals),
                    f"baseline-category:{baseline_result.category.value}",
                    f"model-important:{str(model_result.important).lower()}",
                    "baseline-agreement" if agreed else "baseline-disagreement",
                ),
                source="ollama+guards",
            )
        return self.rule_engine.apply(message, guarded)
