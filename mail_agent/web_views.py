from __future__ import annotations

from html import escape
from urllib.parse import urlencode

from mail_agent.models import CATEGORY_DESTINATIONS, Category


def _h(value: object) -> str:
    return escape(str(value or ""), quote=True)


def _selected(value: object, current: object) -> str:
    return " selected" if str(value) == str(current) else ""


def _category_options(current: object = "") -> str:
    return "".join(
        f'<option value="{category.value}"'
        f'{_selected(category.value, current)}>{category.value.title()}</option>'
        for category in Category
    )


def _category_badge(category: object, *, corrected: bool = False) -> str:
    value = str(category or "unknown")
    css_value = "".join(
        character if character.isalnum() or character == "-" else "-"
        for character in value.casefold()
    )
    correction = '<span class="correction-mark">corrected</span>' if corrected else ""
    return (
        f'<span class="category category--{_h(css_value)}">{_h(value)}</span>'
        f"{correction}"
    )


def _confidence(value: object, *, label: str = "Route confidence") -> str:
    try:
        numeric = max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        numeric = 0.0
    percent = round(numeric * 100)
    return (
        '<div class="confidence">'
        f'<span>{_h(label)}</span><strong>{percent}%</strong>'
        f'<progress max="100" value="{percent}" aria-label="{_h(label)}: {percent}%">'
        f"{percent}%</progress></div>"
    )


def _csrf(token: str) -> str:
    return f'<input type="hidden" name="csrf" value="{_h(token)}">'


def _nav_item(path: str, label: str, active: str, key: str, count: int | None = None) -> str:
    current = ' aria-current="page"' if active == key else ""
    badge = f'<span class="nav-count">{count}</span>' if count is not None else ""
    return f'<a href="{path}"{current}><span>{label}</span>{badge}</a>'


