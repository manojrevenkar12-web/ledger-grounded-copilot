# ADR 0001: Models pick a metric; the semantic layer defines it

Status: accepted

When a model writes its own SQL it often writes a plausible but different definition: cash-basis revenue, payroll
inside COGS, DSO on last month's revenue. Those numbers pass any "does it match its sources" check, because they
are computed from real ledger lines. Only an agreed definition prevents them. Metrics live in
`config/semantic.yaml` with a one-line meaning the answer repeats; the model's job is to choose the metric and the
period. The ablation `platform_model_definitions` measures what this is worth.
