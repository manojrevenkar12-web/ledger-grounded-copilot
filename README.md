# ledger-grounded-copilot

A relationship manager asks about a client and gets an answer from that client's own books, with every number
traced to ledger lines. When the books can't answer, the assistant says so and why. When something important
changes for a client, it tells the banker first and suggests what to do. Its tools are exposed over MCP, so an
assistant the banker already uses (Microsoft Copilot) can call them.

**Everything is simulated.** A book of commercial clients (wholesale, manufacturing, services, retail,
construction, and healthcare in the held-out worlds) with 24 months of invoices, bills, payroll and balances, and
hidden events: a top customer paying later, a supplier raising prices, one customer growing to dominate revenue,
cash draining, a large new supplier, a shift to foreign-currency sales. Models are simulated too, with error rates
per job, so every design is scored on the same questions and the same model luck against an answer key.

## How it answers

```
banker question ──► parse (small model; unsure → second opinion from the large model)
                      │  metric + period + type, or "not answerable from the books"
                      ▼
                    tools over the semantic layer (config/semantic.yaml, SQL on the synced books)
                      │  value + definition + ledger lines + "synced to" month; stale month → honest no
                      ▼
                    compose (model per question type, learned from evals) ──► structured numbers and names
                      │
                    check every number against the tool values ── fails twice → the tool values themselves
                      ▼
                    answer with metric, period, definition and source; trace with tokens, cost and latency
```

- **Reasoning layer** (`assistant/pipeline.py`): what goes into context is the tool results, not the ledger; the
  type of question decides which tools run; numbers are checked; "I don't know" has three reasons (forecast,
  outside the books, not synced yet).
- **Semantic layer** (`config/semantic.yaml`, `assistant/semantic.py`): revenue, gross margin, operating profit,
  cash, DSO, foreign-currency share, rankings and margin drivers, each with the definition the answer repeats.
- **Evals** (`evals/`): a team-written set and a set built from banker corrections in a pilot; paired bootstrap
  says whether a change is better, worse, or just different; accuracy re-weighted to a fixed question mix.
- **Model choice and token economics**: cost per answer from tokens (system prompt cached after the first call);
  routing picks the cheapest model per question type that is within 2 points of the best.
- **Signals** (`signals/detect.py`): robust z-scores against the client's own last year and filtering of moves the
  whole industry made, with a suggested next step (receivables finance, card programme, FX hedge, ...).
- **MCP server** (`mcp/server.py`): `get_metric`, `compare_periods`, `top_counterparties`,
  `explain_margin_change`, `trace_lines`, `client_signals`, `draft_client_email` (drafts only).

## Results

<!-- results:start -->

Simulated book of 40 commercial clients per world, 600 banker questions each. On the dev worlds the assistant answers **96.2%** right against 79.1% for the status quo, is confidently wrong on **3.7%** of questions (status quo 20.9%), and costs **USD 1.55** per 1,000 answers (status quo 47.76).

### Answers, dev worlds

| Design | Right | Confidently wrong | Needless "I don't know" | Every number checked | USD per 1,000 answers | p95 latency |
|---|---:|---:|---:|---:|---:|---:|
| **Assistant: semantic layer, checked numbers, routed models** | 96.2% | 3.7% | 0.2% | 100.0% | 1.55 | 8.0 s |
| Assistant on the largest model only | 97.4% | 2.6% | 0.0% | 100.0% | 5.61 | 9.0 s |
| Assistant, model writes its own metric definitions (ablation) | 80.9% | 18.9% | 0.2% | 100.0% | 1.62 | 9.4 s |
| Assistant, no second opinion on unsure parses (ablation) | 88.5% | 10.9% | 0.6% | 100.0% | 1.32 | 8.0 s |
| Assistant without the number check (ablation) | 83.9% | 15.9% | 0.2% | 0.0% | 0.96 | 6.7 s |
| Assistant on the smallest model only (cost cut under test) | 88.2% | 11.2% | 0.6% | 100.0% | 0.28 | 4.5 s |
| Status quo: last 12 months of ledger lines in the strongest model's prompt | 79.1% | 20.9% | 0.0% | 0.0% | 47.76 | 5.2 s |

