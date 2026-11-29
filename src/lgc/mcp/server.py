"""An MCP server (JSON-RPC 2.0 over stdio) that exposes the assistant's tools to Copilot or any MCP client.
Every value carries its definition, the period, how many ledger lines it came from and when the books last
synced. Drafting an email returns a draft for the banker to approve; nothing is ever sent from here."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from typing import Any

from lgc.assistant.tools import Toolbox, ToolError
from lgc.paths import load
from lgc.signals.detect import Detector

PROTOCOL = "2025-06-18"
S = {"type": "string"}
TOOLS = [
    {"name": "list_clients", "description": "Clients in the banker's book, with industry and last sync month.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_metric", "description": "One metric from the catalogue for a client and period (YYYY-MM).",
     "inputSchema": {"type": "object", "required": ["client_id", "metric", "from", "to"],
                     "properties": {"client_id": S, "metric": S, "from": S, "to": S}}},
    {"name": "compare_periods", "description": "A metric in one period against another, with the change.",
     "inputSchema": {"type": "object", "required": ["client_id", "metric", "period", "compare_to"],
                     "properties": {"client_id": S, "metric": S,
                                    "period": {"type": "array", "items": S, "minItems": 2, "maxItems": 2},
                                    "compare_to": {"type": "array", "items": S, "minItems": 2, "maxItems": 2}}}},
    {"name": "top_counterparties", "description": "Largest customers or suppliers by amount, with shares.",
     "inputSchema": {"type": "object", "required": ["client_id", "kind", "from", "to"],
                     "properties": {"client_id": S, "kind": {"enum": ["customers", "suppliers"]}, "from": S,
                                    "to": S, "k": {"type": "integer", "minimum": 1, "maximum": 10}}}},
    {"name": "explain_margin_change", "description": "Which suppliers moved gross margin between two periods.",
     "inputSchema": {"type": "object", "required": ["client_id", "period", "compare_to"],
                     "properties": {"client_id": S, "period": {"type": "array", "items": S},
                                    "compare_to": {"type": "array", "items": S}}}},
    {"name": "trace_lines", "description": "The ledger lines behind a number, for 'show me the source'.",
     "inputSchema": {"type": "object", "required": ["line_ids"],
                     "properties": {"line_ids": {"type": "array", "items": S, "maxItems": 50}}}},
    {"name": "client_signals", "description": "Important changes detected for a client, with a suggested action.",
     "inputSchema": {"type": "object", "required": ["client_id"], "properties": {"client_id": S}}},
    {"name": "draft_client_email", "description": "Draft (never send) an email about a detected change.",
     "inputSchema": {"type": "object", "required": ["client_id", "kind"],
                     "properties": {"client_id": S, "kind": S}}},
]


class Server:
    def __init__(self, con: sqlite3.Connection):
        self.con = con
        self.tools = Toolbox(con)
        self.cfg = load("platform")
        self._alerts = None

    def _fact(self, f, client_id: str) -> dict:
        c = self.tools.client(client_id)
        return {"metric": f.name, "value": f.value, "unit": f.unit, "definition": f.says, "period": list(f.period),
                "source": {"ledger_lines": len(f.line_ids), "line_ids_sample": f.line_ids[:5]},
                "books_synced_to": c.last_synced}

    def call(self, name: str, a: dict) -> Any:
        t = self.tools
        if name == "list_clients":
            return [c.__dict__ for c in t.clients()]
        if name == "get_metric":
            return self._fact(t.get_metric(a["client_id"], a["metric"], a["from"], a["to"]), a["client_id"])
        if name == "compare_periods":
            facts = t.compare(a["client_id"], a["metric"], tuple(a["period"]), tuple(a["compare_to"]))
            return [self._fact(f, a["client_id"]) for f in facts]
        if name == "top_counterparties":
            names, shares, ids = t.top_counterparties(a["client_id"], a["kind"], a["from"], a["to"], a.get("k", 3))
            return {"ranking": [{"name": n, "share": s} for n, s in zip(names, shares, strict=True)],
                    "source": {"ledger_lines": len(ids)}}
        if name == "explain_margin_change":
            gb, ga, drivers = t.margin_drivers(a["client_id"], tuple(a["period"]), tuple(a["compare_to"]))
            return {"gross_margin": [gb.value, ga.value],
                    "drivers": [{"supplier": s, "margin_drag": d} for s, d in drivers[:5]]}
        if name == "trace_lines":
            ids = a["line_ids"]
            q = f"SELECT * FROM lines WHERE line_id IN ({','.join('?' * len(ids))}) ORDER BY line_id"
            cols = [d[0] for d in self.con.execute("SELECT * FROM lines LIMIT 0").description]
            return [dict(zip(cols, r, strict=True)) for r in self.con.execute(q, ids)]
        if name == "client_signals":
            t.client(a["client_id"])
            return [al.__dict__ for al in self._signals() if al.client_id == a["client_id"]]
        if name == "draft_client_email":
            c = t.client(a["client_id"])
            al = next((x for x in self._signals() if x.client_id == c.id and x.kind == a["kind"]), None)
            if al is None:
                raise ToolError("no_signal", f"no {a['kind']} signal for {c.name}")
            body = (f"Hi,\n\nLooking at {c.name}'s latest books (synced to {c.last_synced}), we noticed a change "
                    f"worth a conversation. One option that may help: {al.action}.\n\nWould a short call next week "
                    f"work?\n")
            return {"status": "draft_needs_banker_approval", "to": "relationship contact on file", "body": body}
        raise ToolError("unknown_tool", name)

    def _signals(self):
        if self._alerts is None:
            self._alerts = Detector(self.cfg, "classical_peers").run(self.con)
        return self._alerts

    def handle(self, msg: dict) -> dict | None:
        mid, method = msg.get("id"), msg.get("method")
        if mid is None:  # notification
            return None
        if method == "initialize":
            result = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                      "serverInfo": {"name": "ledger-grounded-copilot", "version": "0.1.0"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            p = msg.get("params", {})
            try:
                out = self.call(p["name"], p.get("arguments", {}))
                result = {"content": [{"type": "text", "text": json.dumps(out, default=str)}],
                          "structuredContent": {"result": out}, "isError": False}
            except ToolError as e:
                result = {"content": [{"type": "text", "text": f"{e.code}: {e.message}"}], "isError": True}
            except (KeyError, TypeError, ValueError) as e:
                result = {"content": [{"type": "text", "text": f"bad_arguments: {e}"}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="lgc-mcp")
    ap.add_argument("--db", required=True, help="synced books (sqlite)")
    a = ap.parse_args(argv)
    server = Server(sqlite3.connect(a.db))
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            reply = server.handle(json.loads(line))
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
