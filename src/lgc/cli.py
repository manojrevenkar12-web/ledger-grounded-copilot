"""lgc lab pilot | lgc lab dev | lgc lab heldout | lgc lock check | lgc report | lgc ask | lgc smoke | lgc mcp"""

from __future__ import annotations

import argparse
import json

from lgc.lab import report


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="lgc")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lab = sub.add_parser("lab")
    lab.add_argument("split", choices=["pilot", "dev", "heldout"])
    lock = sub.add_parser("lock")
    lock.add_argument("action", choices=["check"])
    sub.add_parser("report")
    sub.add_parser("smoke")
    ask = sub.add_parser("ask", help="ask one question against a dev world")
    ask.add_argument("question_index", type=int, nargs="?", default=0)
    mcp = sub.add_parser("mcp", help="run the MCP server over stdio")
    mcp.add_argument("--db", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "lab" and a.split == "pilot":
        p = report.write_pilot()
        print(json.dumps({"routing": p["routing"], "verdicts": {k: v["verdict"]
                                                                for k, v in p["small_only_vs_current"].items()}}))
    elif a.cmd == "lab" and a.split == "dev":
        r = report.write("dev")
        report.sample_trace()
        print(json.dumps({k: v["accuracy"] for k, v in r["answers"].items()}, indent=1))
    elif a.cmd == "lab":
        print("held-out lock:", report.lock_heldout())
    elif a.cmd == "lock":
        ok = report.check_lock()
        print("held-out results match the lock" if ok else "held-out results DO NOT match the lock")
        raise SystemExit(0 if ok else 1)
    elif a.cmd == "report":
        report.update_readme()
        print("README results block updated")
    elif a.cmd == "ask":
        from lgc.assistant.pipeline import Assistant, Design
        from lgc.lab.run import bundle

        _, qs, tools, models, _ = bundle("dev", 1)
        q = qs[a.question_index % len(qs)]
        ans = Assistant(tools, models, Design(routing=report.routing())).answer(q.id, q.client_id, q.text)
        print(f"Q: {q.text}\nA: {ans.text}\n(cost ${ans.cost:.5f}, {ans.latency:.1f} s)")
    elif a.cmd == "mcp":
        from lgc.mcp.server import main as mcp_main

        mcp_main(["--db", a.db])
    else:
        from lgc.lab.run import run_world

        r = run_world("dev", 1, report.routing(), only=["raw_large", "platform"])
        p, v = r["answers"]["platform"], r["answers"]["raw_large"]
        assert p["accuracy"] > v["accuracy"] and p["usd_per_1000_answers"] < v["usd_per_1000_answers"]
        print(f"smoke ok: {p['accuracy']:.3f} right vs {v['accuracy']:.3f}")


if __name__ == "__main__":
    main()