Accuracy by question type (dev):

| Question type | Share of questions | Status quo | assistant | assistant small only | assistant large only |
|---|---:|---:|---:|---:|---:|
| lookup | 34.0% | 91.7% | 96.1% | 90.9% | 98.6% |
| compare | 23.8% | 80.2% | 95.8% | 90.2% | 97.7% |
| ranking | 13.7% | 65.7% | 97.1% | 90.4% | 98.2% |
| ratio | 10.2% | 91.8% | 96.1% | 87.6% | 99.2% |
| explain | 2.1% | 66.5% | 97.1% | 78.7% | 97.1% |
| unanswerable | 13.1% | 63.7% | 95.5% | 75.1% | 91.7% |
| stale | 3.1% | 22.2% | 100.0% | 97.5% | 100.0% |

### Answers, held-out worlds (run once, locked in `reports/heldout.lock`)

New industry (healthcare), twice the share of stale connectors, more colloquial questions, and a harder question mix. The assistant: 94.3% right (93.1% re-weighted to the dev question mix), status quo 77.8%.

| Design | Right | Confidently wrong | Needless "I don't know" | Every number checked | USD per 1,000 answers | p95 latency |
|---|---:|---:|---:|---:|---:|---:|
| **Assistant: semantic layer, checked numbers, routed models** | 94.3% | 5.6% | 0.1% | 100.0% | 1.47 | 8.0 s |
| Assistant on the largest model only | 96.5% | 3.5% | 0.0% | 100.0% | 5.50 | 9.0 s |
| Assistant, model writes its own metric definitions (ablation) | 81.2% | 18.8% | 0.1% | 100.0% | 1.55 | 9.4 s |
| Assistant, no second opinion on unsure parses (ablation) | 85.9% | 13.8% | 0.3% | 100.0% | 1.20 | 8.0 s |
| Assistant without the number check (ablation) | 84.2% | 15.7% | 0.1% | 0.0% | 0.96 | 6.7 s |
| Assistant on the smallest model only (cost cut under test) | 85.8% | 13.9% | 0.3% | 100.0% | 0.27 | 4.5 s |
| Status quo: last 12 months of ledger lines in the strongest model's prompt | 77.8% | 22.2% | 0.0% | 0.0% | 43.16 | 5.2 s |

| Question type | Share of questions | Status quo | assistant | assistant small only | assistant large only |
|---|---:|---:|---:|---:|---:|
| lookup | 27.2% | 94.5% | 95.7% | 89.0% | 97.3% |
| compare | 28.6% | 79.1% | 94.0% | 87.4% | 97.1% |
| ranking | 12.2% | 70.5% | 95.3% | 84.9% | 96.8% |
| ratio | 10.7% | 94.8% | 94.0% | 85.4% | 97.5% |
| explain | 1.1% | 71.2% | 71.2% | 48.5% | 76.5% |
| unanswerable | 14.9% | 60.1% | 91.8% | 77.0% | 94.5% |
| stale | 5.3% | 19.1% | 100.0% | 96.8% | 98.1% |

### Did a cheaper model make it better or just different?

The change under test: run everything on the smallest model, with no second opinion on unsure parses. Same questions, before and after, paired bootstrap 95% interval.

| Evidence | Cases | Accuracy change | 95% interval | Answers that got worse / better | Verdict |
|---|---:|---:|---|---:|---|
| Team-written eval set (clean phrasing) | 200 | -2.0 pts | -4.0 to -0.5 | 4 / 0 | worse |
| Eval set from banker corrections | 48 | -8.3 pts | -16.7 to -2.1 | 4 / 0 | worse |
| Live questions, dev worlds (the truth) | 1200 | -7.9 pts | -10.3 to -5.7 | | worse |
| Live questions, held-out worlds | 1800 | -8.6 pts | -11.3 to -6.0 | | worse |

The corrections set (48 cases from a 600-question pilot of the status quo, 29.0% colloquial) is the one that sized the loss right.

