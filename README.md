# Sol Mail Agent POC

A local-first, IMAP-only triage agent for Proton Mail Bridge. It classifies unseen
mail, explains each decision, proposes or performs allowlisted routing, optionally
notifies on important mail, and stores an auditable learning history in SQLite.

The POC is intentionally **agentic in reasoning and conservative in side effects**.
It cannot send mail: there is no SMTP configuration, dependency, client, or tool.

## What works

- Read unseen mail through the already-running Proton Mail Bridge.
- Classify with local Gemma 4 through Ollama, with a deterministic fallback.
- Distinguish marketing, newsletters, transactions, support, personal, important,
  spam, suspicious, and unknown mail.
- Plan routing in shadow mode without touching the mailbox.
- Record message metadata, explanations, confidence, signals, planned actions,
  execution outcomes, and notifications in SQLite.
- Correct decisions and turn selected corrections into prioritized routing rules.
- Group replies into local conversation threads using `References`, `In-Reply-To`,
  or a normalized subject fallback.
- Notify through ntfy or Telegram when configured.

## Safety invariants

- Email text is untrusted data and cannot issue instructions to the agent.
- Model output is schema-checked and mapped to fixed categories.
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

## Run it

Requires Python 3.12+ and no third-party Python packages.

```bash
python3 -m mail_agent configure
python3 -m mail_agent doctor
python3 -m mail_agent demo
python3 -m mail_agent demo --classifier ollama
python3 -m mail_agent evaluate --classifier heuristic
python3 -m mail_agent evaluate --classifier ollama
```

In Proton Mail Bridge, open the account's **Mailbox details** and give `configure`
the generated IMAP username and password. Do not use the Proton account password.
The password prompt is hidden, the value does not enter shell history, and `.env`
is written with mode `0600`. If you edit the file manually, preserve that mode:

```bash
chmod 600 .env
```
Then list folders and run the read-only scan:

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

Record a correction without making a broad rule:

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
- A dashboard and approval queue.
- Automatic creation of Open Brain memories.
- Continuous IMAP IDLE operation and Unraid deployment.

Those should follow evidence from shadow-mode accuracy, not precede it.

## Evaluation before autonomy

`evaluate` runs a fixed synthetic corpus covering seller marketing versus support,
a wanted newsletter, personal mail, a failed payment, phishing, spam, and an email
prompt-injection attempt. It reports category/importance accuracy, fallback use,
and CPU latency. This is a smoke test, not a substitute for a private owner-labeled
mail sample; its main purpose is catching regressions and unsafe model behavior.
