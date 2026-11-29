# SKILLS.md: repeatable tasks

## Add a metric
1. Add its measures and formula to `config/semantic.yaml` with a one-line `says` definition bankers agreed to.
2. Add a truth computation in `src/lgc/world/truth.py` written independently, and a test that the two agree.
3. Run `python -m pytest -q`.

## Turn banker corrections into tests
`lgc lab pilot` rebuilds `data/evals/corrections.jsonl` from the pilot. In production the same `Case` format takes
the corrected answer from the banker; append it, rerun the paired comparison before any model or prompt change.

## Judge a change: better or just different?
Run the old and new assistant on the same eval cases and call `evals.harness.paired(new, old)`. Read the interval
and the flips, not the headline accuracy. Check `standardised(...)` when the question mix changed.

## Change which model answers what
Edit nothing by hand: rerun `lgc lab pilot`. Routing picks, per question type, the cheapest model within
`routing.max_accuracy_loss` of the best, and keeps types with fewer than `min_cases_per_type` cases on the
strongest model.

## Connect Copilot (or any MCP client)
Run `lgc mcp --db <books.sqlite>`; see `docs/copilot-and-azure.md`.

## Check the held-out lock
`lgc lock check`. A mismatch means the engine changed after the held-out run: say so, do not re-lock.
