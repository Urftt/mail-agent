# POC architecture decisions

## Product question

Can a local model decide how incoming Proton mail should use the owner's attention
accurately and explainably enough that progressively stronger triage can be trusted?

The POC answers that through a small human-in-the-loop mailroom. It does not optimize
for maximum autonomy on day one.

## Flow

```mermaid
flowchart LR
    U["Loopback web UI\nreview + teach"] --> I["Read-only bounded ingest\nBODY.PEEK partial"]
    B["Proton Mail Bridge\nlocal IMAP only"] --> I
    I --> T["Thread extraction"]
    T --> M["Gemma 4 structured outcome\n+ heuristic baseline"]
    M --> G["Safety guards + narrow owner rules"]
    G --> O["Attention + folder + cleanup"]
    O --> P["Deterministic policy gate"]
    P --> A["SQLite audit trail"]
    P -. "allowlisted later" .-> X["Mailbox move"]
    P -. "radar / once" .-> N["ntfy / Telegram"]
    A --> F["Corrections + narrow outcome rules"]
    A --> U
    U --> F
    F --> G
```

## Decisions

1. **Python standard library only.** The POC has no package-install or container
   dependency and maps cleanly to a future Linux VM.
2. **Bridge through local IMAP.** Proton encryption is terminated by Bridge; the
   agent receives decrypted mail locally. SMTP is absent by construction.
3. **SQLite is the system of record.** It holds current outcomes, owner feedback,
   deterministic rules, and an append-only action trail. It does not hold complete
   message bodies.
4. **There is one user-facing outcome.** The owner chooses attention, destination,
   and optional cleanup. A separate semantic category added review work without
   controlling behavior, so schema v2 removes it from the application model.
5. **The model proposes; policy controls effects.** Gemma receives an explicit JSON
   Schema and one bounded schema-repair attempt. It cannot invoke mailbox actions.
   Deterministic guards protect known safety boundaries before typed policy decides
   notifications and routing.
6. **Attention confidence is independent.** Route uncertainty cannot suppress a
   high-confidence radar/once notification. Model/baseline disagreement lowers the
   affected confidence independently.
7. **Rules outrank the model.** Owner corrections become complete deterministic
   outcomes and can distinguish seller support from seller promotions. Exact list
   IDs and senders are preferred to broad domains.
8. **Open Brain is outside the automatic loop.** A future memory candidate should
   summarize durable context across a thread and require explicit promotion.
9. **Reversibility before autonomy.** Moving to review folders can be enabled after
   evaluation. Unsubscribe and deletion remain proposals by default; permanent
   expunge is absent.
10. **External effects are serialized and pre-audited.** A process lock prevents
    overlapping scans; pending audit rows are committed before moves or notifications.
11. **No broad expunge fallback.** Routing requires IMAP `UID MOVE`. If Bridge ever
    refuses it, execution stops rather than issuing a mailbox-wide `EXPUNGE`.
12. **Route disagreement needs owner resolution.** A model/baseline destination
    disagreement is observable in shadow mode but cannot execute. A matching owner
    rule can resolve it.
13. **The POC UI is local and shadow-only.** The standard-library server binds only
    to loopback, validates Host headers and CSRF tokens, and runs one background scan
    worker. Authenticated deployment is required before Unraid exposure.
14. **Old data migrates without rewriting history.** Schema v2 maps current legacy
    destinations to the new folder set and derives attention/cleanup. Append-only
    ledger rows retain their original vocabulary for audit integrity.

## Promotion criteria

Before enabling mailbox moves, evaluate an owner-labeled sample and require:

- No radar-worthy or once-worthy mail silently suppressed during the evaluation.
- No support conversation treated as promotion solely because of sender domain.
- Routine receipts and confirmations consistently use Records + Tell me once.
- Every proposed move or cleanup action has a clear rationale and confidence.
- Reprocessing is idempotent and immediate notifications are not duplicated.
- Corrections change subsequent outcomes narrowly and predictably.
