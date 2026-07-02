# mail-agent

Agentic triage for a Proton Mail inbox. It classifies incoming mail with a
local LLM, notifies you about mail that matters, and queues junk deletion and
marketing unsubscribes for your approval. It **never sends mail** — by design
there is no SMTP anywhere in this codebase.

Everything runs locally: Proton Mail Bridge for IMAP, Ollama for inference,
SQLite for memory. No mail content ever leaves your machine.

## How it decides

```
new mail ──► corrections (your word, wins) ──► LLM classifier (Gemma, local)
                                                      │
                              deterministic policy layer + sender memory
                                                      │
              ┌───────────────────┬───────────────────┴───┬──────────────────┐
              ▼                   ▼                       ▼                  ▼
        label ai-*          notify (ntfy)          queue delete      queue unsubscribe
     (--live-labels          (personal/work/       (junk, high      (RFC 8058 one-click
      only, else dry-run)     account, urgent)      confidence)       header only)
                                                          │
                                            `mail-agent review` — nothing
                                            destructive runs without your approval
```

The LLM only classifies (`category`, `urgent`, `confidence`, `reason` —
grammar-constrained JSON). A deterministic policy layer owns every action
decision: small local models are solid classifiers and flaky tool-callers.

Memory (SQLite): every decision is logged, per-sender reputation accumulates,
and `mail-agent correct` teaches it per-sender categories that permanently
override the model. Rejecting a queued action makes the agent back off
destructive suggestions for that sender.

## Autonomy tiers (trust ladder)

1. **Dry-run** (default): classify, log, notify. Mailbox untouched.
2. **`--live-labels`**: also applies `ai-*` labels via Bridge so you can judge
   its work inside Proton Mail.
3. **Review queue**: deletes and unsubscribes always stop here —
   `mail-agent review approve/reject <id>`. Deletes re-verify the Message-ID
   before touching anything and go to Trash, never permanent deletion.
   Unsubscribes only ever use the RFC 8058 one-click header (an
   authenticated-by-design HTTPS POST), never links in the mail body.

## Setup

Requirements: [Proton Mail Bridge](https://proton.me/mail/bridge) (paid plan)
running and logged in, [Ollama](https://ollama.com) with the model pulled, and
[uv](https://docs.astral.sh/uv/).

```sh
ollama pull gemma4:e4b-it-qat
cp .env.example .env   # fill in the Bridge IMAP credentials
uv sync
```

## Use

```sh
uv run mail-agent web                 # review UI on http://127.0.0.1:8765 — the comfortable way
uv run mail-agent run                 # triage mail that arrived since last run
uv run mail-agent run --recent 25    # (re)triage the last 25 messages
uv run mail-agent run --live-labels  # same, but actually apply ai-* labels
uv run mail-agent decisions           # audit recent classifications
uv run mail-agent review              # list queued deletes/unsubscribes
uv run mail-agent review approve 3 4  # execute queued actions
uv run mail-agent review reject 5     # dismiss + teach the agent to back off
uv run mail-agent review reject --sender jobs-listings@linkedin.com
uv run mail-agent correct spam@example.com junk
uv run mail-agent stats
```

The web UI (`mail-agent web`) is the same memory with buttons: approve/reject
queued actions (per item or per sender), one-click "teach" corrections on any
decision, and a button to trigger a triage run. Loopback only, zero JS.

Set `NTFY_TOPIC` in `.env` to get push notifications via [ntfy](https://ntfy.sh);
without it, notifications print to the console.

## Deployment target

POC runs on a MacBook. Production: Unraid (16GB RAM, no GPU) with Bridge in
Docker (`shenxn/protonmail-bridge-docker`), Ollama CPU-only, and this agent on
a timer. `num_ctx` is capped at 4096 to keep the KV cache inside that budget.
