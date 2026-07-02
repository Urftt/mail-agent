"""Local review UI. Binds to loopback only — this is a private cockpit for
one person, not a service. All state lives in the same SQLite memory the CLI
uses; the UI is just a friendlier pair of hands for the review workflow."""

from __future__ import annotations

import threading
from html import escape

from flask import Flask, redirect, request

from . import review as review_mod
from .agent import TriageAgent
from .config import Config
from .llm import OllamaClient
from .memory import Memory
from .models import Category
from .notify import notifier_from_config

_run_state = {"running": False, "last": ""}
_run_lock = threading.Lock()

_STYLE = """
:root { color-scheme: light dark; }
body { font: 15px/1.5 system-ui, sans-serif; max-width: 1100px; margin: 2rem auto; padding: 0 1rem; }
h1 { font-size: 1.3rem; } h2 { font-size: 1.05rem; margin-top: 2.2rem; }
table { border-collapse: collapse; width: 100%; }
td, th { padding: .35rem .6rem; text-align: left; vertical-align: top; }
tr:nth-child(even) { background: rgba(128,128,128,.08); }
.badge { padding: .1rem .5rem; border-radius: .6rem; font-size: .8rem; white-space: nowrap; }
.cat-personal { background: #2563eb22; color: #2563eb; }
.cat-work { background: #7c3aed22; color: #7c3aed; }
.cat-account { background: #dc262622; color: #dc2626; }
.cat-transactional { background: #05966922; color: #059669; }
.cat-newsletter { background: #0891b222; color: #0891b2; }
.cat-marketing { background: #d9770622; color: #d97706; }
.cat-junk { background: #71717a22; color: #71717a; }
.muted { color: #888; font-size: .85rem; }
.subject { max-width: 26rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; display: inline-block; vertical-align: bottom; }
.tablewrap { overflow-x: auto; }
td:last-child { white-space: nowrap; }
form.inline { display: inline; }
button { cursor: pointer; border: 1px solid #8884; border-radius: .4rem; padding: .15rem .6rem; background: transparent; }
button.danger { color: #dc2626; border-color: #dc262666; }
button.primary { color: #2563eb; border-color: #2563eb66; }
select { padding: .1rem; }
.urgent { color: #dc2626; font-weight: 600; }
"""


def create_app(cfg: Config) -> Flask:
    app = Flask(__name__)

    def mem() -> Memory:
        return Memory(cfg.db_path)

    @app.get("/")
    def dashboard():
        m = mem()
        try:
            queue = m.pending_actions()
            decisions = m.recent_decisions(limit=100)
            stats = m.stats()
        finally:
            m.close()
        return _page(_run_bar() + _queue_section(queue) + _decisions_section(decisions) + _stats_section(stats))

    @app.post("/queue/<int:action_id>/<verb>")
    def resolve(action_id: int, verb: str):
        m = mem()
        try:
            action = m.get_action(action_id)
            if action and action.status == "pending":
                if verb == "approve":
                    review_mod.execute(cfg, m, action)
                elif verb == "reject":
                    review_mod.reject(m, action)
        finally:
            m.close()
        return redirect("/")

    @app.post("/queue/sender")
    def resolve_sender():
        sender = request.form["sender"]
        verb = request.form["verb"]
        m = mem()
        try:
            for action in m.pending_for_sender(sender):
                if verb == "approve":
                    review_mod.execute(cfg, m, action)
                else:
                    review_mod.reject(m, action)
        finally:
            m.close()
        return redirect("/")

    @app.post("/correct")
    def correct():
        m = mem()
        try:
            m.set_correction(request.form["sender"], Category(request.form["category"]))
        finally:
            m.close()
        return redirect("/")

    @app.post("/run")
    def run_triage():
        with _run_lock:
            if not _run_state["running"]:
                _run_state["running"] = True
                _run_state["last"] = ""
                recent = request.form.get("recent") or None
                threading.Thread(
                    target=_background_run, args=(cfg, int(recent) if recent else None), daemon=True
                ).start()
        return redirect("/")

    return app


def _background_run(cfg: Config, recent: int | None) -> None:
    try:
        memory = Memory(cfg.db_path)
        agent = TriageAgent(
            cfg, memory, OllamaClient(cfg.ollama_url, cfg.ollama_model), notifier_from_config(cfg)
        )
        report = agent.run(recent=recent)
        _run_state["last"] = (
            f"done: {report.processed} triaged, {report.queued} newly queued, "
            f"{report.notified} notified"
        )
        memory.close()
    except Exception as e:  # surfaced in the UI, not a stack trace in a thread
        _run_state["last"] = f"failed: {e}"
    finally:
        _run_state["running"] = False


# -- rendering (server-side, zero JS) -----------------------------------------