Model per question type, learned from the eval sets (cheapest within 2 points of the best; fewer than 20 cases keeps the strongest):

| compare | explain | lookup | ranking | ratio |
|---|---|---|---|---|
| small | large | small | small | large |

### Telling the banker before they ask (dev worlds)

| Change detection | Changes caught | Alerts that were real | False alarms per 100 client-months | Months after the change | USD per 1,000 clients a month |
|---|---:|---:|---:|---:|---:|
| Robust z-score against the client's own history | 73.6% | 61.5% | 3.2 | 1.2 | 0.00 |
| **Robust z-score, industry-wide moves filtered by peers** | 73.6% | 85.4% | 0.8 | 1.2 | 0.00 |
| Lower-threshold detector, model reviews the candidates | 82.9% | 68.4% | 2.6 | 0.7 | 1.89 |
| Model reads every client's monthly summary | 67.4% | 44.8% | 5.7 | 0.8 | 14.05 |

Held-out worlds:

| Change detection | Changes caught | Alerts that were real | False alarms per 100 client-months | Months after the change | USD per 1,000 clients a month |
|---|---:|---:|---:|---:|---:|
| Robust z-score against the client's own history | 65.8% | 62.3% | 2.6 | 1.0 | 0.00 |
| **Robust z-score, industry-wide moves filtered by peers** | 64.6% | 75.5% | 1.3 | 1.0 | 0.00 |
| Lower-threshold detector, model reviews the candidates | 79.0% | 59.1% | 3.5 | 0.9 | 2.09 |
| Model reads every client's monthly summary | 78.6% | 52.3% | 4.7 | 0.7 | 14.05 |

<!-- results:end -->

## What did not hold up

From the held-out run (`reports/FIRST_RUN.md`):

- **Colloquial questions cost accuracy.** 94.3% right on held-out against 96.2% on dev, and 93.1% re-weighted to
  the dev mix, so the harder mix was not the reason. Half the held-out questions were colloquial, and confidently
  wrong answers rose from 3.7% to 5.6%. Most were misread questions: the right number for the wrong metric or
  period, which the number check cannot catch. Restating the interpretation in every answer is the only guard.
- **Why-questions did not generalise** (71%, 19 questions). A supplier price rise and a large new supplier in the
  same months fooled the supplier-share decomposition. A price-times-volume decomposition is the fix; not built.
- **Classical detectors missed a third of the changes**, mostly late payers and supplier price rises. A model
  reviewing a lower-threshold candidate list caught 79% for USD 2 per 1,000 clients a month, with more false alarms.
- **The team-written eval set understated a regression four times over**: 2 points there, 8 on the corrections
  set and 8.6 on held-out live questions.
- **The strongest model everywhere is still 2 points more accurate**, at 3.6 times the cost per answer. Whether
  that is worth paying for is a product call per question type, which the routing table makes explicit.

## Limits

- Simulated books, questions and model behaviour. The numbers compare designs; they are not what a real bank or a
  real model would show. Model error rates are in `config/world.yaml` and are assumptions.
- Models are simulated as structured-output callers; real prompt engineering, tool-call JSON errors and latency
  variance are not modelled.
- Question parsing is simulated as right or wrong per question; a real parser fails in more ways.
- One currency of record (USD); FX revaluation, accruals and multi-entity clients are not modelled.
- The MCP server runs over stdio against sqlite; the Azure and Copilot set-up in `docs/copilot-and-azure.md` is a
  plan, not a deployment.

## Run it

```
pip install -e ".[dev]"
python -m pytest -q                 # unit, invariant, MCP and pipeline tests
lgc lab pilot && lgc lab dev        # eval sets, routing, dev worlds
lgc report                          # regenerate the results block above
lgc ask 7                           # one banker question, answered with its source
lgc lock check                      # re-run the held-out worlds against reports/heldout.lock
lgc mcp --db data/evals/pilot_books.sqlite   # MCP over stdio
```

Invariants: [AGENTS.md](AGENTS.md). Repeatable tasks: [SKILLS.md](SKILLS.md). Decisions: [docs/adr](docs/adr).
