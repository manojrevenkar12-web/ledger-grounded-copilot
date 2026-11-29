"""Run the splits, write the reports and the held-out lock, and render the README results block."""

from __future__ import annotations

import hashlib
import json
from statistics import mean

from lgc.lab.run import LABELS, SIGNALS, bundle, pilot, run_world
from lgc.paths import REPORTS, ROOT, load

ANSWER_KEYS = ["accuracy", "confidently_wrong", "unnecessary_abstain", "usd_per_1000_answers", "p50_latency_s",
               "p95_latency_s", "checked_share", "fallback_share", "parse_escalations", "standardised_to_dev_mix"]
SIGNAL_KEYS = ["events", "alerts", "recall", "precision", "false_alarms_per_100_client_months", "mean_lead_months",
               "usd_per_1000_clients_per_month"]


def _r(x, k=4):
    return round(x, k) if isinstance(x, float) else x


def _mean_dicts(ds: list[dict]) -> dict:
    keys = sorted({k for d in ds for k in d})
    return {k: _r(mean(d[k] for d in ds if k in d)) for k in keys}


def run_split(split: str, routing: dict) -> dict:
    seeds = load("world")["splits"][split]["seeds"]
    runs = [run_world(split, s, routing) for s in seeds]
    answers = {}
    for name in LABELS:
        rows = [r["answers"][name] for r in runs]
        agg = {k: _r(mean(row[k] for row in rows)) for k in ANSWER_KEYS}
        agg["label"] = LABELS[name]
        agg["by_type"] = _mean_dicts([row["by_type"] for row in rows])
        answers[name] = agg
    signals = {}
    for mode in SIGNALS:
        rows = [r["signals"][mode] for r in runs]
        agg = {k: _r(mean(row[k] for row in rows)) for k in SIGNAL_KEYS}
        agg["label"] = SIGNALS[mode]
        agg["recall_by_kind"] = _mean_dicts([row["recall_by_kind"] for row in rows])
        signals[mode] = agg
    live = [r["small_only_vs_current_live"] for r in runs]
    return {"split": split, "seeds": seeds, "answers": answers, "signals": signals,
            "questions": _mean_dicts([r["questions"] for r in runs]),
            "small_only_vs_current_live": {"diff": _r(mean(x["diff"] for x in live)),
                                           "ci_low": _r(min(x["ci"][0] for x in live)),
                                           "ci_high": _r(max(x["ci"][1] for x in live)),
                                           "verdicts": [x["verdict"] for x in live]}}


def digest(result: dict) -> str:
    return hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()


def write_pilot() -> dict:
    REPORTS.mkdir(exist_ok=True)
    p = pilot()
    (REPORTS / "pilot.json").write_text(json.dumps(p, indent=1, sort_keys=True, default=_r) + "\n")
    return p


def routing() -> dict:
    path = REPORTS / "pilot.json"
    return json.loads(path.read_text())["routing"] if path.exists() else write_pilot()["routing"]


