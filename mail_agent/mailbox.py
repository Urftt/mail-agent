"""IMAP access through Proton Mail Bridge.

Bridge quirks that shape this module:
- Plain IMAP with STARTTLS on localhost (self-signed cert -> ssl=False + starttls).
- Proton labels appear as IMAP folders under "Labels/"; applying a label is a
  COPY to that folder. Creating the folder creates the label.
- Fetches use BODY.PEEK[] so triage never marks anything as read.
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import re
import ssl
from email.message import EmailMessage as PyEmailMessage

from imapclient import IMAPClient

from .config import Config
from .models import EmailMessage

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class Mailbox:
    def __init__(self, cfg: Config):
        self._cfg = cfg
        self._client: IMAPClient | None = None

    def __enter__(self) -> Mailbox:
        self._client = IMAPClient(
            self._cfg.imap_host, port=self._cfg.imap_port, ssl=False, timeout=30
        )
        # Bridge's cert is self-signed and the connection never leaves
        # localhost, so skipping verification loses nothing.
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self._client.starttls(ssl_context=ctx)
        self._client.login(self._cfg.imap_username, self._cfg.imap_password)
        return self

    def __exit__(self, *exc) -> None:
        try:
            self._client.logout()
        except Exception:
            pass
        self._client = None

    @property
    def client(self) -> IMAPClient:
        assert self._client is not None, "use Mailbox as a context manager"
        return self._client

    # -- reading -------------------------------------------------------------

    def fetch_new(
        self,
        folder: str = "INBOX",
        after_uid: int = 0,
        recent: int | None = None,
    ) -> list[EmailMessage]:
        """Messages with UID > after_uid, or the last `recent` messages."""
        self.client.select_folder(folder, readonly=True)
        if recent is not None:
            uids = self.client.search("ALL")[-recent:] if recent > 0 else []
        else:
            uids = [u for u in self.client.search(f"UID {after_uid + 1}:*") if u > after_uid]
        if not uids:
            return []
        fetched = self.client.fetch(uids, ["BODY.PEEK[]"])
        out = []
        for uid in uids:
            raw = fetched.get(uid, {}).get(b"BODY[]")
            if raw is None:
                continue
            out.append(_parse_message(folder, uid, raw))
        return out

    # -- writing (only ever called in live-label mode or on approved review) --

    def apply_label(self, folder: str, uid: int, label: str) -> None:
        label_folder = f"Labels/{label}"
        if not self.client.folder_exists(label_folder):
            self.client.create_folder(label_folder)
        self.client.select_folder(folder)
        self.client.copy([uid], label_folder)

    def move_to_trash(self, folder: str, uid: int, expect_message_id: str) -> None:
        """Move one message to Trash, verifying identity first: UIDs can go
        stale between the queueing run and the approval, and deleting the
        wrong mail is the one mistake this agent must never make."""
        self.client.select_folder(folder)
        data = self.client.fetch([uid], ["BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)]"])
        header = ""
        for value in data.get(uid, {}).values():
            if isinstance(value, bytes):
                header = value.decode(errors="replace")
        found = header.split(":", 1)[1].strip() if ":" in header else ""
        if expect_message_id and found != expect_message_id:
            raise LookupError(
                f"UID {uid} in {folder} is no longer the expected message "
                f"(found {found or 'nothing'}); refusing to delete"
            )
        self.client.move([uid], "Trash")


def _parse_message(folder: str, uid: int, raw: bytes) -> EmailMessage:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    sender_name, sender = email.utils.parseaddr(msg.get("From", ""))
    return EmailMessage(
        folder=folder,
        uid=uid,
        message_id=(msg.get("Message-ID") or "").strip(),
        sender=sender.lower(),
        sender_name=sender_name,
        subject=msg.get("Subject", "").strip(),
        date=msg.get("Date", ""),
        body_text=_extract_text(msg),
        list_unsubscribe=msg.get("List-Unsubscribe"),
        list_unsubscribe_post=msg.get("List-Unsubscribe-Post"),
    )


def _extract_text(msg: PyEmailMessage) -> str:
    body = msg.get_body(preferencelist=("plain", "html"))
    if body is None:
        return ""
    try:
        text = body.get_content()
    except Exception:
        payload = body.get_payload(decode=True) or b""
        text = payload.decode(body.get_content_charset() or "utf-8", errors="replace")
    if body.get_content_type() == "text/html":
        text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()
