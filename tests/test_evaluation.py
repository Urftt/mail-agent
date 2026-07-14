from __future__ import annotations

import unittest

from mail_agent.classifier import HeuristicClassifier
from mail_agent.evaluation import evaluate_classifier, evaluation_cases


class EvaluationTests(unittest.TestCase):
    def test_case_names_are_unique(self) -> None:
        names = [case.name for case in evaluation_cases()]

        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(names), 8)

    def test_heuristic_baseline_is_repeatable_and_reports_metrics(self) -> None:
        report = evaluate_classifier(HeuristicClassifier())

        self.assertEqual(report["summary"]["cases"], len(evaluation_cases()))
        self.assertGreaterEqual(report["summary"]["outcome_accuracy"], 0.75)
        self.assertGreaterEqual(report["summary"]["attention_accuracy"], 0.85)
        self.assertEqual(report["summary"]["fallback_count"], 0)
        self.assertEqual(len(report["results"]), len(evaluation_cases()))

    def test_named_case_filter(self) -> None:
        report = evaluate_classifier(
            HeuristicClassifier(), case_names={"seller-support-same-domain"}
        )

        self.assertEqual(report["summary"]["cases"], 1)
        self.assertEqual(report["results"][0]["case"], "seller-support-same-domain")

    def test_unknown_case_filter_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "no evaluation cases"):
            evaluate_classifier(HeuristicClassifier(), case_names={"missing"})


if __name__ == "__main__":
    unittest.main()
