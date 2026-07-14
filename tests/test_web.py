from __future__ import annotations

import hashlib
import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from mail_agent.config import Settings
from mail_agent.db import Database
from mail_agent.models import (
    AttentionPolicy,
    Classification,
    CleanupAction,
    MailMessage,
)
from mail_agent.web import WebApplication, create_server


def settings() -> Settings:
    with patch.dict(os.environ, {}, clear=True):
        return Settings.from_env(env_file=Path("/definitely/missing/.env"))


def message(uid: str = "1", *, headers: dict[str, str] | None = None) -> MailMessage:
    return MailMessage(
        uid=uid,
        mailbox="INBOX",
        message_id=f"<{uid}@example.test>",
        thread_key="thread-key",
        sender_email="person@shop.example",
        sender_name="A <Careful> Sender",
        recipients=("owner@example.test",),
        subject="<script>alert('subject')</script>",
        received_at="2026-07-14T08:00:00+00:00",
        body_text="Preview with <b>untrusted markup</b>.",
        body_hash=f"hash-{uid}",
        headers=headers or {"from": "person@shop.example"},
    )


def seed(path: str, *, mail: MailMessage | None = None) -> int:
    classification = Classification(
        destination="Inbox",
        attention=AttentionPolicy.RADAR,
        cleanup=CleanupAction.KEEP,
        confidence=0.72,
        rationale="Looks like direct human mail.",
        notification_summary="A direct message needs attention.",
        source="test",
    )
    with Database(path) as database:
        message_id = database.save_message(mail or message(), classification)
        database.record_decision(
            message_id=message_id,
            action="classify",
            status="completed",
            destination="Inbox",
            reason=classification.rationale,
            metadata={
                "attention": "radar",
                "attention_confidence": 0.72,
                "cleanup": "keep",
                "signals": ["sender:human-looking"],
            },
        )
    return message_id


