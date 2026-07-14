# Local Gemma 4 POC benchmark

Environment: macOS POC, Ollama, `gemma4:e4b-it-qat`, CPU-oriented local execution.
Corpus: eight synthetic boundary cases; no personal mailbox data.

## Observed results

| Configuration | Cases | Category accuracy | Importance accuracy | Mean latency |
|---|---:|---:|---:|---:|
| Raw Gemma output | 8 | 100% | 62.5% | 19.1 s/mail |
| Gemma + first deterministic guards | 8 | 100% | 87.5% | 19.8 s/mail |
| Personal-mail guard, targeted rerun | 1 | 100% | 100% | 23.5 s/mail |
| Final hardened safety rerun | 3 | 100% | 100% | 18.9 s/mail |
| Structured-output compatibility smoke test | 1 | 100% | 100% | 30.5 s/mail |
| Deterministic fallback | 8 | 100% | 100% | <1 ms/mail |

The synthetic corpus is deliberately small, so these percentages are engineering
signals rather than product-quality claims. The useful finding is qualitative:
Gemma was excellent at semantic category selection, but its raw `important` boolean
was inconsistent. It over-notified a routine support reply and a casual dinner
invitation, while under-notifying phishing and prompt-injection messages.

The structured-output smoke test was a single possibly cold run, so its latency is
not directly comparable to the multi-case averages. It verifies that the installed
Gemma/Ollama combination accepts the strict JSON Schema without using fallback.

## Decision

- Gemma owns semantic category selection.
- Deterministic guards own notification importance.
- SQLite owner rules override both.
- Route confidence is separate from importance confidence, so uncertainty about a
  folder cannot suppress a deterministic important-mail alert.
- Model/baseline disagreement cannot execute until an owner rule resolves it.
- CPU latency is acceptable for background new-mail triage on the Mac, but must be
  re-benchmarked on the Ryzen 5 5600X before Unraid deployment.

Run the repeatable benchmark with:

```bash
python3 -m mail_agent evaluate --classifier heuristic
python3 -m mail_agent evaluate --classifier ollama
```

Before enabling real moves, replace synthetic confidence with an owner-labeled,
privacy-preserving evaluation set from shadow-mode audit decisions.
