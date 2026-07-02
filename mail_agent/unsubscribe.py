"""RFC 8058 one-click unsubscribe detection.

We only ever consider https URLs from the List-Unsubscribe header, and only
when List-Unsubscribe-Post: List-Unsubscribe=One-Click is present (RFC 8058).
mailto: entries are ignored on principle: this agent never sends mail.
Body links are never touched; senders use those for tracking and phishing.
"""

from __future__ import annotations

import re

_URI_RE = re.compile(r"<([^>]+)>")


def one_click_url(list_unsubscribe: str | None, list_unsubscribe_post: str | None) -> str | None:
    """Return the https one-click unsubscribe URL, or None if not eligible."""
    if not list_unsubscribe or not list_unsubscribe_post:
        return None
    if "one-click" not in list_unsubscribe_post.lower():
        return None
    for uri in _URI_RE.findall(list_unsubscribe):
        uri = uri.strip()
        if uri.lower().startswith("https://"):
            return uri
    return None