def _page(body: str) -> str:
    return (
        f"<!doctype html><meta charset='utf-8'><title>mail-agent</title>"
        f"<meta http-equiv='refresh' content='30'><style>{_STYLE}</style>"
        f"<h1>📬 mail-agent <span class='muted'>triage cockpit — dry-run mailbox, "
        f"queued actions execute only when you approve</span></h1>{body}"
    )


def _run_bar() -> str:
    if _run_state["running"]:
        status = "<span class='muted'>⏳ triage running… (page refreshes itself)</span>"
    else:
        last = f"<span class='muted'>{escape(_run_state['last'])}</span>" if _run_state["last"] else ""
        status = (
            "<form class='inline' method='post' action='/run'>"
            "<button class='primary'>Triage new mail</button> "
            "<input name='recent' size='4' placeholder='N'> "
            "<span class='muted'>(N = re-triage last N instead)</span></form> " + last
        )
    return f"<p>{status}</p>"


def _queue_section(queue) -> str:
    if not queue:
        return "<h2>Review queue</h2><p class='muted'>Empty. Nothing awaits your judgement.</p>"
    rows = []
    by_sender: dict[str, int] = {}
    for a in queue:
        by_sender[a.sender] = by_sender.get(a.sender, 0) + 1
    for a in sorted(queue, key=lambda a: (a.sender, a.id)):
        sender_cell = escape(a.sender)
        if by_sender[a.sender] > 1:
            sender_cell += (
                f" <form class='inline' method='post' action='/queue/sender'>"
                f"<input type='hidden' name='sender' value='{escape(a.sender)}'>"
                f"<button name='verb' value='approve' class='danger'>✓ all</button>"
                f"<button name='verb' value='reject'>✗ all</button></form>"
            )
        rows.append(
            f"<tr><td class='muted'>#{a.id}</td><td>{escape(a.kind)}</td>"
            f"<td>{sender_cell}</td><td><span class='subject'>{escape(a.subject)}</span></td>"
            f"<td><form class='inline' method='post' action='/queue/{a.id}/approve'>"
            f"<button class='danger'>✓ approve</button></form> "
            f"<form class='inline' method='post' action='/queue/{a.id}/reject'>"
            f"<button>✗ keep</button></form></td></tr>"
        )
    return (
        f"<h2>Review queue ({len(queue)})</h2>"
        "<p class='muted'>Approve executes for real: delete moves to Trash, unsubscribe fires "
        "the one-click request. Keep (reject) teaches the agent to back off for that sender.</p>"
        f"<div class='tablewrap'><table><tr><th></th><th>action</th><th>sender</th><th>subject</th><th></th></tr>"
        f"{''.join(rows)}</table></div>"
    )


def _decisions_section(decisions) -> str:
    if not decisions:
        return "<h2>Decisions</h2><p class='muted'>No decisions logged yet — run a triage.</p>"
    rows = []
    for d in decisions:
        options = "".join(
            f"<option value='{c.value}'{' selected' if c.value == d['category'] else ''}>"
            f"{c.value}</option>"
            for c in Category
        )
        urgent = "<span class='urgent'>❗</span>" if d["urgent"] else ""
        rows.append(
            f"<tr><td><span class='badge cat-{escape(d['category'])}'>{escape(d['category'])}</span>"
            f"{urgent}</td>"
            f"<td class='muted'>{d['confidence']:.2f} · {escape(d['source'])}</td>"
            f"<td>{escape(d['sender'])}</td>"
            f"<td><span class='subject' title='{escape(d['reason'] or '')}'>{escape(d['subject'])}</span></td>"
            f"<td><form class='inline' method='post' action='/correct'>"
            f"<input type='hidden' name='sender' value='{escape(d['sender'])}'>"
            f"<select name='category'>{options}</select> "
            f"<button class='primary'>teach</button></form></td></tr>"
        )
    return (
        f"<h2>Recent decisions ({len(decisions)})</h2>"
        "<p class='muted'>Hover a subject for the model's reasoning. “Teach” fixes the category "
        "for that sender permanently — the model gets overruled from then on.</p>"
        f"<div class='tablewrap'><table><tr><th>verdict</th><th></th><th>sender</th><th>subject</th><th>correct to</th></tr>"
        f"{''.join(rows)}</table></div>"
    )


def _stats_section(stats: dict) -> str:
    cats = " · ".join(f"{k} {v}" for k, v in sorted(stats["decisions_by_category"].items()))
    queue = " · ".join(f"{k} {v}" for k, v in sorted(stats["queue_by_status"].items()))
    return (
        f"<h2>Memory</h2><p class='muted'>{stats['known_senders']} known senders · "
        f"{stats['corrections']} corrections · decisions: {cats or '—'} · queue: {queue or '—'}</p>"
    )
