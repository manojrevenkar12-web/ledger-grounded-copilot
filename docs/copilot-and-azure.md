# Copilot and Azure (plan, not deployed)

This repository runs locally. This is how the MCP server would sit behind Microsoft Copilot on Azure.

1. Container: `docker build -t lgc .`; the image runs `lgc mcp --db /data/books.sqlite`. In production the sqlite
   file is replaced by a read-only view in the bank's warehouse with the same columns.
2. Hosting: Azure Container Apps, one app per bank tenant; Entra ID in front; secrets in Key Vault.
3. Copilot: register the server as an MCP tool in Copilot Studio (streamable HTTP via a thin adapter, or stdio
   where the client supports it). Copilot calls `get_metric`, `compare_periods`, `top_counterparties`,
   `explain_margin_change`, `trace_lines`, `client_signals`, `draft_client_email`.
4. Tracing: the assistant writes one trace per answer (parse, tool calls, model calls with tokens and cost,
   verification, fallback). Export the spans to Application Insights through OpenTelemetry.
5. Guardrails: `draft_client_email` returns `draft_needs_banker_approval`; no tool sends or writes to the books.
