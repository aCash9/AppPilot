# Relevant feature edge cases

Choose cases that apply to the requested flow; avoid unrelated destructive testing.

- Text: empty and whitespace-only; one character; Unicode (`café`, `हिन्दी`, emoji and combining marks), multiline/pasted text. If a documented limit is M, test M−1/M/M+1. With no known limit, exploratory title lengths 32/128/256 and body lengths 1024/4096 are probes, not invented acceptance limits. Record the observed behavior and ask about unspecified expectations.
- Repetition: try two or three rapid submissions/selections where safe; check duplicate records and final state. Stop when side effects are uncertain.
- Navigation: cancel/back, empty/populated results, keyboard overlap, rotate when supported; verify drafts and state according to the feature expectations.
- Persistence: record exact values, terminate/relaunch without clearing data, then compare. This establishes only local relaunch persistence. Cloud persistence and cross-device sync need separate authorized evidence.
- Cleanup: keep a manifest of uniquely prefixed synthetic records. Remove only those through normal UI with deletion authorization, then verify removal. Otherwise report leftovers and a manual cleanup path.
