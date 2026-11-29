import json

import pytest

from lgc.mcp.server import Server


@pytest.fixture(scope="module")
def server(dev1):
    return Server(dev1[2].con)


def call(server, name, args, mid=1):
    return server.handle({"jsonrpc": "2.0", "id": mid, "method": "tools/call",
                          "params": {"name": name, "arguments": args}})["result"]


def test_handshake_and_tool_list(server):
    init = server.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}})
    assert init["result"]["capabilities"] == {"tools": {}}
    names = {t["name"] for t in server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]}
    assert {"get_metric", "trace_lines", "client_signals", "draft_client_email"} <= names
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle({"jsonrpc": "2.0", "id": 9, "method": "nope"})["error"]["code"] == -32601


def test_values_come_with_definition_period_and_source(server, dev1):
    cid = dev1[0].clients[0].id
    r = call(server, "get_metric", {"client_id": cid, "metric": "revenue", "from": "2026-01", "to": "2026-03"})
    out = r["structuredContent"]["result"]
    assert not r["isError"] and out["definition"].startswith("invoiced") and out["source"]["ledger_lines"] > 0
    lines = call(server, "trace_lines", {"line_ids": out["source"]["line_ids_sample"]})["structuredContent"]["result"]
    assert lines and all(ln["client_id"] == cid for ln in lines)


def test_stale_months_and_bad_arguments_are_tool_errors(server, dev1):
    stale = next(c for c in dev1[0].clients if c.last_synced < 23)
    r = call(server, "get_metric", {"client_id": stale.id, "metric": "revenue", "from": "2026-10", "to": "2026-10"})
    assert r["isError"] and r["content"][0]["text"].startswith("stale_data")
    assert call(server, "get_metric", {"client_id": stale.id})["isError"]


def test_emails_are_drafts_for_the_banker(server, dev1):
    alerts = [a for c in dev1[0].clients
              for a in call(server, "client_signals", {"client_id": c.id})["structuredContent"]["result"]]
    assert alerts
    a = alerts[0]
    d = call(server, "draft_client_email", {"client_id": a["client_id"], "kind": a["kind"]})
    assert json.loads(d["content"][0]["text"])["status"] == "draft_needs_banker_approval"