class WebApplicationTests(unittest.TestCase):
    def test_review_assets_are_content_fingerprinted(self) -> None:
        app = WebApplication(settings=settings(), database_path=":memory:")
        static_directory = Path(__file__).parents[1] / "mail_agent" / "static"

        html = app.review()

        for filename in ("app.css", "app.js"):
            digest = hashlib.sha256(
                (static_directory / filename).read_bytes()
            ).hexdigest()[:12]
            self.assertIn(f'/static/{filename}?v={digest}', html)

    def test_review_html_escapes_untrusted_email_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            seed(db_path)
            app = WebApplication(
                settings=settings(), database_path=db_path, csrf_token="known-token"
            )

            html = app.review({"state": "all"})

        self.assertIn("&lt;script&gt;alert", html)
        self.assertNotIn("<script>alert('subject')</script>", html)
        self.assertIn("&lt;b&gt;untrusted markup&lt;/b&gt;", html)
        self.assertIn('value="known-token"', html)

    def test_accept_marks_message_reviewed_without_changing_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            message_id = seed(db_path)
            app = WebApplication(settings=settings(), database_path=db_path)

            app.accept({"message_id": str(message_id)})
            html = app.message(message_id)
            with Database(db_path) as database:
                reviewed = database.list_messages_for_review(review_state="reviewed")

        self.assertEqual(reviewed[0]["review_status"], "accepted")
        self.assertEqual(reviewed[0]["destination"], "Inbox")
        self.assertEqual(reviewed[0]["attention"], "radar")
        self.assertIn("Owner review · accepted", html)
        self.assertNotIn("Accept outcome", html)

    def test_correction_can_create_exact_domain_lesson(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            message_id = seed(db_path)
            app = WebApplication(settings=settings(), database_path=db_path)

            corrected_id, learned = app.correct(
                {
                    "message_id": str(message_id),
                    "destination": "Inbox",
                    "attention": "radar",
                    "cleanup": "keep",
                    "learn_scope": "sender_domain",
                    "note": "Keep support replies on the radar.",
                }
            )
            with Database(db_path) as database:
                context = database.message_context(message_id)
                rules = database.list_rules()

        self.assertEqual(corrected_id, message_id)
        self.assertTrue(learned)
        self.assertEqual(context["attention"], "radar")
        self.assertEqual(context["feedback"][0]["note"], "Keep support replies on the radar.")
        self.assertEqual(rules[0]["field"], "sender_domain")
        self.assertEqual(rules[0]["pattern"], r"^shop\.example$")

    def test_correction_can_learn_an_exact_list_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            message_id = seed(
                db_path,
                mail=message(
                    headers={
                        "from": "person@shop.example",
                        "list-id": "Shop offers <offers.shop.example>",
                    }
                ),
            )
            app = WebApplication(settings=settings(), database_path=db_path)

            _, learned = app.correct(
                {
                    "message_id": str(message_id),
                    "destination": "Promotions",
                    "attention": "quiet",
                    "cleanup": "unsubscribe",
                    "learn_scope": "list_id",
                    "note": "This mailing list is always promotional.",
                }
            )
            with Database(db_path) as database:
                rules = database.list_rules()

        self.assertTrue(learned)
        self.assertEqual(rules[0]["field"], "header:list-id")
        self.assertEqual(
            rules[0]["pattern"], r"^Shop\ offers\ <offers\.shop\.example>$"
        )
        self.assertEqual(rules[0]["cleanup_action"], "unsubscribe")

    def test_review_uses_one_outcome_without_a_category_field(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            message_id = seed(db_path)
            app = WebApplication(settings=settings(), database_path=db_path)

            corrected_id, learned = app.correct(
                {
                    "message_id": str(message_id),
                    "destination": "Social",
                    "attention": "quiet",
                    "cleanup": "keep",
                    "learn_scope": "none",
                    "note": "File this silently.",
                }
            )
            with Database(db_path) as database:
                context = database.message_context(message_id)
            html = app.review({"state": "all"})

        self.assertEqual(corrected_id, message_id)
        self.assertFalse(learned)
        self.assertEqual(context["destination"], "Social")
        self.assertEqual(context["attention"], "quiet")
        self.assertIn('<select name="destination"', html)
        self.assertIn('<select name="attention"', html)
        self.assertNotIn('name="category"', html)
        self.assertIn("Choose the outcome", html)

    def test_latest_lesson_for_same_domain_supersedes_earlier_rule(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            message_id = seed(db_path)
            app = WebApplication(settings=settings(), database_path=db_path)
            shared = {
                "message_id": str(message_id),
                "learn_scope": "sender_domain",
                "note": "Refined lesson.",
            }

            app.correct(
                {
                    **shared,
                    "destination": "Promotions",
                    "attention": "quiet",
                    "cleanup": "unsubscribe",
                }
            )
            app.correct(
                {
                    **shared,
                    "destination": "Inbox",
                    "attention": "radar",
                    "cleanup": "keep",
                }
            )
            with Database(db_path) as database:
                rules = database.list_rules()

        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["destination"], "Inbox")
        self.assertEqual(rules[0]["attention_policy"], "radar")
        self.assertEqual(rules[0]["cleanup_action"], "keep")

    def test_setup_writes_owner_only_env_and_never_renders_password(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            db_path = str(Path(directory) / "mail.sqlite3")
            app = WebApplication(
                settings=settings(),
                database_path=db_path,
                env_path=env_path,
            )

            app.save_setup(
                {
                    "username": "bridge-user",
                    "password": "private-bridge-password",
                    "classifier": "ollama",
                }
            )
            html = app.setup()

            mode = stat.S_IMODE(env_path.stat().st_mode)
            content = env_path.read_text(encoding="utf-8")

        self.assertEqual(mode, 0o600)
        self.assertIn('MAIL_AGENT_IMAP_USER="bridge-user"', content)
        self.assertIn('MAIL_AGENT_IMAP_PASSWORD="private-bridge-password"', content)
        self.assertNotIn("private-bridge-password", html)
        self.assertIn("Stored locally", html)

    def test_web_scan_is_always_shadow_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = str(Path(directory) / "mail.sqlite3")
            configured = replace(
                settings(), imap_user="bridge-user", imap_password="bridge-password"
            )
            app = WebApplication(settings=configured, database_path=db_path)

            with patch(
                "mail_agent.web.scan_mail", return_value=[object(), object(), object()]
            ) as scan_mail:
                started = app.start_scan({"limit": "3", "classifier": "heuristic"})
                deadline = time.monotonic() + 2
                while app.scan_status()["state"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.01)
                completed = app.scan_status()

        self.assertEqual(started["state"], "running")
        self.assertEqual(completed["state"], "completed")
        self.assertEqual(completed["count"], 3)
        scan_mail.assert_called_once()
        call = scan_mail.call_args.kwargs
        self.assertEqual(call["limit"], 3)
        self.assertEqual(call["classifier_override"], "heuristic")
        self.assertFalse(call["execute_requested"])
        self.assertIn("progress_callback", call)

    def test_scan_returns_immediately_and_rejects_a_second_worker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            configured = replace(
                settings(), imap_user="bridge-user", imap_password="bridge-password"
            )
            app = WebApplication(
                settings=configured,
                database_path=str(Path(directory) / "mail.sqlite3"),
            )
            worker_started = threading.Event()
            release_worker = threading.Event()

            def slow_scan(*args, **kwargs):
                worker_started.set()
                release_worker.wait(timeout=2)
                return []

            with patch("mail_agent.web.scan_mail", side_effect=slow_scan):
                before = time.monotonic()
                app.start_scan({"limit": "10", "classifier": "ollama"})
                elapsed = time.monotonic() - before
                self.assertTrue(worker_started.wait(timeout=1))
                with self.assertRaisesRegex(ValueError, "already running"):
                    app.start_scan({"limit": "3", "classifier": "heuristic"})
                release_worker.set()
                deadline = time.monotonic() + 2
                while app.scan_status()["state"] == "running" and time.monotonic() < deadline:
                    time.sleep(0.01)

        self.assertLess(elapsed, 0.25)
        self.assertEqual(app.scan_status()["state"], "completed")

    def test_server_enforces_host_header_and_csrf(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = WebApplication(
                settings=settings(),
                database_path=str(Path(directory) / "mail.sqlite3"),
                csrf_token="expected-token",
            )
            try:
                server = create_server(application=app, port=0)
            except PermissionError:
                self.skipTest("sandbox does not permit loopback sockets")
            server.timeout = 3
            thread = threading.Thread(
                target=lambda: (
                    server.handle_request(),
                    server.handle_request(),
                    server.handle_request(),
                    server.handle_request(),
                ),
                daemon=True,
            )
            thread.start()
            port = int(server.server_address[1])
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                connection.request("GET", "/", headers={"Host": "evil.example"})
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 421)
                connection.close()

                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                connection.request("GET", "/")
                response = connection.getresponse()
                body = response.read().decode("utf-8")
                self.assertEqual(response.status, 200)
                self.assertIn("Review mail.", body)
                self.assertIn("Content-Security-Policy", response.headers)
                connection.close()

                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                connection.request("GET", "/static/app.css?v=test-fingerprint")
                response = connection.getresponse()
                body = response.read().decode("utf-8")
                self.assertEqual(response.status, 200)
                self.assertIn("immutable", response.headers["Cache-Control"])
                self.assertIn(".mail-card", body)
                connection.close()

                payload = urlencode(
                    {"csrf": "wrong-token", "message_id": "1"}
                )
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                connection.request(
                    "POST",
                    "/review/accept",
                    body=payload,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                response = connection.getresponse()
                response.read()
                self.assertEqual(response.status, 403)
                self.assertIn("Content-Security-Policy", response.headers)
                connection.close()
            finally:
                server.server_close()
                thread.join(timeout=3)

    def test_scan_post_redirects_while_worker_runs_and_status_api_reports_progress(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            configured = replace(
                settings(), imap_user="bridge-user", imap_password="bridge-password"
            )
            app = WebApplication(
                settings=configured,
                database_path=str(Path(directory) / "mail.sqlite3"),
                csrf_token="expected-token",
            )
            worker_started = threading.Event()
            release_worker = threading.Event()

            def slow_scan(*args, **kwargs):
                kwargs["progress_callback"](0, 2)
                worker_started.set()
                release_worker.wait(timeout=3)
                kwargs["progress_callback"](2, 2)
                return [object(), object()]

            try:
                server = create_server(application=app, port=0)
            except PermissionError:
                self.skipTest("sandbox does not permit loopback sockets")
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = int(server.server_address[1])
            try:
                with patch("mail_agent.web.scan_mail", side_effect=slow_scan):
                    payload = urlencode(
                        {
                            "csrf": "expected-token",
                            "limit": "10",
                            "classifier": "ollama",
                        }
                    )
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    before = time.monotonic()
                    connection.request(
                        "POST",
                        "/scan",
                        body=payload,
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                    response = connection.getresponse()
                    response.read()
                    elapsed = time.monotonic() - before
                    self.assertEqual(response.status, 303)
                    self.assertIn("Scan+started", response.headers["Location"])
                    connection.close()
                    self.assertTrue(worker_started.wait(timeout=1))

                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    connection.request("GET", "/api/scan-status")
                    response = connection.getresponse()
                    status = json.loads(response.read().decode("utf-8"))
                    connection.close()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(status["state"], "running")
                    self.assertEqual(status["total"], 2)

                    release_worker.set()
                    deadline = time.monotonic() + 2
                    while app.scan_status()["state"] == "running" and time.monotonic() < deadline:
                        time.sleep(0.01)
            finally:
                release_worker.set()
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

        self.assertLess(elapsed, 1.0)
        self.assertEqual(app.scan_status()["state"], "completed")
        self.assertEqual(app.scan_status()["count"], 2)

    def test_non_loopback_bind_is_rejected(self) -> None:
        app = WebApplication(settings=settings(), database_path=":memory:")

        with self.assertRaisesRegex(ValueError, "loopback"):
            create_server(application=app, host="0.0.0.0")


if __name__ == "__main__":
    unittest.main()
