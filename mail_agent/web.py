from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import sys
import threading
import webbrowser
from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import compare_digest
from socketserver import TCPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from mail_agent.config import Settings, write_env_file
from mail_agent.db import Database
from mail_agent.models import CATEGORY_DESTINATIONS, Category
from mail_agent.operations import scan_mail
from mail_agent.rules import RoutingRule
from mail_agent.web_views import (
    audit_page,
    message_page,
    not_found_page,
    review_page,
    rules_page,
    setup_page,
)


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_MAX_FORM_BYTES = 64 * 1024
_STATIC = {
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


def _form_value(form: dict[str, str], name: str, *, limit: int = 2_000) -> str:
    return form.get(name, "").strip()[:limit]


def _destination(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 255 or any(char in value for char in ("\x00", "\r", "\n")):
        raise ValueError("destination is empty, too long, or contains controls")
    return value


def _form_destination(form: dict[str, str]) -> str:
    value = _form_value(form, "destination", limit=255)
    if value == "__custom__":
        value = _form_value(form, "custom_destination", limit=255)
    return _destination(value)


def _safe_return_to(value: str, default: str = "/") -> str:
    value = value[:1_000]
    parsed = urlsplit(value)
    if (
        value.startswith("/")
        and not value.startswith("//")
        and not parsed.scheme
        and not parsed.netloc
        and not any(character in value for character in ("\x00", "\r", "\n"))
    ):
        return value
    return default


class WebApplication:
    def __init__(
        self,
        *,
        settings: Settings,
        database_path: str | None = None,
        env_path: Path = Path(".env"),
        csrf_token: str | None = None,
    ) -> None:
        self._settings = settings
        self._settings_lock = threading.RLock()
        self._scan_lock = threading.RLock()
        self._scan_generation = 0
        self._scan_status: dict[str, Any] = {
            "state": "idle",
            "processed": 0,
            "total": 0,
            "requested": 0,
            "count": 0,
            "classifier": settings.classifier,
            "error": "",
        }
        self.database_path = database_path or settings.db_path
        self.env_path = env_path.expanduser()
        self.csrf_token = csrf_token or secrets.token_urlsafe(32)

    @property
    def settings(self) -> Settings:
        with self._settings_lock:
            return self._settings

    def database(self) -> Database:
        return Database(self.database_path)

    def summary(self) -> dict[str, Any]:
        with self.database() as database:
            return database.dashboard_summary()

    def scan_status(self) -> dict[str, Any]:
        with self._scan_lock:
            return dict(self._scan_status)

    def _destination_choices(self, database: Database) -> list[str]:
        choices = {
            *CATEGORY_DESTINATIONS.values(),
            *self.settings.allowed_destinations,
            *database.destination_choices(),
        }
        return sorted(choices, key=lambda value: value.casefold())

    def review(
        self,
        parameters: dict[str, str] | None = None,
        *,
        notice: str = "",
        error: str = "",
    ) -> str:
        parameters = parameters or {}
        category_value = parameters.get("category", "")
        try:
            category = Category(category_value) if category_value else None
        except ValueError:
            category = None
            category_value = ""
        review_state = parameters.get("state", "unreviewed")
        if review_state not in {"unreviewed", "reviewed", "all"}:
            review_state = "unreviewed"
        query = parameters.get("q", "")[:200]
        with self.database() as database:
            summary = database.dashboard_summary()
            messages = database.list_messages_for_review(
                limit=100,
                category=category,
                review_state=review_state,
                query=query,
            )
            destinations = self._destination_choices(database)
        settings = self.settings
        return review_page(
            messages=messages,
            summary=summary,
            csrf_token=self.csrf_token,
            classifier=settings.classifier,
            credentials_present=bool(settings.imap_user and settings.imap_password),
            category_filter=category_value,
            review_state=review_state,
            query=query,
            destinations=destinations,
            scan_status=self.scan_status(),
            dry_run=settings.dry_run,
            notice=notice,
            error=error,
        )

    def message(self, message_id: int, *, notice: str = "", error: str = "") -> str | None:
        with self.database() as database:
            summary = database.dashboard_summary()
            context = database.message_context(message_id)
            destinations = self._destination_choices(database)
        if context is None:
            return None
        return message_page(
            message=context,
            summary=summary,
            csrf_token=self.csrf_token,
            destinations=destinations,
            dry_run=self.settings.dry_run,
            notice=notice,
            error=error,
        )

    def rules(self, *, notice: str = "", error: str = "") -> str:
        with self.database() as database:
            summary = database.dashboard_summary()
            rules = database.list_rules()
            category_routes = database.list_category_routes()
            destinations = self._destination_choices(database)
        return rules_page(
            rules=rules,
            category_routes=category_routes,
            destinations=destinations,
            summary=summary,
            csrf_token=self.csrf_token,
            dry_run=self.settings.dry_run,
            notice=notice,
            error=error,
        )

    def audit(self, *, notice: str = "", error: str = "") -> str:
        with self.database() as database:
            summary = database.dashboard_summary()
            decisions = database.list_decisions(limit=250)
        return audit_page(
            decisions=decisions,
            summary=summary,
            dry_run=self.settings.dry_run,
            notice=notice,
            error=error,
        )

    def setup(self, *, notice: str = "", error: str = "") -> str:
        settings = self.settings
        return setup_page(
            summary=self.summary(),
            csrf_token=self.csrf_token,
            settings=settings,
            credentials_present=bool(settings.imap_user and settings.imap_password),
            env_path=str(self.env_path),
            dry_run=settings.dry_run,
            notice=notice,
            error=error,
        )

    def not_found(self) -> str:
        return not_found_page(
            summary=self.summary(),
            dry_run=self.settings.dry_run,
        )

    def accept(self, form: dict[str, str]) -> int:
        message_id = int(_form_value(form, "message_id", limit=20))
        with self.database() as database:
            message = database.message_context(message_id)
            if message is None:
                raise ValueError(f"message {message_id} does not exist")
            database.record_review(
                message_id=message_id,
                status="accepted",
                category=Category(str(message["category"])),
                destination=_destination(str(message["destination"])),
            )
        return message_id

    def correct(self, form: dict[str, str]) -> tuple[int, bool]:
        message_id = int(_form_value(form, "message_id", limit=20))
        category = Category(_form_value(form, "category", limit=40))
        destination = _form_destination(form)
        note = _form_value(form, "note")
        learn_scope = _form_value(form, "learn_scope", limit=40) or "none"
        if learn_scope not in {
            "none",
            "category",
            "sender_email",
            "sender_domain",
            "subject",
        }:
            raise ValueError("unsupported learning scope")

        rule_created = False
        with self.database() as database:
            message = database.get_message(message_id)
            if message is None:
                raise ValueError(f"message {message_id} does not exist")
            rule: RoutingRule | None = None
            if learn_scope == "category":
                database.set_category_route(category, destination)
                rule_created = True
            elif learn_scope != "none":
                if learn_scope == "sender_email":
                    raw_value = str(message["sender_email"])
                elif learn_scope == "sender_domain":
                    raw_value = str(message["sender_email"]).rpartition("@")[2]
                else:
                    raw_value = str(message["subject"])
                if not raw_value:
                    raise ValueError(f"message has no value for {learn_scope}")
                value_fingerprint = hashlib.sha256(
                    raw_value.casefold().encode("utf-8")
                ).hexdigest()
                rule = RoutingRule(
                    name=f"learned-{learn_scope}-{value_fingerprint}",
                    field=learn_scope,
                    pattern=f"^{re.escape(raw_value)}$",
                    category=category,
                    destination=destination,
                    priority=50,
                )
            database.add_feedback(
                message_id=message_id,
                correct_category=category,
                correct_destination=destination,
                note=note,
            )
            if rule is not None:
                database.upsert_rule(rule)
                rule_created = True
            database.record_review(
                message_id=message_id,
                status="corrected",
                category=category,
                destination=destination,
                note=note,
            )
        return message_id, rule_created

    def add_rule(self, form: dict[str, str]) -> int:
        name = _form_value(form, "name", limit=100)
        if not name or any(char in name for char in ("\x00", "\r", "\n")):
            raise ValueError("rule name must not be empty or contain controls")
        priority = int(_form_value(form, "priority", limit=10) or "100")
        if not -10_000 <= priority <= 10_000:
            raise ValueError("priority must be between -10000 and 10000")
        rule = RoutingRule(
            name=name,
            field=_form_value(form, "field", limit=100),
            pattern=_form_value(form, "pattern", limit=500),
            category=Category(_form_value(form, "category", limit=40)),
            destination=_form_destination(form),
            priority=priority,
        )
        with self.database() as database:
            return database.add_rule(rule)

    def toggle_rule(self, form: dict[str, str]) -> int:
        rule_id = int(_form_value(form, "rule_id", limit=20))
        enabled_value = _form_value(form, "enabled", limit=10).casefold()
        if enabled_value not in {"true", "false"}:
            raise ValueError("enabled must be true or false")
        with self.database() as database:
            database.set_rule_enabled(rule_id, enabled=enabled_value == "true")
        return rule_id

    def set_category_route(self, form: dict[str, str]) -> Category:
        category = Category(_form_value(form, "category", limit=40))
        destination = _form_destination(form)
        with self.database() as database:
            database.set_category_route(category, destination)
        return category

    def save_setup(self, form: dict[str, str]) -> None:
        username = _form_value(form, "username", limit=500)
        password = form.get("password", "")[:2_000]
        classifier = _form_value(form, "classifier", limit=40)
        with self._settings_lock:
            write_env_file(
                self.env_path,
                settings=self._settings,
                username=username,
                password=password,
                classifier=classifier,
            )
            self._settings = replace(
                self._settings,
                imap_user=username,
                imap_password=password,
                classifier=classifier,
            )

    def start_scan(self, form: dict[str, str]) -> dict[str, Any]:
        limit = int(_form_value(form, "limit", limit=4) or "5")
        if not 1 <= limit <= 10:
            raise ValueError("web scans are limited to 1–10 messages")
        classifier = _form_value(form, "classifier", limit=40)
        if classifier not in {"heuristic", "ollama"}:
            raise ValueError("classifier must be heuristic or ollama")
        settings = self.settings
        settings.require_imap_credentials()
        with self._scan_lock:
            if self._scan_status["state"] == "running":
                raise ValueError("a mail scan is already running")
            self._scan_generation += 1
            generation = self._scan_generation
            self._scan_status = {
                "state": "running",
                "processed": 0,
                "total": 0,
                "requested": limit,
                "count": 0,
                "classifier": classifier,
                "error": "",
            }
            status = dict(self._scan_status)
        worker = threading.Thread(
            target=self._run_scan,
            args=(generation, settings, limit, classifier),
            name=f"sol-scan-{generation}",
            daemon=True,
        )
        worker.start()
        return status

    def _run_scan(
        self,
        generation: int,
        settings: Settings,
        limit: int,
        classifier: str,
    ) -> None:
        def progress(processed: int, total: int) -> None:
            with self._scan_lock:
                if generation != self._scan_generation:
                    return
                self._scan_status["processed"] = processed
                self._scan_status["total"] = total

        try:
            scanned = scan_mail(
                settings,
                database_path=self.database_path,
                limit=limit,
                classifier_override=classifier,
                execute_requested=False,
                progress_callback=progress,
            )
        except Exception as exc:
            with self._scan_lock:
                if generation == self._scan_generation:
                    self._scan_status.update(
                        state="error",
                        error=f"{type(exc).__name__}: {exc}"[:500],
                    )
        else:
            with self._scan_lock:
                if generation == self._scan_generation:
                    self._scan_status.update(
                        state="completed",
                        processed=len(scanned),
                        total=len(scanned),
                        count=len(scanned),
                        error="",
                    )


class MailroomServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        application: WebApplication,
    ) -> None:
        self.application = application
        super().__init__(address, MailroomHandler)

    def server_bind(self) -> None:
        """Bind without HTTPServer's unnecessary reverse-DNS lookup."""

        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


class MailroomHandler(BaseHTTPRequestHandler):
    server: MailroomServer
    server_version = "SolMailroom/0.1"

    def log_message(self, format: str, *args: object) -> None:
        return None

    def _host_allowed(self) -> bool:
        raw_host = self.headers.get("Host", "")
        try:
            hostname = urlsplit(f"//{raw_host}").hostname
        except ValueError:
            return False
        return bool(hostname and hostname.casefold() in _LOOPBACK_HOSTS)

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=()",
        )
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )

    def _send(self, status: int, body: bytes, content_type: str, *, cache: bool = False) -> None:
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header(
            "Cache-Control",
            "public, max-age=31536000, immutable" if cache else "no-store",
        )
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _html(self, html: str, status: int = HTTPStatus.OK) -> None:
        self._send(status, html.encode("utf-8"), "text/html; charset=utf-8")

    def _json(self, value: object, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _reject_host(self) -> bool:
        if self._host_allowed():
            return False
        self._send(
            HTTPStatus.MISDIRECTED_REQUEST,
            b"Loopback Host header required.",
            "text/plain; charset=utf-8",
        )
        return True

    def _query(self) -> tuple[str, dict[str, str]]:
        parsed = urlsplit(self.path)
        values = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=30)
        return parsed.path, {key: items[-1] for key, items in values.items()}

    def _static(self, path: str) -> bool:
        static = _STATIC.get(path)
        if static is None:
            return False
        filename, content_type = static
        file_path = Path(__file__).with_name("static") / filename
        try:
            body = file_path.read_bytes()
        except OSError:
            self._send(
                HTTPStatus.NOT_FOUND,
                b"Static asset not found.",
                "text/plain; charset=utf-8",
            )
        else:
            self._send(HTTPStatus.OK, body, content_type, cache=True)
        return True

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if self._reject_host():
            return
        path, query = self._query()
        if self._static(path):
            return
        notice = query.get("notice", "")[:500]
        error = query.get("error", "")[:500]
        app = self.server.application
        if path == "/api/scan-status":
            self._json(app.scan_status())
            return
        if path == "/":
            self._html(app.review(query, notice=notice, error=error))
            return
        if path == "/rules":
            self._html(app.rules(notice=notice, error=error))
            return
        if path == "/audit":
            self._html(app.audit(notice=notice, error=error))
            return
        if path == "/setup":
            self._html(app.setup(notice=notice, error=error))
            return
        match = re.fullmatch(r"/messages/(\d+)", path)
        if match:
            html = app.message(int(match.group(1)), notice=notice, error=error)
            if html is not None:
                self._html(html)
                return
        self._html(app.not_found(), HTTPStatus.NOT_FOUND)

    def _form(self) -> dict[str, str]:
        content_type = self.headers.get("Content-Type", "").partition(";")[0].strip()
        if content_type != "application/x-www-form-urlencoded":
            raise ValueError("form content type required")
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("invalid form length") from exc
        if not 0 <= content_length <= _MAX_FORM_BYTES:
            raise ValueError("form is too large")
        raw = self.rfile.read(content_length).decode("utf-8", errors="strict")
        values = parse_qs(raw, keep_blank_values=True, max_num_fields=30)
        return {key: items[-1] for key, items in values.items()}

    def _redirect(self, path: str, *, notice: str = "", error: str = "") -> None:
        parameters = {}
        if notice:
            parameters["notice"] = notice[:500]
        if error:
            parameters["error"] = error[:500]
        separator = "&" if "?" in path else "?"
        location = path + (separator + urlencode(parameters) if parameters else "")
        self.send_response(HTTPStatus.SEE_OTHER)
        self._security_headers()
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self) -> None:
        if self._reject_host():
            return
        path, _ = self._query()
        try:
            form = self._form()
            if not compare_digest(form.get("csrf", ""), self.server.application.csrf_token):
                self._send(
                    HTTPStatus.FORBIDDEN,
                    b"Invalid form token.",
                    "text/plain; charset=utf-8",
                )
                return
            app = self.server.application
            return_to = _safe_return_to(form.get("return_to", "/"))
            if path == "/review/accept":
                app.accept(form)
                self._redirect(return_to, notice="Classification accepted.")
            elif path == "/review/correct":
                message_id, learned = app.correct(form)
                destination = _safe_return_to(
                    form.get("return_to", f"/messages/{message_id}")
                )
                message = (
                    "Adjustment saved and routing lesson remembered."
                    if learned
                    else "Adjustment saved for this message."
                )
                self._redirect(destination, notice=message)
            elif path == "/rules/add":
                app.add_rule(form)
                self._redirect("/rules", notice="Owner rule created.")
            elif path == "/rules/toggle":
                app.toggle_rule(form)
                self._redirect("/rules", notice="Rule state updated.")
            elif path == "/routes/category":
                category = app.set_category_route(form)
                self._redirect(
                    "/rules",
                    notice=f"Default destination saved for {category.value} mail.",
                )
            elif path == "/setup":
                app.save_setup(form)
                self._redirect("/setup", notice="Bridge credentials saved locally.")
            elif path == "/scan":
                app.start_scan(form)
                self._redirect(
                    return_to,
                    notice="Scan started. Keep reviewing while the model works.",
                )
            else:
                self._html(app.not_found(), HTTPStatus.NOT_FOUND)
        except (UnicodeError, ValueError, RuntimeError, OSError, sqlite3.Error, re.error) as exc:
            if path.startswith("/rules") or path == "/routes/category":
                target = "/rules"
            elif path == "/setup":
                target = "/setup"
            else:
                target = "/"
            self._redirect(target, error=str(exc))
        except Exception as exc:  # Keep request threads alive without leaking internals.
            print(f"mailroom request failed: {type(exc).__name__}", file=sys.stderr)
            self._redirect("/", error="The local request failed; inspect the audit log.")


def create_server(
    *,
    application: WebApplication,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> MailroomServer:
    if host.casefold() not in _LOOPBACK_HOSTS:
        raise ValueError(
            "The unauthenticated POC UI may only bind to loopback. "
            "Remote/Unraid exposure requires an authentication design."
        )
    if not 0 <= port <= 65_535:
        raise ValueError("UI port must be between 0 and 65535")
    return MailroomServer((host, port), application)


def run_web_ui(
    *,
    settings: Settings,
    database_path: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> int:
    application = WebApplication(settings=settings, database_path=database_path)
    server = create_server(application=application, host=host, port=port)
    actual_port = int(server.server_address[1])
    url = f"http://127.0.0.1:{actual_port}/"
    print(f"Sol Mailroom is running at {url}")
    print("Press Ctrl-C to stop it. The server accepts loopback requests only.")
    if open_browser:
        timer = threading.Timer(0.25, webbrowser.open, args=(url,))
        timer.daemon = True
        timer.start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nSol Mailroom stopped.")
    finally:
        server.server_close()
    return 0
