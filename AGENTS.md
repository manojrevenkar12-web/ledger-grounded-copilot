# AGENTS.md

## What this is
A banker's assistant over a commercial client's books, built and measured in a simulated bank book. It answers
questions from the client's ledger (every number checked against a tool result and cited), says "I don't know"
when the books can't answer, tells the banker when something important changes, exposes its tools over MCP for
Copilot, and decides which model handles which job from evals built out of banker corrections.

## Invariants (tests enforce them)
1. `src/lgc/assistant`, `signals`, `evals` and `mcp` never import `lgc.world` or `lgc.lab` and never read
   `config/world.yaml` (`tests/test_invariants.py`). They see the synced books, the metric catalogue, eval labels
   and what models return.
2. Metric definitions live in `config/semantic.yaml`. Models choose a metric and a period; they never write the
   business definition in the production design. Code carries no metric SQL.
3. Every number in an answer must match a tool value within tolerance before it is shown. A draft that fails twice
   is replaced by the tool values (template answer); it is never shown unchecked.
4. A period past a client's last sync, a forecast, or data outside the books is answered with "I can't answer that"
   and the reason. Never a guess.
5. Drafted emails are returned as drafts for the banker to approve. Nothing sends.
6. Held-out worlds are run once (`lgc lab heldout`), locked in `reports/heldout.lock`, and never tuned to.
   `reports/FIRST_RUN.md` is not rewritten.
7. Reports and the README block between `<!-- results:start -->` and `<!-- results:end -->` are generated
   (`lgc lab pilot|dev`, `lgc report`). Do not edit them by hand.

## Commands
- `pip install -e ".[dev]"`
- `python -m pytest -q -m "not pipeline"`: unit, invariant and MCP tests, seconds.
- `python -m pytest -q`: adds a full dev world.
- `lgc lab pilot` (eval sets + routing), `lgc lab dev`, `lgc report`, `lgc lock check`, `lgc ask 7`,
  `lgc mcp --db path/to/books.sqlite`.
- `ruff check src tests`.

## Layout
- `src/lgc/world/`: hidden truth: books, events, questions with answers, simulated model behaviour.
- `src/lgc/assistant/`: semantic layer, tools, answer pipeline, model metering. The product.
- `src/lgc/signals/`: change detection against the client's own history and its industry peers.
- `src/lgc/evals/`: scoring, eval sets, paired bootstrap verdicts, routing.
- `src/lgc/mcp/`: MCP server (JSON-RPC over stdio).
- `src/lgc/lab/`: designs, ablations, reports, held-out lock.