def layout(
    *,
    title: str,
    active: str,
    body: str,
    summary: dict[str, object],
    dry_run: bool,
    notice: str = "",
    error: str = "",
) -> str:
    safety_label = "Shadow mode" if dry_run else "Routing enabled"
    safety_class = "safe" if dry_run else "live"
    notice_html = (
        f'<div class="flash flash--notice" role="status">{_h(notice)}</div>'
        if notice
        else ""
    )
    error_html = (
        f'<div class="flash flash--error" role="alert">{_h(error)}</div>'
        if error
        else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>{_h(title)} · Sol Mailroom</title>
  <link rel="stylesheet" href="/static/app.css">
  <script src="/static/app.js" defer></script>
</head>
<body>
  <a class="skip-link" href="#main">Skip to content</a>
  <div class="shell">
    <aside class="rail" aria-label="Primary navigation">
      <a class="brand" href="/" aria-label="Sol Mailroom home">
        <span class="sun-mark" aria-hidden="true"><i></i></span>
        <span><strong>SOL</strong><small>mailroom</small></span>
      </a>
      <nav class="nav">
        {_nav_item('/', 'Review queue', active, 'review', int(summary.get('unreviewed', 0)))}
        {_nav_item('/rules', 'Teaching rules', active, 'rules', int(summary.get('active_rules', 0)))}
        {_nav_item('/audit', 'Decision ledger', active, 'audit')}
        {_nav_item('/setup', 'Connection', active, 'setup')}
      </nav>
      <div class="rail-status">
        <span class="status-dot status-dot--{safety_class}" aria-hidden="true"></span>
        <div><small>Safety state</small><strong>{safety_label}</strong></div>
      </div>
      <p class="rail-note">Local only<br>SMTP absent<br>Raw bodies not stored</p>
    </aside>
    <main id="main" class="main">
      {notice_html}{error_html}
      {body}
      <footer><span>Sol Mailroom · local POC</span><span>No send capability</span></footer>
    </main>
  </div>
</body>
</html>"""


def review_page(
    *,
    messages: list[dict[str, object]],
    summary: dict[str, object],
    csrf_token: str,
    classifier: str,
    credentials_present: bool,
    category_filter: str,
    review_state: str,
    query: str,
    dry_run: bool,
    notice: str = "",
    error: str = "",
) -> str:
    category_options = '<option value="">All categories</option>' + _category_options(
        category_filter
    )
    cards = "".join(_review_card(item, csrf_token) for item in messages)
    if not cards:
        cards = """
        <section class="empty-state">
          <span class="empty-glyph" aria-hidden="true">◎</span>
          <p class="eyebrow">The desk is clear</p>
          <h2>No messages match this view.</h2>
          <p>Run a safe scan or change the filters. New classifications will arrive here for review.</p>
        </section>"""

    if credentials_present:
        scan_control = f"""
        <form class="scan-form js-busy-form" method="post" action="/scan">
          {_csrf(csrf_token)}
          <label><span>Fetch</span><select name="limit" aria-label="Messages to scan">
            <option value="3">3 messages</option><option value="5" selected>5 messages</option>
            <option value="10">10 messages</option>
          </select></label>
          <label><span>Reason with</span><select name="classifier" aria-label="Classifier">
            <option value="ollama"{_selected('ollama', classifier)}>Gemma 4</option>
            <option value="heuristic"{_selected('heuristic', classifier)}>Fast fallback</option>
          </select></label>
          <button class="button button--ink" type="submit" data-busy-label="Scanning…">
            <span class="button-sun" aria-hidden="true"></span>Scan new mail
          </button>
        </form>"""
    else:
        scan_control = """
        <div class="setup-callout">
          <span>Bridge credentials are not configured.</span>
          <a class="button button--ink" href="/setup">Connect Proton Bridge</a>
        </div>"""

    query_params = {"state": review_state}
    if category_filter:
        query_params["category"] = category_filter
    all_url = "/?" + urlencode({**query_params, "state": "all"})
    unreviewed_url = "/?" + urlencode({**query_params, "state": "unreviewed"})
    reviewed_url = "/?" + urlencode({**query_params, "state": "reviewed"})
    tabs = "".join(
        (
            f'<a href="{url}"'
            f'{" aria-current=\"page\"" if review_state == state else ""}>{label}</a>'
        )
        for state, label, url in (
            ("unreviewed", "Needs review", unreviewed_url),
            ("reviewed", "Reviewed", reviewed_url),
            ("all", "Everything", all_url),
        )
    )

    body = f"""
    <header class="page-head page-head--review">
      <div>
        <p class="eyebrow">Human-in-the-loop control desk</p>
        <h1>Review what <em>Sol</em> decided.</h1>
        <p class="lede">Accept the judgment, correct it once, or turn your correction into a durable rule.</p>
      </div>
      <dl class="scoreboard" aria-label="Mailbox review summary">
        <div><dt>Waiting</dt><dd>{int(summary.get('unreviewed', 0)):02d}</dd></div>
        <div><dt>Corrected</dt><dd>{int(summary.get('corrected', 0)):02d}</dd></div>
        <div><dt>Learned rules</dt><dd>{int(summary.get('active_rules', 0)):02d}</dd></div>
      </dl>
    </header>
    <section class="control-strip" aria-label="Scan controls">{scan_control}</section>
    <section class="queue-heading">
      <div class="tabs" aria-label="Review state">{tabs}</div>
      <form class="filters" method="get" action="/">
        <input type="hidden" name="state" value="{_h(review_state)}">
        <label><span class="sr-only">Category</span><select name="category">{category_options}</select></label>
        <label class="search"><span class="sr-only">Search messages</span>
          <input name="q" value="{_h(query)}" placeholder="Search sender or subject">
        </label>
        <button class="button button--quiet" type="submit">Filter</button>
      </form>
    </section>
    <div class="review-list" data-review-list>{cards}</div>
    {_teach_dialog(csrf_token)}
    """
    return layout(
        title="Review queue",
        active="review",
        body=body,
        summary=summary,
        dry_run=dry_run,
        notice=notice,
        error=error,
    )


def _review_card(message: dict[str, object], csrf_token: str) -> str:
    message_id = int(message["id"])
    reviewed = bool(message.get("review_status"))
    important = bool(message.get("important"))
    review_mark = (
        f'<span class="review-mark">{_h(message.get("review_status"))}</span>'
        if reviewed
        else '<span class="review-mark review-mark--waiting">waiting</span>'
    )
    important_mark = (
        '<span class="priority-mark"><i aria-hidden="true"></i>important</span>'
        if important
        else ""
    )
    accepted = ""
    if not reviewed:
        accepted = f"""
        <form method="post" action="/review/accept">
          {_csrf(csrf_token)}<input type="hidden" name="message_id" value="{message_id}">
          <button class="button button--accept" type="submit">Looks right</button>
        </form>"""
    return f"""
    <article class="mail-card" data-review-card data-message-id="{message_id}">
      <div class="mail-index" aria-hidden="true">{message_id:03d}</div>
      <div class="mail-main">
        <div class="mail-flags">
          {_category_badge(message.get('category'), corrected=bool(message.get('corrected')))}
          {important_mark}{review_mark}
        </div>
        <a class="subject-link" href="/messages/{message_id}">
          <h2>{_h(message.get('subject') or '(no subject)')}</h2>
        </a>
        <p class="sender"><strong>{_h(message.get('sender_name') or message.get('sender_email'))}</strong>
          <span>{_h(message.get('sender_email'))}</span></p>
        <p class="preview">{_h(message.get('body_preview') or 'No text preview was stored.')}</p>
        <blockquote>{_h(message.get('rationale'))}</blockquote>
        <div class="route-line"><span>INBOX</span><i aria-hidden="true"></i>
          <strong>{_h(message.get('destination'))}</strong></div>
      </div>
      <div class="mail-side">
        {_confidence(message.get('confidence'))}
        <div class="card-actions">
          {accepted}
          <button class="button button--teach js-teach" type="button"
            data-message-id="{message_id}"
            data-subject="{_h(message.get('subject'))}"
            data-category="{_h(message.get('category'))}"
            data-destination="{_h(message.get('destination'))}">Correct / teach</button>
          <a class="text-link" href="/messages/{message_id}">Open evidence <span aria-hidden="true">↗</span></a>
        </div>
      </div>
    </article>"""


def _teach_dialog(csrf_token: str) -> str:
    return f"""
    <dialog class="teach-dialog" id="teach-dialog">
      <form method="post" action="/review/correct" class="dialog-form">
        {_csrf(csrf_token)}
        <input type="hidden" name="message_id" id="teach-message-id">
        <input type="hidden" name="return_to" id="teach-return-to" value="/">
        <div class="dialog-head">
          <div><p class="eyebrow">Owner correction</p><h2>Teach Sol the distinction.</h2></div>
          <button class="icon-button js-dialog-close" type="button" aria-label="Close">×</button>
        </div>
        <p class="dialog-subject" id="teach-subject"></p>
        <div class="form-grid">
          <label>Correct category<select name="category" id="teach-category" required>
            {_category_options()}
          </select></label>
          <label>Correct destination<input name="destination" id="teach-destination" maxlength="255" required></label>
          <label class="form-span">Apply this lesson to
            <select name="learn_scope">
              <option value="none">Only correct this message</option>
              <option value="sender_email">Future mail from this exact address</option>
              <option value="sender_domain">Future mail from this domain</option>
              <option value="subject">This exact subject</option>
            </select>
          </label>
          <label class="form-span">Private note<textarea name="note" maxlength="2000" rows="3" placeholder="Why was the original decision wrong?"></textarea></label>
        </div>
        <div class="dialog-foot">
          <p>The original decision remains in the audit ledger.</p>
          <button class="button button--ink" type="submit">Save correction</button>
        </div>
      </form>
    </dialog>"""


def message_page(
    *,
    message: dict[str, object],
    summary: dict[str, object],
    csrf_token: str,
    dry_run: bool,
    notice: str = "",
    error: str = "",
) -> str:
    message_id = int(message["id"])
    signals = message.get("signals", [])
    signal_html = "".join(f"<li>{_h(signal)}</li>" for signal in signals)
    if not signal_html:
        signal_html = "<li>No machine-readable signals recorded.</li>"
    decisions = "".join(_decision_item(item) for item in message.get("decisions", []))
    thread = "".join(
        f"""<li><a href="/messages/{int(item['id'])}"><span>{_h(item.get('sender_email'))}</span>
        <strong>{_h(item.get('subject') or '(no subject)')}</strong></a></li>"""
        for item in message.get("thread", [])
    ) or "<li>This is the only locally grouped message.</li>"
    if message.get("review_status"):
        accepted_form = (
            '<span class="detail-review-state">Owner review · '
            f'{_h(message.get("review_status"))}</span>'
        )
    else:
        accepted_form = f"""
          <form method="post" action="/review/accept">
            {_csrf(csrf_token)}<input type="hidden" name="message_id" value="{message_id}">
            <input type="hidden" name="return_to" value="/messages/{message_id}">
            <button class="button button--accept" type="submit">Accept classification</button>
          </form>"""
    body = f"""
    <header class="detail-head">
      <a class="back-link" href="/">← Review queue</a>
      <div class="detail-title">
        <div>{_category_badge(message.get('category'), corrected=bool(message.get('corrected')))}</div>
        <h1>{_h(message.get('subject') or '(no subject)')}</h1>
        <p>From <strong>{_h(message.get('sender_name') or message.get('sender_email'))}</strong>
          <span>{_h(message.get('sender_email'))}</span></p>
      </div>
      <div class="detail-actions">{accepted_form}
        <button class="button button--teach js-teach" type="button"
          data-message-id="{message_id}" data-subject="{_h(message.get('subject'))}"
          data-category="{_h(message.get('category'))}"
          data-destination="{_h(message.get('destination'))}">Correct / teach</button>
      </div>
    </header>
    <div class="evidence-grid">
      <section class="evidence-paper">
        <p class="eyebrow">Stored preview · raw body omitted</p>
        <p class="body-preview">{_h(message.get('body_preview') or 'No text preview was stored.')}</p>
      </section>
      <aside class="judgment-card">
        <p class="eyebrow">Agent judgment</p>
        <blockquote>{_h(message.get('rationale'))}</blockquote>
        <div class="route-line"><span>INBOX</span><i aria-hidden="true"></i><strong>{_h(message.get('destination'))}</strong></div>
        {_confidence(message.get('confidence'))}
        {_confidence(message.get('importance_confidence'), label='Importance confidence')}
        <h2>Observed signals</h2><ul class="signal-list">{signal_html}</ul>
      </aside>
    </div>
    <div class="history-grid">
      <section><div class="section-head"><p class="eyebrow">Audit trail</p><h2>Every recorded decision</h2></div>
        <ol class="timeline">{decisions}</ol></section>
      <aside><div class="section-head"><p class="eyebrow">Conversation memory</p><h2>Related mail</h2></div>
        <ul class="thread-list">{thread}</ul></aside>
    </div>
    {_teach_dialog(csrf_token)}
    """
    return layout(
        title=str(message.get("subject") or "Message"),
        active="review",
        body=body,
        summary=summary,
        dry_run=dry_run,
        notice=notice,
        error=error,
    )


def _decision_item(item: dict[str, object]) -> str:
    return f"""<li><span class="timeline-dot" aria-hidden="true"></span>
      <div><p><strong>{_h(item.get('action'))}</strong><span>{_h(item.get('status'))}</span></p>
      <p>{_h(item.get('reason'))}</p><small>{_h(item.get('created_at'))}</small></div></li>"""


def rules_page(
    *,
    rules: list[dict[str, object]],
    summary: dict[str, object],
    csrf_token: str,
    dry_run: bool,
    notice: str = "",
    error: str = "",
) -> str:
    rows = "".join(_rule_row(rule, csrf_token) for rule in rules)
    if not rows:
        rows = '<div class="empty-rule">No owner rules yet. Corrections can create them automatically.</div>'
    body = f"""
    <header class="page-head">
      <div><p class="eyebrow">Deterministic owner memory</p><h1>Your rules outrank the model.</h1>
      <p class="lede">Keep them narrow. A precise support rule should beat a broad seller-domain marketing rule.</p></div>
    </header>
    <div class="rules-layout">
      <section class="rule-stack"><div class="section-head"><p class="eyebrow">Priority order</p>
        <h2>{len(rules)} routing rules</h2></div>{rows}</section>
      <aside class="rule-composer">
        <p class="eyebrow">Advanced lesson</p><h2>Create a rule directly.</h2>
        <form method="post" action="/rules/add" class="vertical-form">
          {_csrf(csrf_token)}
          <label>Rule name<input name="name" maxlength="100" required placeholder="shop-support-subject"></label>
          <label>Inspect field<select name="field">
            <option value="sender_email">Exact sender address</option>
            <option value="sender_domain">Sender domain</option>
            <option value="subject">Subject</option><option value="body">Body preview</option>
          </select></label>
          <label>Regular expression<input name="pattern" maxlength="500" required placeholder="ticket|case|support"></label>
          <div class="form-grid">
            <label>Category<select name="category">{_category_options('personal')}</select></label>
            <label>Destination<input name="destination" maxlength="255" required value="Inbox"></label>
          </div>
          <label>Priority <span class="hint">lower runs first</span><input type="number" name="priority" value="100" min="-10000" max="10000"></label>
          <button class="button button--ink" type="submit">Create owner rule</button>
        </form>
      </aside>
    </div>"""
    return layout(
        title="Teaching rules",
        active="rules",
        body=body,
        summary=summary,
        dry_run=dry_run,
        notice=notice,
        error=error,
    )


def _rule_row(rule: dict[str, object], csrf_token: str) -> str:
    enabled = bool(rule.get("enabled"))
    next_enabled = "false" if enabled else "true"
    state = "active" if enabled else "paused"
    return f"""<article class="rule-row rule-row--{state}">
      <div class="rule-priority">{int(rule.get('priority', 100)):03d}</div>
      <div><div class="rule-title"><h3>{_h(rule.get('name'))}</h3><span>{state}</span></div>
        <code>{_h(rule.get('field'))} / {_h(rule.get('pattern'))} /</code>
        <p>{_category_badge(rule.get('category') or 'keep category')} <span aria-hidden="true">→</span> <strong>{_h(rule.get('destination'))}</strong></p>
      </div>
      <form method="post" action="/rules/toggle">{_csrf(csrf_token)}
        <input type="hidden" name="rule_id" value="{int(rule['id'])}">
        <input type="hidden" name="enabled" value="{next_enabled}">
        <button class="button button--quiet" type="submit">{'Pause' if enabled else 'Enable'}</button>
      </form>
    </article>"""


def audit_page(
    *,
    decisions: list[dict[str, object]],
    summary: dict[str, object],
    dry_run: bool,
    notice: str = "",
    error: str = "",
) -> str:
    rows = "".join(
        f"""<tr><td><span class="ledger-id">{int(item['id']):04d}</span></td>
        <td><a href="/messages/{int(item['message_id'])}">{_h(item.get('subject') or '(no subject)')}</a>
          <small>{_h(item.get('sender_email'))}</small></td>
        <td>{_h(item.get('action'))}</td><td><span class="ledger-status">{_h(item.get('status'))}</span></td>
        <td>{_h(item.get('destination') or '—')}</td><td>{_h(item.get('reason'))}</td>
        <td><time>{_h(item.get('created_at'))}</time></td></tr>"""
        for item in decisions
    )
    if not rows:
        rows = '<tr><td colspan="7">No decisions have been recorded yet.</td></tr>'
    body = f"""
    <header class="page-head"><div><p class="eyebrow">Append-only operational history</p>
      <h1>The decision ledger.</h1><p class="lede">Classification, proposed routes, notifications, and your reviews remain inspectable.</p></div></header>
    <section class="ledger-wrap"><table class="ledger"><thead><tr><th>ID</th><th>Message</th><th>Action</th>
      <th>Status</th><th>Destination</th><th>Reason</th><th>Time</th></tr></thead><tbody>{rows}</tbody></table></section>"""
    return layout(
        title="Decision ledger",
        active="audit",
        body=body,
        summary=summary,
        dry_run=dry_run,
        notice=notice,
        error=error,
    )


def setup_page(
    *,
    summary: dict[str, object],
    csrf_token: str,
    settings: object,
    credentials_present: bool,
    env_path: str,
    dry_run: bool,
    notice: str = "",
    error: str = "",
) -> str:
    credential_label = "Stored locally" if credentials_present else "Not configured"
    body = f"""
    <header class="page-head"><div><p class="eyebrow">Local connection</p><h1>Connect the mailroom.</h1>
      <p class="lede">Use the generated IMAP credentials from Proton Bridge—not your Proton account password.</p></div></header>
    <div class="setup-grid">
      <section class="connection-form">
        <div class="section-head"><p class="eyebrow">Proton Mail Bridge</p><h2>{credential_label}</h2></div>
        <form method="post" action="/setup" class="vertical-form" autocomplete="off">
          {_csrf(csrf_token)}
          <label>Bridge IMAP username<input name="username" maxlength="500" required autocomplete="off"></label>
          <label>Bridge IMAP password<input type="password" name="password" maxlength="2000" required autocomplete="new-password"></label>
          <label>Default classifier<select name="classifier">
            <option value="ollama"{_selected('ollama', getattr(settings, 'classifier', ''))}>Gemma 4 via Ollama</option>
            <option value="heuristic"{_selected('heuristic', getattr(settings, 'classifier', ''))}>Fast deterministic fallback</option>
          </select></label>
          <button class="button button--ink" type="submit">Save local connection</button>
        </form>
        <p class="privacy-note">Saved to <code>{_h(env_path)}</code> with owner-only file permissions. The UI never displays the password again.</p>
      </section>
      <aside class="system-sheet">
        <p class="eyebrow">Current posture</p>
        <dl>
          <div><dt>Bridge endpoint</dt><dd>{_h(getattr(settings, 'imap_host', ''))}:{_h(getattr(settings, 'imap_port', ''))}</dd></div>
          <div><dt>Mailbox</dt><dd>{_h(getattr(settings, 'imap_mailbox', 'INBOX'))}</dd></div>
          <div><dt>Local model</dt><dd>{_h(getattr(settings, 'ollama_model', ''))}</dd></div>
          <div><dt>Mailbox mutation</dt><dd>{'Disabled' if dry_run else 'Explicitly enabled'}</dd></div>
          <div><dt>Notification channel</dt><dd>{_h(getattr(settings, 'notification_mode', 'none'))}</dd></div>
          <div><dt>SMTP</dt><dd>Absent by construction</dd></div>
        </dl>
        <div class="boundary-note"><strong>Network boundary</strong><p>This POC binds only to loopback. Unraid exposure will require authentication and a separate deployment review.</p></div>
      </aside>
    </div>"""
    return layout(
        title="Connection",
        active="setup",
        body=body,
        summary=summary,
        dry_run=dry_run,
        notice=notice,
        error=error,
    )


def not_found_page(*, summary: dict[str, object], dry_run: bool) -> str:
    body = """<section class="empty-state"><span class="empty-glyph">404</span>
      <p class="eyebrow">Misrouted</p><h1>This page is not in the mailroom.</h1>
      <a class="button button--ink" href="/">Return to review queue</a></section>"""
    return layout(
        title="Not found",
        active="",
        body=body,
        summary=summary,
        dry_run=dry_run,
    )
