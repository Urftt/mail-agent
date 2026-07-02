"""Execution of user-approved queue entries. This is the only place in the
codebase where destructive things actually happen."""

from __future__ import annotations

import httpx

from .config import Config
from .mailbox import Mailbox
from .memory import Memory, QueuedAction


def execute(cfg: Config, memory: Memory, action: QueuedAction) -> str:
    """Run one approved action. Returns a human-readable outcome."""
    try:
        if action.kind == "delete":
            with Mailbox(cfg) as box:
                box.move_to_trash(action.folder, action.uid, action.message_id)
            outcome = "moved to Trash"
        elif action.kind == "unsubscribe":
            url = action.payload["url"]
            resp = httpx.post(
                url,
                content=b"List-Unsubscribe=One-Click",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                timeout=20,
                follow_redirects=True,
            )
            resp.raise_for_status()
            outcome = f"unsubscribed (HTTP {resp.status_code})"
        else:
            raise ValueError(f"unknown action kind {action.kind!r}")
    except Exception as e:
        memory.resolve_action(action.id, "failed")
        return f"FAILED: {e}"
    memory.resolve_action(action.id, "executed")
    memory.record_review(action.sender, approved=True)
    return outcome


def reject(memory: Memory, action: QueuedAction) -> None:
    memory.resolve_action(action.id, "rejected")
    memory.record_review(action.sender, approved=False)
