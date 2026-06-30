"""IMAP access to Proton Mail via Bridge: connect and fetch/parse messages.

Read-only for now — nothing here moves, labels, or deletes mail.
"""

from __future__ import annotations

import email
import ssl
from contextlib import contextmanager
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.message import Message
from email.utils import parseaddr
from typing import Iterator

from imapclient import IMAPClient

from mail_agent.config import Settings, load_settings

# How much body text to keep. Enough signal to classify, small enough to keep
# CPU inference fast.
_SNIPPET_CHARS = 1500


@dataclass
class EmailSummary:
    """The bits of a message the classifier reasons over."""

    uid: int
    from_name: str
    from_addr: str
    subject: str
    date: str
    snippet: str
    has_list_unsubscribe: bool

    def for_prompt(self) -> str:
        unsub = "yes" if self.has_list_unsubscribe else "no"
        return (
            f"From: {self.from_name} <{self.from_addr}>\n"
            f"Date: {self.date}\n"
            f"Subject: {self.subject}\n"
            f"Has unsubscribe header: {unsub}\n"
            f"---\n{self.snippet}"
        )


def _insecure_localhost_ctx() -> ssl.SSLContext:
    # Bridge serves STARTTLS with a self-signed cert on localhost; skip verify.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


@contextmanager
def connect(settings: Settings | None = None) -> Iterator[IMAPClient]:
    """Yield a logged-in IMAPClient connected to Proton Bridge."""
    settings = settings or load_settings()
    with IMAPClient(settings.imap_host, port=settings.imap_port, ssl=False) as client:
        client.starttls(ssl_context=_insecure_localhost_ctx())
        client.login(settings.imap_username, settings.imap_password)
        yield client


def _decode(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _extract_snippet(msg: Message) -> str:
    """Pull a plain-text snippet, preferring text/plain over stripped HTML."""
    plain, html = None, None
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if part.get_content_disposition() == "attachment":
                continue
            if ctype == "text/plain" and plain is None:
                plain = _part_text(part)
            elif ctype == "text/html" and html is None:
                html = _part_text(part)
    else:
        body = _part_text(msg)
        if msg.get_content_type() == "text/html":
            html = body
        else:
            plain = body

    text = plain or _strip_html(html or "")
    text = " ".join(text.split())  # collapse whitespace
    return text[:_SNIPPET_CHARS]


def _part_text(part: Message) -> str:
    try:
        payload = part.get_payload(decode=True)
        if payload is None:
            return ""
        charset = part.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")
    except Exception:
        return ""


def _strip_html(html: str) -> str:
    import re

    html = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    return text


def fetch_recent(client: IMAPClient, folder: str = "INBOX", limit: int = 30) -> list[EmailSummary]:
    """Fetch the most recent `limit` messages from `folder`, newest first."""
    client.select_folder(folder, readonly=True)
    uids = sorted(client.search(["ALL"]))[-limit:]
    return _fetch_summaries(client, uids)


def fetch_new(
    client: IMAPClient, folder: str = "INBOX", last_uid: int = 0, max_count: int = 50
) -> list[EmailSummary]:
    """Fetch messages with UID greater than `last_uid`, oldest first.

    Used for incremental triage: only mail that has arrived since the last run.
    """
    client.select_folder(folder, readonly=True)
    uids = sorted(u for u in client.search(["UID", f"{last_uid + 1}:*"]) if u > last_uid)
    return _fetch_summaries(client, uids[:max_count], newest_first=False)


def _fetch_summaries(
    client: IMAPClient, uids: list[int], newest_first: bool = True
) -> list[EmailSummary]:
    if not uids:
        return []
    order = reversed(uids) if newest_first else uids
    fetched = client.fetch(uids, ["RFC822"])
    summaries: list[EmailSummary] = []
    for uid in order:
        raw = fetched.get(uid, {}).get(b"RFC822")
        if not raw:
            continue
        msg = email.message_from_bytes(raw)
        name, addr = parseaddr(_decode(msg.get("From")))
        summaries.append(
            EmailSummary(
                uid=uid,
                from_name=name or addr,
                from_addr=addr,
                subject=_decode(msg.get("Subject")),
                date=_decode(msg.get("Date")),
                snippet=_extract_snippet(msg),
                has_list_unsubscribe=msg.get("List-Unsubscribe") is not None,
            )
        )
    return summaries
