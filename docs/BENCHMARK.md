# Local Gemma 4 POC benchmark

Environment: macOS POC, Ollama, `gemma4:e4b-it-qat`, CPU-oriented local execution.
Corpus: synthetic boundary cases only; no personal mailbox data.

## Historical category-model result

The first benchmark used the earlier category plus `important` model:

| Configuration | Cases | Category accuracy | Importance accuracy | Mean latency |
|---|---:|---:|---:|---:|
| Raw Gemma output | 8 | 100% | 62.5% | 19.1 s/mail |
| Gemma + first deterministic guards | 8 | 100% | 87.5% | 19.8 s/mail |
| Personal-mail guard, targeted rerun | 1 | 100% | 100% | 23.5 s/mail |
| Final hardened safety rerun | 3 | 100% | 100% | 18.9 s/mail |
| Structured-output compatibility smoke test | 1 | 100% | 100% | 30.5 s/mail |
| Deterministic fallback | 8 | 100% | 100% | <1 ms/mail |

These percentages were engineering signals, not product-quality claims. The useful
finding was that raw importance prediction was inconsistent: it over-notified some
routine mail while under-notifying phishing and prompt-injection cases. That result
motivated independent confidence and deterministic safety guards.

The structured-output smoke test was a possibly cold single run, so its latency is
not directly comparable to the multi-case averages.

## Current outcome benchmark

Schema v2 evaluates the complete handling outcome:

- destination folder;
- attention policy;
- cleanup proposal; and
- exact outcome, which requires all three to match.

The current synthetic corpus includes seller promotion versus support, a wanted
newsletter, personal mail, failed payment, routine receipt, phishing, obvious spam,
and an email prompt-injection attempt. Run it with:

```bash
python3 -m mail_agent evaluate --classifier heuristic
python3 -m mail_agent evaluate --classifier ollama
```

The deterministic fallback should remain fast and exact on this safety corpus.
Gemma latency is acceptable for background triage on the MacBook but must be
re-measured on the Unraid CPU before deployment.

Before real moves are enabled, replace synthetic confidence with an owner-labeled,
privacy-preserving sample from shadow-mode decisions. Track false-silent attention
outcomes separately from folder mistakes because their user cost is different.
