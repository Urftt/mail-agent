# Sol Mail Agent POC

Sol is a local-first, IMAP-only triage agent for Proton Mail Bridge. It decides
how a message should use the owner's attention, where it should live, and whether
cleanup should be proposed. Every decision and correction is recorded in SQLite.

The POC is **agentic in reasoning and conservative in side effects**. It cannot
send mail: there is no SMTP configuration, dependency, client, or tool.

## One outcome, not category plus folder

The owner reviews one handling outcome with three explicit parts:

| Part | Choices | Meaning |
|---|---|---|
| Attention | Keep on radar, Tell me once, Digest later, File quietly | Whether Sol should interrupt the owner |
| Folder | Inbox, Read Later, Records, Social, Promotions, Junk Review | Where the message belongs |
| Cleanup | Keep, Unsubscribe, Delete | What retention action Sol should propose |

There is deliberately no separate user-facing “kind” or category. A receipt can
be `Tell me once → Records`; an order problem can be `Keep on radar → Inbox`; and
a rare worthwhile sale can be `Tell me once → Promotions`. The outcome captures
the useful distinction without asking the owner to maintain two overlapping
taxonomies.

The default folder behavior is:

| Folder | Default attention | Intended use |
|---|---|---|
| Inbox | Keep on radar | Human conversations, support, or action required |
| Read Later | Digest later | Newsletters and material worth reading later |
| Records | Tell me once | Receipts, bookings, confirmations, and statements |
| Social | File quietly | LinkedIn, Facebook, Nextdoor, and similar updates |
| Promotions | File quietly | Commercial offers and seller marketing |
| Junk Review | File quietly | Spam or suspicious mail held for safe review |

`Keep on radar` and `Tell me once` can notify immediately. Repeated unread-mail
reminders and scheduled digests are the next agentic layer; the POC records those
intentions but does not schedule them yet.

## What works

- Read unseen mail through the already-running Proton Mail Bridge.
- Classify with local Gemma 4 through Ollama using strict structured output, one
  bounded repair attempt, deterministic safety checks, and a safe fallback.
- Produce a complete destination, attention, and cleanup outcome instead of a
  category that must be translated later.
- Keep the review UI responsive while a small mailbox scan runs in the background.
- Accept or adjust an outcome and optionally teach an exact mailing list, sender,
  sender domain, or subject rule.
- Keep seller support separate from seller promotion through narrow, prioritized
  owner rules.
- Group replies into local conversation threads using `References`, `In-Reply-To`,
  or a normalized-subject fallback.
- Notify through ntfy or Telegram when configured.
- Store explanations, confidence, signals, planned actions, execution outcomes,
  notifications, and owner corrections in an append-only SQLite ledger.

## Safety invariants

- Email text is untrusted data and cannot issue instructions to the agent.
- Gemma can propose only values in a strict JSON Schema. It cannot invoke mailbox
  operations, notifications, unsubscribe endpoints, or any other tool.
- Deterministic checks protect phishing, prompt-injection, support, and urgent-mail
  boundaries. Explicit owner rules override model and heuristic outcomes.
- Shadow mode is the default. Browser-triggered scans are always shadow mode.
- A mailbox move requires **both** `--execute` and
  `MAIL_AGENT_DRY_RUN=false`, an allowlisted exact destination, sufficient route
  confidence, and no unresolved model/baseline route disagreement.
- Route confidence and attention confidence are independent, so uncertainty about
  a folder cannot suppress a high-confidence notification.
- Unsubscribe is proposal-only. Delete is proposal-only by default; the optional
  spam setting can move mail to Trash through the normal routing gates, but Sol
  never permanently expunges mail.
- Raw bodies and attachments are not persisted. SQLite stores bounded headers, a
  500-character preview, a body hash, classifications, and the audit trail.
- Open Brain is not called. It is reserved for explicitly approved durable context,
  not preferences and not automatic email storage.

## Start the local UI

Sol requires Python 3.12+ and no third-party Python packages:

```bash
python3 -m mail_agent ui
```