def write(split: str) -> dict:
    REPORTS.mkdir(exist_ok=True)
    result = run_split(split, routing())
    (REPORTS / f"{split}.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    return result


def sample_trace() -> None:
    w, qs, tools, models, _ = bundle("dev", 1)
    from lgc.assistant.pipeline import Assistant, Design

    a = Assistant(tools, models, Design(routing=routing()))
    q = next(q for q in qs if q.type == "compare" and q.hard)
    ans = a.answer(q.id, q.client_id, q.text)
    out = {"question": q.text, "answer": ans.text, "cost_usd": ans.cost, "latency_s": ans.latency,
           "calls": ans.calls, "trace": ans.trace}
    (REPORTS / "sample_trace.json").write_text(json.dumps(out, indent=1, default=str) + "\n")


def lock_heldout() -> str:
    lock = REPORTS / "heldout.lock"
    if lock.exists():
        raise SystemExit("reports/heldout.lock exists: the held-out worlds have been run. Use `lgc lock check`.")
    h = digest(write("heldout"))
    lock.write_text(h + "\n")
    return h


def check_lock() -> bool:
    lock = REPORTS / "heldout.lock"
    if not lock.exists():
        raise SystemExit("no reports/heldout.lock yet")
    return digest(run_split("heldout", routing())) == lock.read_text().strip()


# --- README ------------------------------------------------------------------------------------------------------
def pct(x) -> str:
    return "—" if x is None else f"{100 * x:.1f}%"


def answers_table(res: dict) -> str:
    rows = ["| Design | Right | Confidently wrong | Needless \"I don't know\" | Every number checked | "
            "USD per 1,000 answers | p95 latency |", "|---|---:|---:|---:|---:|---:|---:|"]
    for name, d in res["answers"].items():
        b = "**" if name == "platform" else ""
        rows.append(f"| {b}{d['label']}{b} | {pct(d['accuracy'])} | {pct(d['confidently_wrong'])} | "
                    f"{pct(d['unnecessary_abstain'])} | {pct(d['checked_share'])} | "
                    f"{d['usd_per_1000_answers']:.2f} | {d['p95_latency_s']:.1f} s |")
    return "\n".join(rows)


def by_type_table(res: dict) -> str:
    types = ["lookup", "compare", "ranking", "ratio", "explain", "unanswerable", "stale"]
    names = ["raw_large", "platform", "platform_small_only", "platform_large_only"]
    rows = ["| Question type | Share of questions | " + " | ".join(res["answers"][n]["label"].split(":")[0]
                                                         if n == "raw_large" else n.replace("platform", "assistant")
                                                         .replace("_", " ") for n in names) + " |",
            "|---|---:|" + "---:|" * len(names)]
    total = sum(res["questions"].values())
    for t in types:
        cells = [pct(res["answers"][n]["by_type"].get(t)) for n in names]
        rows.append(f"| {t} | {pct(res['questions'].get(t, 0) / total)} | " + " | ".join(cells) + " |")
    return "\n".join(rows)


def signals_table(res: dict) -> str:
    rows = ["| Change detection | Changes caught | Alerts that were real | False alarms per 100 client-months | "
            "Months after the change | USD per 1,000 clients a month |", "|---|---:|---:|---:|---:|---:|"]
    for mode, s in res["signals"].items():
        b = "**" if mode == "classical_peers" else ""
        rows.append(f"| {b}{s['label']}{b} | {pct(s['recall'])} | {pct(s['precision'])} | "
                    f"{s['false_alarms_per_100_client_months']:.1f} | {s['mean_lead_months']:.1f} | "
                    f"{s['usd_per_1000_clients_per_month']:.2f} |")
    return "\n".join(rows)


def render_block(p: dict, dev: dict, held: dict | None) -> str:
    v, a = dev["answers"]["raw_large"], dev["answers"]["platform"]
    ev = p["small_only_vs_current"]
    out = ["<!-- results:start -->", "",
           f"Simulated book of 40 commercial clients per world, 600 banker questions each. On the dev worlds the "
           f"assistant answers **{pct(a['accuracy'])}** right against {pct(v['accuracy'])} for the status quo, is "
           f"confidently wrong on **{pct(a['confidently_wrong'])}** of questions (status quo "
           f"{pct(v['confidently_wrong'])}), and costs **USD {a['usd_per_1000_answers']:.2f}** per 1,000 answers "
           f"(status quo {v['usd_per_1000_answers']:.2f}).", "",
           "### Answers, dev worlds", "", answers_table(dev), "", "Accuracy by question type (dev):", "",
           by_type_table(dev), ""]
    if held:
        h, hv = held["answers"]["platform"], held["answers"]["raw_large"]
        out += ["### Answers, held-out worlds (run once, locked in `reports/heldout.lock`)", "",
                f"New industry (healthcare), twice the share of stale connectors, more colloquial questions, and a "
                f"harder question mix. The assistant: {pct(h['accuracy'])} right "
                f"({pct(h['standardised_to_dev_mix'])} re-weighted to the dev question mix), status quo "
                f"{pct(hv['accuracy'])}.", "", answers_table(held), "", by_type_table(held), ""]
    out += ["### Did a cheaper model make it better or just different?", "",
            "The change under test: run everything on the smallest model, with no second opinion on unsure parses. "
            "Same questions, before and after, paired bootstrap 95% interval.", "",
            "| Evidence | Cases | Accuracy change | 95% interval | Answers that got worse / better | Verdict |",
            "|---|---:|---:|---|---:|---|"]
    for name, label in (("team_written", "Team-written eval set (clean phrasing)"),
                        ("banker_corrections", "Eval set from banker corrections")):
        e = ev[name]
        out.append(f"| {label} | {e['n']} | {100 * e['diff']:+.1f} pts | {100 * e['ci'][0]:+.1f} to "
                   f"{100 * e['ci'][1]:+.1f} | {e['flips_worse']} / {e['flips_better']} | {e['verdict']} |")
    lv = dev["small_only_vs_current_live"]
    verdicts = ", ".join(sorted(set(lv["verdicts"])))
    out.append(f"| Live questions, dev worlds (the truth) | {600 * len(dev['seeds'])} | {100 * lv['diff']:+.1f} pts "
               f"| {100 * lv['ci_low']:+.1f} to {100 * lv['ci_high']:+.1f} | | {verdicts} |")
    if held:
        hl = held["small_only_vs_current_live"]
        out.append(f"| Live questions, held-out worlds | {600 * len(held['seeds'])} | {100 * hl['diff']:+.1f} pts | "
                   f"{100 * hl['ci_low']:+.1f} to {100 * hl['ci_high']:+.1f} | | "
                   f"{', '.join(sorted(set(hl['verdicts'])))} |")
    cs = p["eval_sets"]["banker_corrections"]
    out += ["", f"The corrections set ({cs['n']} cases from a {p['pilot_questions']}-question pilot of the status "
            f"quo, {pct(cs['hard_phrasing'])} colloquial) is the one that sized the loss right.", "",
            "Model per question type, learned from the eval sets (cheapest within 2 points of the best; fewer than "
            "20 cases keeps the strongest):", "",
            "| " + " | ".join(p["routing"]) + " |", "|" + "---|" * len(p["routing"]),
            "| " + " | ".join(p["routing"].values()) + " |", "",
            "### Telling the banker before they ask (dev worlds)", "", signals_table(dev), ""]
    if held:
        out += ["Held-out worlds:", "", signals_table(held), ""]
    out.append("<!-- results:end -->")
    return "\n".join(out)


def update_readme() -> None:
    p = json.loads((REPORTS / "pilot.json").read_text())
    dev = json.loads((REPORTS / "dev.json").read_text())
    hp = REPORTS / "heldout.json"
    held = json.loads(hp.read_text()) if hp.exists() else None
    readme = ROOT / "README.md"
    text = readme.read_text()
    a, b = text.index("<!-- results:start -->"), text.index("<!-- results:end -->") + len("<!-- results:end -->")
    readme.write_text(text[:a] + render_block(p, dev, held) + text[b:])
