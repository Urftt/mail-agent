# POC architecture decisions

## Product question

Can a local model classify incoming Proton mail accurately enough—and explainably
enough—that the owner trusts it to take progressively stronger triage actions?

The POC optimizes for answering that question through a small human-in-the-loop
mailroom. It does not optimize for maximum autonomy on day one.

## Flow

```mermaid
flowchart LR
    U["Loopback web UI\nreview + teach"] --> I["Read-only bounded ingest\nBODY.PEEK partial"]
    B["Proton Mail Bridge\nlocal IMAP only"] --> I
    I --> T["Thread extraction"]
    T --> M["Gemma 4 structured output + heuristic baseline"]
    M --> G["Importance guards + narrow owner rules"]
    G --> R["Owner category-to-destination memory"]
    R --> P["Deterministic policy gate"]
    P --> A["SQLite audit trail"]
    P -. "allowlisted later" .-> X["Mailbox move"]
    P -. "important only" .-> N["ntfy / Telegram"]
    A --> F["Corrections, category routes, and narrow rules"]
    A --> U
    U --> F
    F --> G
```

## Decisions

1. **Python standard library only.** The POC has no package-install or container
   dependency and maps cleanly to a future Linux VM.
2. **Bridge through local IMAP.** Proton encryption is terminated by Bridge; the
   agent receives decrypted mail locally. SMTP is absent by construction.
3. **SQLite is the system of record.** It holds owner feedback, category destination
   memory, narrow correction rules, and an append-only action trail. It does not
   hold complete message bodies. Category answers “what is it?”; destination answers
   “where do I want it?” and can be corrected independently.
4. **Model suggests semantics, guards control importance, policy controls effects.**
   Gemma receives an explicit JSON Schema and one bounded schema-repair attempt; it
   cannot invoke mailbox operations. Deterministic guards correct known model
   importance failures, then a typed policy decides notification and routing. Route
   confidence and importance confidence are tracked separately.
5. **Rules outrank the model.** Explicit owner corrections are deterministic and
   can distinguish support from marketing using prioritized narrow rules.
6. **Open Brain is outside the automatic loop.** A future memory candidate should
   summarize durable context across a thread and require explicit promotion.
7. **Reversibility before autonomy.** Moving to review folders can be enabled after
   evaluation. Permanent deletion and unsubscribe require separate designs.
8. **External effects are serialized and pre-audited.** A process lock prevents
   overlapping scans; pending audit rows are committed before moves or notifications.
9. **No broad expunge fallback.** Routing requires IMAP `UID MOVE`. If Bridge ever
   refuses it, execution stops rather than issuing a mailbox-wide `EXPUNGE`.
10. **Disagreement needs owner resolution.** A model/baseline category disagreement
    can be observed in shadow mode but cannot execute, even if thresholds are lowered;
    a matching explicit owner rule may resolve it.
11. **The POC UI is local and shadow-only.** The standard-library web server binds
    only to loopback, validates Host headers and CSRF tokens, and applies a restrictive
    browser security policy. Its scan action runs in one background worker with a
    polled progress endpoint, never requests mailbox mutation, and rejects overlapping
    scans. An
    authenticated deployment boundary is required before exposing it from Unraid.

## Promotion criteria

Before enabling mailbox moves, evaluate a labeled sample and require:

- No important mail routed away from Inbox during the evaluation window.
- No support conversation routed as marketing due solely to sender domain.
- Every proposed move has a clear rationale and confidence.
- Reprocessing is idempotent and notifications are not duplicated.
- The correction workflow changes subsequent classifications predictably.