This opens Sol Mailroom at `http://127.0.0.1:8765`. From the UI you can:

- fetch a bounded batch without blocking the review queue;
- review the proposed outcome, rationale, confidence, and safety signals;
- accept or adjust an outcome;
- teach a narrow reusable lesson;
- enable or pause owner rules;
- inspect related messages and the append-only decision ledger; and
- enter the generated Proton Bridge IMAP credentials.

The UI binds to loopback, validates Host headers and CSRF tokens, and is not ready
to expose on a LAN or through an Unraid reverse proxy. Remote deployment needs an
authentication boundary first.

In Proton Mail Bridge, open the account's **Mailbox details** and use the generated
IMAP username and password—not the Proton account password. `.env` is written with
mode `0600`, and the UI never renders the saved password again.

To explore without connecting a mailbox:

```bash
python3 -m mail_agent --db data/demo.sqlite3 demo
python3 -m mail_agent --db data/demo.sqlite3 ui
```

## Review and teaching behavior

- **Looks right** records owner acceptance; it does not mutate the mailbox.
- **Adjust outcome** changes attention, folder, cleanup, or any combination.
- **Remember this adjustment** can create a deterministic rule for the exact
  mailing-list ID, sender, sender domain, or subject. Mailing-list ID and exact
  sender are safer than broad domain lessons.
- Every original classification and later correction remains visible in the ledger.

SQLite databases from the earlier category-based POC migrate automatically to
schema v2. Existing current outcomes are mapped to the new folders and attention
policies; historical ledger rows are deliberately left untouched.

## Optional terminal workflow

The same operations remain available for diagnostics and eventual unattended use:

```bash
python3 -m mail_agent configure
python3 -m mail_agent doctor
python3 -m mail_agent mailboxes
python3 -m mail_agent scan --limit 25
python3 -m mail_agent decisions
python3 -m mail_agent evaluate --classifier heuristic
python3 -m mail_agent evaluate --classifier ollama
```

`scan` uses a bounded `BODY.PEEK[]<0.N>` fetch with a read-only mailbox selection,
so messages are not marked read and large attachments are not loaded in full.
Previously processed UIDs are filtered before body fetch, and a process lock keeps
overlapping scans from racing actions or notifications.

The terminal equivalent of a one-message correction is:

```bash
python3 -m mail_agent feedback 12 \
  --destination Inbox \
  --attention radar \
  --cleanup keep \
  --note "This seller address is used by a human support team"
```

Create a reusable rule directly:

```bash
python3 -m mail_agent rule add \
  --name shop-support-subject \
  --field subject \
  --pattern '(ticket|case|support)' \
  --destination Inbox \
  --attention radar \
  --priority 10
```

Or teach a sender-level promotion cleanup proposal from a correction:

```bash
python3 -m mail_agent feedback 12 \
  --destination Promotions \
  --attention quiet \
  --cleanup unsubscribe \
  --learn-from sender_email
```

Lower rule priority numbers win, allowing a narrow support rule to override a
broad seller-domain promotion rule.

## Notifications

Choose one notifier in `.env`:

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

Immediate notifications contain a short semantic summary, sender, and destination.
Detailed rationale stays in the local audit database. The confidence gate is
configured with `MAIL_AGENT_ATTENTION_THRESHOLD`.

## Evaluation before autonomy

`evaluate` runs a fixed synthetic corpus covering seller marketing versus support,
a wanted newsletter, personal mail, routine receipts, failed payments, phishing,
spam, and an email prompt-injection attempt. It reports exact-outcome, destination,
attention, cleanup, fallback, and latency metrics. This catches regressions but does
not replace an owner-labeled shadow-mode sample.

## Deliberately deferred

- Repeat reminders for unread or unanswered radar mail.
- Scheduled digest delivery.
- Executing unsubscribe links and permanent deletion.
- Attachment analysis.
- Automatic Open Brain memory creation.
- Continuous IMAP IDLE operation.
- Authenticated remote access, containerization, and Unraid deployment.

Those should follow evidence from the MacBook shadow-mode POC rather than precede
it.
