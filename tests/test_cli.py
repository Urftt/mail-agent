from __future__ import annotations

import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

from mail_agent.cli import main
from mail_agent.classifier import HeuristicClassifier
from mail_agent.db import Database
from mail_agent.parser import parse_message


class CLITests(unittest.TestCase):
    def test_demo_runs_without_network_or_persistent_database(self) -> None:
        stdout = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stdout(stdout):
            exit_code = main(["demo"])

        output = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(len(output), 3)
        self.assertEqual(output[0]["destination"], "Promotions")
        self.assertEqual(output[0]["attention"], "quiet")
        self.assertTrue(all(item["route_status"] in {"simulated", "skipped"} for item in output))

    def test_execute_requires_second_environment_gate(self) -> None:
        stderr = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stderr(stderr):
            exit_code = main(["scan", "--execute"])

        self.assertEqual(exit_code, 2)
        self.assertIn("requires both --execute", stderr.getvalue())

    def test_configure_writes_owner_only_env_without_echoing_secret(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            stdout = io.StringIO()
            with (
                patch.dict(os.environ, {}, clear=True),
                patch("mail_agent.cli.input", return_value="bridge-user"),
                patch("mail_agent.cli.getpass.getpass", return_value="secret$with#chars"),
                redirect_stdout(stdout),
            ):
                exit_code = main(["configure", "--path", str(env_path)])

            content = env_path.read_text(encoding="utf-8")
            mode = stat.S_IMODE(env_path.stat().st_mode)

        self.assertEqual(exit_code, 0)
        self.assertEqual(mode, 0o600)
        self.assertIn('MAIL_AGENT_IMAP_PASSWORD="secret$with#chars"', content)
        self.assertNotIn("secret$with#chars", stdout.getvalue())

    def test_rule_commands_persist_to_selected_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            with patch.dict(os.environ, {}, clear=True), redirect_stdout(io.StringIO()):
                add_code = main(
                    [
                        "--db",
                        db_path,
                        "rule",
                        "add",
                        "--name",
                        "seller-news",
                        "--field",
                        "sender_domain",
                        "--pattern",
                        r"^seller\.example$",
                        "--destination",
                        "Promotions",
                        "--attention",
                        "quiet",
                    ]
                )
            stdout = io.StringIO()
            with patch.dict(os.environ, {}, clear=True), redirect_stdout(stdout):
                list_code = main(["--db", db_path, "rule", "list"])

        rules = json.loads(stdout.getvalue())
        self.assertEqual(add_code, 0)
        self.assertEqual(list_code, 0)
        self.assertEqual(rules[0]["name"], "seller-news")

    def test_invalid_rule_regex_is_reported_without_traceback(self) -> None:
        stderr = io.StringIO()
        with patch.dict(os.environ, {}, clear=True), redirect_stderr(stderr):
            exit_code = main(
                [
                    "rule",
                    "add",
                    "--name",
                    "bad",
                    "--field",
                    "subject",
                    "--pattern",
                    "(",
                    "--destination",
                    "Inbox",
                    "--attention",
                    "radar",
                ]
            )

        self.assertEqual(exit_code, 2)
        self.assertIn("error:", stderr.getvalue())
        self.assertNotIn("Traceback", stderr.getvalue())

    def test_scan_skips_processed_unseen_uids_before_applying_limit(self) -> None:
        class FakeBridge:
            fetched_uids: list[str] = []

            def __enter__(self) -> "FakeBridge":
                return self

            def __exit__(self, *args: object) -> None:
                return None

            def unseen_uids(self) -> list[str]:
                return ["1", "2"]

            def fetch_messages(self, uids: list[str]) -> list[object]:
                self.fetched_uids = list(uids)
                if not uids:
                    return []
                message = EmailMessage()
                message["From"] = "New Sender <new@example.test>"
                message["To"] = "owner@example.test"
                message["Subject"] = "A newly arrived message"
                message["Message-ID"] = "<new-2@example.test>"
                message.set_content("Hello from a message that has not been processed yet.")
                return [parse_message(message.as_bytes(), uid="2")]

        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            old_message = EmailMessage()
            old_message["From"] = "Old Sender <old@example.test>"
            old_message["To"] = "owner@example.test"
            old_message["Subject"] = "Already handled"
            old_message["Message-ID"] = "<old-1@example.test>"
            old_message.set_content("This unseen message has already been triaged.")
            parsed_old = parse_message(old_message.as_bytes(), uid="1")
            with Database(db_path) as database:
                database.save_message(
                    parsed_old, HeuristicClassifier().classify(parsed_old)
                )

            fake_bridge = FakeBridge()
            stdout = io.StringIO()
            with (
                patch.dict(
                    os.environ,
                    {
                        "MAIL_AGENT_CLASSIFIER": "heuristic",
                        "MAIL_AGENT_DRY_RUN": "true",
                        "MAIL_AGENT_IMAP_MAILBOX": "INBOX",
                        "MAIL_AGENT_NOTIFICATION_MODE": "none",
                    },
                    clear=True,
                ),
                patch("mail_agent.operations.build_bridge", return_value=fake_bridge),
                redirect_stdout(stdout),
            ):
                exit_code = main(
                    ["--db", db_path, "scan", "--limit", "1", "--classifier", "heuristic"]
                )

        output = json.loads(stdout.getvalue())
        self.assertEqual(exit_code, 0)
        self.assertEqual(fake_bridge.fetched_uids, ["2"])
        self.assertEqual(len(output), 1)
        self.assertEqual(output[0]["sender"], "new@example.test")

    def test_ui_command_starts_loopback_application_without_opening_browser(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            with (
                patch.dict(os.environ, {}, clear=True),
                patch("mail_agent.web.run_web_ui", return_value=0) as run_web_ui,
            ):
                exit_code = main(
                    ["--db", db_path, "ui", "--port", "9876", "--no-open"]
                )

        self.assertEqual(exit_code, 0)
        run_web_ui.assert_called_once()
        call = run_web_ui.call_args.kwargs
        self.assertEqual(call["database_path"], db_path)
        self.assertEqual(call["port"], 9876)
        self.assertFalse(call["open_browser"])


if __name__ == "__main__":
    unittest.main()
