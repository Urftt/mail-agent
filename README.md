# mail-agent

Agentic triage agent for **Proton Mail**. It classifies incoming mail, flags what's
important, junks the obvious, and helps unsubscribe from marketing lists.

**It only ever does triage — it never sends mail.**

## Design at a glance

- **Mail access:** Proton Mail Bridge (paid Proton plan required) exposes localhost IMAP.
  Mac Bridge app for the POC; Docker on an Unraid server for production.
- **Brain:** Gemma 4 E4B via [Ollama](https://ollama.com), running locally (CPU-only, ~16GB box).
- **Autonomy:** *shadow mode* first — labels everything (`ai/important`, `ai/junk`,
  `ai/newsletter`, …) and queues destructive actions (delete / unsubscribe) for review.
  Categories graduate to auto-execute as trust is built.
- **Memory:** local SQLite (sender reputation, your corrections).
- **Notifications:** pluggable (ntfy / Telegram / Pushover — TBD).

## Status

Milestone 3 — agentic loop + memory (shadow / local-only). The agent fetches new
mail, recalls sender reputation from SQLite, classifies, decides intended actions,
and logs everything. Nothing is executed against the mailbox yet.

```sh
uv run python scripts/triage_run.py              # triage new mail since last run
uv run python scripts/triage_run.py --recent 25  # re-runnable: most recent 25
```

## Setup

1. Install Proton Mail Bridge and sign in:
   ```sh
   brew install --cask proton-mail-bridge
   ```
   Open it, sign in, and let it sync. In the app, open your account → **Mailbox details**
   to find the IMAP host/port, username, and the **Bridge-generated** password.

2. Configure credentials:
   ```sh
   cp .env.example .env
   # edit .env with your Bridge IMAP details (.env is git-ignored)
   ```

3. Install deps and run the connection smoke test:
   ```sh
   uv sync
   uv run python scripts/check_connection.py
   ```
   You should see your folder list and an INBOX message count.

## Roadmap

1. **Plumbing** — Bridge + IMAP connection (this milestone).
2. **Classifier** — Gemma 4 labels each new mail into categories (read + label only).
3. **Agentic loop** — Pydantic AI tools + policy layer (shadow mode) + SQLite memory.
4. **Review queue + notifier** — approve/reject destructive intents; corrections feed memory.
5. **Containerize** — package for Unraid; graduate trusted categories to auto-execute.
