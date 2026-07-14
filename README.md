# Sol Mail Agent POC

A local-first, IMAP-only triage agent for Proton Mail Bridge. It classifies unseen
mail, explains each decision, proposes or performs allowlisted routing, optionally
notifies on important mail, and stores an auditable learning history in SQLite.

The POC is intentionally **agentic in reasoning and conservative in side effects**.
It cannot send mail: there is no SMTP configuration, dependency, client, or tool.

## What works

- Read unseen mail through the already-running Proton Mail Bridge.
- Classify with local Gemma 4 through Ollama using structured output, one bounded
  repair attempt, and a deterministic fallback.
- Distinguish marketing, newsletters, transactions, support, personal, important,
  spam, suspicious, and unknown mail.
- Plan routing in shadow mode without touching the mailbox.
- Record message metadata, explanations, confidence, signals, planned actions,
  execution outcomes, and notifications in SQLite.
- Correct category and destination independently. Remember a category's default
  destination separately from narrow sender/domain/subject exceptions.
- Group replies into local conversation threads using `References`, `In-Reply-To`,
  or a normalized subject fallback.
- Notify through ntfy or Telegram when configured.
- Review classifications and evidence in a lightweight local web interface.
- Accept decisions, adjust either field, and promote selected adjustments into a
  category route or an exact sender, domain, or subject rule without the terminal.

## Safety invariants

- Email text is untrusted data and cannot issue instructions to the agent.
- Ollama is given a strict JSON Schema; malformed semantic output gets one repair
  attempt, then falls back safely. Categories still map through trusted code.
- Gemma proposes semantic category; deterministic guards decide security/support
  importance, and explicit owner rules override both.
- Shadow mode is the default.
- Mailbox mutation requires **both** `--execute` and
  `MAIL_AGENT_DRY_RUN=false`.
- A destination must also be named in `MAIL_AGENT_ALLOWED_DESTINATIONS`.
- Executed routes must meet `MAIL_AGENT_ROUTE_THRESHOLD`; model/heuristic
  disagreement is blocked until an explicit owner rule resolves it.
- Route confidence and importance confidence are separate, so uncertainty about
  a folder cannot suppress a deterministic important-mail alert.
- Spam goes to review by default. Permanent deletion is not implemented.
- Unsubscribe is not implemented in v1 because it is an external side effect and
  malicious messages can forge unsubscribe links.
- Raw bodies and attachments are not persisted. SQLite stores headers, a
  500-character preview, a body hash, classifications, and the audit trail.
  Header count/value sizes are bounded and unsubscribe tokens are reduced to
  presence-only before persistence.
- Open Brain is not called. It is reserved for later, explicitly approved durable
  context—not preferences and not automatic email storage.

## Start the local UI

Requires Python 3.12+ and no third-party Python packages.

```bash
python3 -m mail_agent ui
```

This opens Sol Mailroom at `http://127.0.0.1:8765`. It is a server-rendered,
dependency-free UI for:

- starting a small unseen-message scan that continues in the background while the
  review queue remains usable, with live progress and automatic refresh;
- reviewing category, proposed destination, rationale, confidence, and signals;
- accepting or correcting a decision;
- optionally teaching a category destination or an exact sender, domain, or
  subject rule;
- enabling and pausing owner rules;
- inspecting the append-only decision ledger and related-message context; and
- entering the generated Proton Bridge IMAP credentials.

The UI binds to loopback only and validates Host headers and CSRF tokens. It is
not ready to expose on a LAN or through an Unraid reverse proxy; remote deployment
needs authentication first. Browser-triggered scans are always shadow-mode scans,
even if mailbox routing has separately been enabled in `.env`.

To explore the interface without connecting a mailbox, seed the synthetic demo:

```bash
python3 -m mail_agent --db data/demo.sqlite3 demo
python3 -m mail_agent --db data/demo.sqlite3 ui
```

In Proton Mail Bridge, open the account's **Mailbox details** and enter the
generated IMAP username and password on the UI's **Connection** screen. Do not use
the Proton account password. `.env` is written with mode `0600`, and the UI never
renders the saved password again.

Category and destination are separate decisions: category describes what the mail
is, while destination describes where the owner wants it. A review may change one,
both, or neither.

The review actions are intentionally precise:

- **Looks right** records owner acceptance; it does not mutate the mailbox.
- **Adjust / teach** pre-fills both values and records whichever adjustment is
  needed. A lesson can apply only to that message, become the default destination
  for that category, or become a narrow deterministic future-mail rule.
- Original classifications and subsequent owner reviews remain in the audit trail.

## Optional terminal workflow

The same operations remain available as CLI commands for diagnostics, evaluation,
and eventual unattended operation:

```bash
python3 -m mail_agent configure
python3 -m mail_agent doctor
python3 -m mail_agent demo --classifier ollama
python3 -m mail_agent evaluate --classifier heuristic
python3 -m mail_agent evaluate --classifier ollama
```

The terminal password prompt is hidden, so the secret does not enter shell history.
If you edit `.env` manually, preserve its private permissions:

```bash
chmod 600 .env
```

Then list folders and run a read-only scan:

```bash
python3 -m mail_agent mailboxes
python3 -m mail_agent scan --limit 25
python3 -m mail_agent decisions
```

`scan` uses a bounded `BODY.PEEK[]<0.N>` fetch with a read-only mailbox selection,
so messages are not marked read and unexpectedly large attachments are not loaded
in full. Previously processed UIDs are filtered before body fetch; older unseen mail
therefore cannot be starved by a fixed scan limit. A process lock prevents two scans
from sending duplicate notifications or racing mailbox actions.

## Teach routing

The UI is the primary teaching workflow. The equivalent terminal command records a
correction without making a broad rule:

```bash
python3 -m mail_agent feedback 12 \
  --category support \
  --destination Support \
  --note "This seller address is used by a human support team"
```

Create a rule directly:

```bash
python3 -m mail_agent rule add \
  --name shop-support-subject \
  --field subject \
  --pattern '(ticket|case|support)' \
  --category support \
  --destination Support \
  --priority 10
```

Lower priority numbers win. This lets a narrow support rule override a broad
seller-domain marketing rule, which is essential when one company sends both.

To turn a correction into an exact sender/domain/subject rule:

```bash
python3 -m mail_agent feedback 12 \
  --category marketing \
  --destination Marketing \
  --learn-from sender_email
```

## Notifications

Choose one in `.env`:

```dotenv
MAIL_AGENT_NOTIFICATION_MODE=ntfy
MAIL_AGENT_NTFY_URL=https://your-ntfy.example/topic
```

or:

```dotenv
MAIL_AGENT_NOTIFICATION_MODE=telegram
MAIL_AGENT_TELEGRAM_BOT_TOKEN=...
MAIL_AGENT_TELEGRAM_CHAT_ID=...
```

Notifications include only sender, subject, category, and confidence. Detailed
rationale stays in the local audit database.

## Deliberately deferred

- Automatic unsubscribe and permanent deletion.
- Attachment analysis.
- Automatic creation of Open Brain memories.
- Continuous IMAP IDLE operation.
- Authenticated remote access and Unraid deployment.

Those should follow evidence from shadow-mode accuracy, not precede it.

## Evaluation before autonomy

`evaluate` runs a fixed synthetic corpus covering seller marketing versus support,
a wanted newsletter, personal mail, a failed payment, phishing, spam, and an email
prompt-injection attempt. It reports category/importance accuracy, fallback use,
and CPU latency. This is a smoke test, not a substitute for a private owner-labeled
mail sample; its main purpose is catching regressions and unsafe model behavior.
