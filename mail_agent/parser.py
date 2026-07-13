from __future__ import annotations

import hashlib
import re
from email import policy
from email.message import Message
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr
from html import unescape
from html.parser import HTMLParser

from mail_agent.models import MailMessage


_REPLY_PREFIX = re.compile(r"^(?:(?:re|fw|fwd)\s*:\s*)+", re.IGNORECASE)
_MESSAGE_ID = re.compile(r"<[^>]+>")
_MAX_HEADERS = 200
_MAX_HEADER_VALUE = 4_000
_PRIORITY_HEADERS = (
    "from",
    "to",
    "cc",
    "reply-to",
    "subject",
    "date",
    "message-id",
    "in-reply-to",
    "references",
    "list-id",
    "list-unsubscribe",
    "precedence",
    "authentication-results",
    "return-path",
)


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._ignored_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        elif tag in {"p", "br", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._ignored_depth:
            self.parts.append(data)

    def text(self) -> str:
        return unescape("".join(self.parts))


def _decode_part(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if payload is None:
        raw_payload = part.get_payload()
        return raw_payload if isinstance(raw_payload, str) else ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def extract_body(message: Message, *, limit: int = 20_000) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    parts = message.walk() if message.is_multipart() else (message,)

    for part in parts:
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        content_type = part.get_content_type()
        if content_type == "text/plain":
            plain_parts.append(_decode_part(part))
        elif content_type == "text/html":
            html_parts.append(_decode_part(part))

    text = "\n".join(plain_parts).strip()
    if not text and html_parts:
        extractor = _HTMLTextExtractor()
        extractor.feed("\n".join(html_parts))
        text = extractor.text().strip()
    return text[:limit]


def _thread_key(message: Message, subject: str) -> str:
    references = str(message.get("References", ""))[:20_000]
    in_reply_to = str(message.get("In-Reply-To", ""))[:20_000]
    identifiers = _MESSAGE_ID.findall(references) or _MESSAGE_ID.findall(in_reply_to)
    if identifiers:
        source = identifiers[0].lower()
    else:
        normalized_subject = _REPLY_PREFIX.sub("", subject).strip().casefold()
        source = f"subject:{normalized_subject or '(empty)'}"
    return hashlib.sha256(source.encode("utf-8", errors="replace")).hexdigest()


def _clean_header(value: object, *, limit: int = _MAX_HEADER_VALUE) -> str:
    return " ".join(str(value).split())[:limit]


def _bounded_headers(message: Message) -> dict[str, str]:
    headers: dict[str, str] = {}
    for name in _PRIORITY_HEADERS:
        value = message.get(name)
        if value is not None:
            headers[name] = _clean_header(value)

    for name, value in message.items():
        normalized_name = name.casefold()[:100]
        if normalized_name in headers or len(headers) >= _MAX_HEADERS:
            continue
        headers[normalized_name] = _clean_header(value)

    if "list-unsubscribe" in headers:
        headers["list-unsubscribe"] = "present"
    return headers


def parse_message(raw: bytes, *, uid: str, mailbox: str = "INBOX") -> MailMessage:
    parsed = BytesParser(policy=policy.default).parsebytes(raw)
    sender_name, sender_email = parseaddr(str(parsed.get("From", "")))
    recipients = tuple(
        address
        for _, address in getaddresses(
            [str(parsed.get("To", "")), str(parsed.get("Cc", ""))]
        )
        if address
    )[:100]
    subject = _clean_header(parsed.get("Subject", ""), limit=2_000)
    body_text = extract_body(parsed)
    body_hash = hashlib.sha256(body_text.encode("utf-8", errors="replace")).hexdigest()
    headers = _bounded_headers(parsed)
    return MailMessage(
        uid=str(uid),
        mailbox=mailbox,
        message_id=_clean_header(parsed.get("Message-ID", ""), limit=1_000),
        thread_key=_thread_key(parsed, subject),
        sender_email=_clean_header(sender_email, limit=320).casefold(),
        sender_name=_clean_header(sender_name, limit=500),
        recipients=tuple(
            _clean_header(address, limit=320).casefold() for address in recipients
        ),
        subject=subject,
        received_at=_clean_header(parsed.get("Date", ""), limit=200),
        body_text=body_text,
        body_hash=body_hash,
        headers=headers,
    )
