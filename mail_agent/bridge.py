from __future__ import annotations

import imaplib
import ssl
from types import TracebackType

from mail_agent.models import MailMessage
from mail_agent.parser import parse_message


class ProtonBridgeClient:
    """IMAP-only Proton Bridge client.

    The class deliberately has no SMTP dependency or send method.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: str,
        password: str,
        mailbox: str = "INBOX",
        security: str = "starttls",
        verify_tls: bool = False,
        timeout_seconds: float = 30.0,
        fetch_byte_limit: int = 1_000_000,
    ) -> None:
        if host not in {"127.0.0.1", "localhost", "::1"} and not verify_tls:
            raise ValueError("TLS verification may only be disabled for a loopback Bridge")
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.mailbox = mailbox
        self.security = security
        self.verify_tls = verify_tls
        self.timeout_seconds = timeout_seconds
        if fetch_byte_limit < 16_384:
            raise ValueError("IMAP fetch byte limit must be at least 16384")
        self.fetch_byte_limit = fetch_byte_limit
        self._imap: imaplib.IMAP4 | None = None

    @staticmethod
    def _quote_mailbox(value: str) -> str:
        if not value or any(character in value for character in ("\x00", "\r", "\n")):
            raise ValueError("mailbox name is empty or contains control characters")
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    @staticmethod
    def _shutdown(client: imaplib.IMAP4) -> None:
        shutdown = getattr(client, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown()
            except OSError:
                pass

    def _ssl_context(self) -> ssl.SSLContext:
        context = ssl.create_default_context()
        if not self.verify_tls:
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        return context

    def connect(self) -> "ProtonBridgeClient":
        client: imaplib.IMAP4 | None = None
        try:
            if self.security == "ssl":
                client = imaplib.IMAP4_SSL(
                    self.host,
                    self.port,
                    ssl_context=self._ssl_context(),
                    timeout=self.timeout_seconds,
                )
            else:
                client = imaplib.IMAP4(self.host, self.port, timeout=self.timeout_seconds)
                if self.security == "starttls":
                    status, _ = client.starttls(ssl_context=self._ssl_context())
                    if status != "OK":
                        raise RuntimeError("Proton Bridge refused STARTTLS")
                elif self.security != "plain":
                    raise ValueError(f"unsupported IMAP security mode: {self.security}")
            status, _ = client.login(self.username, self.password)
            if status != "OK":
                raise RuntimeError("Proton Bridge rejected the generated IMAP credentials")
        except imaplib.IMAP4.error as exc:
            if client is not None:
                self._shutdown(client)
            raise RuntimeError("Proton Bridge rejected the IMAP connection or credentials") from exc
        except Exception:
            if client is not None:
                self._shutdown(client)
            raise
        self._imap = client
        return self

    def close(self) -> None:
        if self._imap is None:
            return
        client = self._imap
        self._imap = None
        try:
            client.logout()
        except (imaplib.IMAP4.error, OSError):
            self._shutdown(client)

    def __enter__(self) -> "ProtonBridgeClient":
        return self.connect()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def imap(self) -> imaplib.IMAP4:
        if self._imap is None:
            raise RuntimeError("Bridge client is not connected")
        return self._imap

    def list_mailboxes(self) -> list[str]:
        status, data = self.imap.list()
        if status != "OK":
            raise RuntimeError("Unable to list Proton Bridge mailboxes")
        return [item.decode("utf-8", errors="replace") for item in data if item]

    def unseen_uids(self) -> list[str]:
        status, _ = self.imap.select(self._quote_mailbox(self.mailbox), readonly=True)
        if status != "OK":
            raise RuntimeError(f"Unable to select mailbox {self.mailbox!r}")
        status, data = self.imap.uid("SEARCH", None, "UNSEEN")
        if status != "OK":
            raise RuntimeError("Unable to search for unseen messages")
        raw_uids = data[0].split() if data and data[0] else []
        uids = [uid.decode("ascii", errors="strict") for uid in raw_uids]
        if not all(uid.isdecimal() for uid in uids):
            raise RuntimeError("Bridge returned an invalid UID")
        return uids

    def fetch_messages(self, uids: list[str] | tuple[str, ...]) -> list[MailMessage]:
        messages: list[MailMessage] = []
        fetch_item = f"(BODY.PEEK[]<0.{self.fetch_byte_limit}>)"
        for uid in uids:
            if not uid.isdecimal():
                raise ValueError("message UID must contain only decimal digits")
            status, fetched = self.imap.uid("FETCH", uid, fetch_item)
            if status != "OK":
                raise RuntimeError(f"Unable to fetch message UID {uid}")
            raw_message = next(
                (
                    item[1]
                    for item in fetched
                    if isinstance(item, tuple)
                    and len(item) >= 2
                    and isinstance(item[1], bytes)
                ),
                None,
            )
            if raw_message is None:
                raise RuntimeError(f"Bridge returned no message body for UID {uid}")
            messages.append(parse_message(raw_message, uid=uid, mailbox=self.mailbox))
        return messages

    def fetch_unseen(self, *, limit: int = 25) -> list[MailMessage]:
        uids = self.unseen_uids()
        selected = uids[:limit] if limit > 0 else uids
        return self.fetch_messages(selected)

    def move_message(self, uid: str, destination: str) -> None:
        status, _ = self.imap.select(self._quote_mailbox(self.mailbox), readonly=False)
        if status != "OK":
            raise RuntimeError(f"Unable to select mailbox {self.mailbox!r} for routing")
        if not uid.isdecimal():
            raise ValueError("message UID must contain only decimal digits")
        status, _ = self.imap.uid("MOVE", uid, self._quote_mailbox(destination))
        if status != "OK":
            raise RuntimeError(
                "Server refused UID MOVE; unsafe COPY/EXPUNGE fallback is disabled"
            )
