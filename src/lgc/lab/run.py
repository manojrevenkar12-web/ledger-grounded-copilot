"""The lab: build a world, answer every banker question with each design on the same model luck, run the change
detectors, and score it all against the truth."""

from __future__ import annotations

import sqlite3
import statistics
import tempfile
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

from lgc.assistant.models import Meter
from lgc.assistant.pipeline import Assistant, Design
from lgc.assistant.tools import Toolbox
from lgc.evals.harness import Case, by_type, learn_routing, paired, run, save, standardised
from lgc.evals.score import score, summary
from lgc.paths import DATA, load
from lgc.signals.detect import Detector
from lgc.world.books import generate, rng_for, write_synced
from lgc.world.models import SimModel
from lgc.world.questions import make_questions

TIERS = ["small", "medium", "large"]
LABELS = {
    "raw_large": "Status quo: last 12 months of ledger lines in the strongest model's prompt",
    "platform": "Assistant: semantic layer, checked numbers, routed models",
    "platform_no_verifier": "Assistant without the number check (ablation)",
    "platform_model_definitions": "Assistant, model writes its own metric definitions (ablation)",
    "platform_no_parse_escalation": "Assistant, no second opinion on unsure parses (ablation)",
    "platform_small_only": "Assistant on the smallest model only (cost cut under test)",
    "platform_large_only": "Assistant on the largest model only",
}
SIGNALS = {
    "llm_scan": "Model reads every client's monthly summary",
    "classical": "Robust z-score against the client's own history",
    "classical_peers": "Robust z-score, industry-wide moves filtered by peers",
    "hybrid": "Lower-threshold detector, model reviews the candidates",
}
SMALL_ONLY = Design(parse_escalation=None, compose_model="small", compose_escalation="small")


def designs(routing: dict) -> dict[str, Design]:
    base = Design(routing=routing)
    return {
        "raw_large": Design(mode="raw", raw_model="large"),
        "platform": base,
        "platform_no_verifier": replace(base, verify=False),
        "platform_model_definitions": replace(base, model_definitions=True),
        "platform_no_parse_escalation": replace(base, parse_escalation=None),
        "platform_small_only": SMALL_ONLY,
        "platform_large_only": Design(parse_model="large", parse_escalation=None, compose_model="large",
                                      compose_escalation="large"),
    }


def bundle(split: str, seed: int, db_path: Path | None = None):
    w = generate(split, seed)
    qs = make_questions(w, split)
    db = write_synced(w, db_path or Path(tempfile.mkdtemp()) / f"books_{split}_{seed}.sqlite")
    models = {t: SimModel(t, w, qs) for t in TIERS}
    return w, qs, Toolbox(sqlite3.connect(db)), models, db


# ---------------------------------------------------------------------------------------------------------------
def pilot() -> dict:
    """Build the eval sets on the pilot world and learn which model to use for which kind of question."""
    wcfg, cfg = load("world"), load("platform")
    seed = wcfg["splits"]["dev"]["pilot_seed"]
    db_path = DATA / "evals" / "pilot_books.sqlite"
    w, qs, tools, models, _ = bundle("dev", seed, db_path)
    syn_cfg = wcfg["synthetic_evals"]
    syn = make_questions(w, "dev", mix=syn_cfg["mix"], per_client=syn_cfg["per_client"],
                         hard_share=syn_cfg["hard_phrasing"], tag="synthetic")
    for m in models.values():
        m.add_questions(syn)
    synthetic = [Case(q.id, q.client_id, q.text, q.type, q.expect, "team") for q in syn]
    status_quo = Assistant(tools, models, Design(mode="raw", raw_model="large"))
    corrections = []
    for q in qs:
        a = status_quo.answer(q.id, q.client_id, q.text)
        outcome = score(a.numbers, a.names, a.abstained, q.expect)
        r = rng_for("banker", seed, q.id)
        noticed = (outcome in ("wrong", "missed_abstain") and r.random() < wcfg["bankers"]["notice_wrong"]) or (
            outcome == "unnecessary_abstain" and r.random() < wcfg["bankers"]["notice_refusal"])
        if noticed:
            corrections.append(Case(q.id, q.client_id, q.text, q.type, q.expect, "banker_correction"))
    save(synthetic, DATA / "evals" / "synthetic.jsonl")
    save(corrections, DATA / "evals" / "corrections.jsonl")
    cases = synthetic + corrections
    intent_type = {"stale": "lookup"}
    results = {}
    for tier in TIERS:
        a = Assistant(tools, models, Design(compose_model=tier, compose_escalation=tier))
        ok = run(a, cases)
        types = [intent_type.get(c.type, c.type) for c in cases]
        keep = [i for i, c in enumerate(cases) if c.type != "unanswerable"]
        results[tier] = ([types[i] for i in keep], [ok[i] for i in keep])
    routing = learn_routing(results, cfg["routing"]["candidates"], cfg["routing"]["max_accuracy_loss"],
                            cfg["routing"]["min_cases_per_type"])
    current = Assistant(tools, models, Design(routing=routing))
    candidate = Assistant(tools, models, SMALL_ONLY)
    verdicts = {}
    for name, cs in (("team_written", synthetic), ("banker_corrections", corrections)):
        verdicts[name] = paired(run(candidate, cs), run(current, cs), cfg["evals"]["bootstrap"],
                                cfg["evals"]["just_different_flip_share"])
    hard = {q.id: q.hard for q in qs}
    corr_hard = sum(hard[c.id] for c in corrections) / max(1, len(corrections))
    return {
        "routing": routing,
        "eval_sets": {"team_written": {"n": len(synthetic), "mix": dict(Counter(c.type for c in synthetic)),
                                       "hard_phrasing": 0.0},
                      "banker_corrections": {"n": len(corrections), "mix": dict(Counter(c.type for c in corrections)),
                                             "hard_phrasing": round(corr_hard, 2)}},
        "routing_accuracy": {t: by_type(*results[t]) for t in TIERS},
        "small_only_vs_current": verdicts,
        "pilot_questions": len(qs),
    }


# ---------------------------------------------------------------------------------------------------------------
def run_world(split: str, seed: int, routing: dict, only: list[str] | None = None) -> dict:
    cfg, wcfg = load("platform"), load("world")
    w, qs, tools, models, _ = bundle(split, seed)
    dev_mix = wcfg["splits"]["dev"]["question_mix"]
    out: dict = {"answers": {}, "signals": {}, "questions": dict(Counter(q.type for q in qs))}
    correct_by_design = {}
    for name, d in designs(routing).items():
        if only and name not in only:
            continue
        a = Assistant(tools, models, d, cfg)
        answers = [a.answer(q.id, q.client_id, q.text) for q in qs]
        outcomes = [score(x.numbers, x.names, x.abstained, q.expect) for x, q in zip(answers, qs, strict=True)]
        ok = [o in ("correct", "correct_abstain") for o in outcomes]
        correct_by_design[name] = ok
        s = summary(outcomes)
        lat = sorted(x.latency for x in answers)
        spans = Counter(sp["span"] for x in answers for sp in x.trace)
        tool_errors = Counter(sp["code"] for x in answers for sp in x.trace if sp["span"] == "tool.error")
        answered = [x for x in answers if not x.abstained]
        s.update({
            "label": LABELS[name],
            "by_type": {t: v["accuracy"] for t, v in by_type([q.type for q in qs], ok).items()},
            "standardised_to_dev_mix": standardised([q.type for q in qs], ok, dev_mix),
            "usd_per_1000_answers": 1000 * sum(x.cost for x in answers) / len(answers),
            "p50_latency_s": statistics.median(lat), "p95_latency_s": lat[int(0.95 * (len(lat) - 1))],
            "checked_share": sum(1 for x in answered if x.verified or x.fallback) / max(1, len(answered)),
            "fallback_share": sum(1 for x in answers if x.fallback) / len(answers),
            "parse_escalations": spans.get("model.parse.escalated", 0) / len(answers),
            "tool_errors": dict(tool_errors),
            "model_calls_by_tier": dict(Counter(c["tier"] for x in answers for c in x.calls)),
        })
        out["answers"][name] = s
    if not only or "platform" in only:
        cand = correct_by_design.get("platform_small_only")
        if cand is not None:
            out["small_only_vs_current_live"] = paired(cand, correct_by_design["platform"],
                                                       cfg["evals"]["bootstrap"])
    con = tools.con
    events = [(c.id, e.kind, e.start) for c in w.clients for e in c.events if e.start <= c.last_synced]
    client_months = sum(max(0, c.last_synced - 11) for c in w.clients)
    for mode in SIGNALS:
        meter = Meter(cfg["models"], cfg["cache"]["prefix"])
        alerts = Detector(cfg, mode, models["large"], meter).run(con)
        hit, leads, fp = set(), [], 0
        for al in alerts:
            m = [e for e in events if e[0] == al.client_id and e[1] == al.kind
                 and e[2] <= al.month <= e[2] + cfg["signals"]["match_window_months"]]
            if m:
                if m[0] not in hit:
                    leads.append(al.month - m[0][2])
                hit.add(m[0])
            else:
                fp += 1
        by_kind = defaultdict(lambda: [0, 0])
        for e in events:
            by_kind[e[1]][1] += 1
            by_kind[e[1]][0] += e in hit
        out["signals"][mode] = {
            "label": SIGNALS[mode], "events": len(events), "alerts": len(alerts),
            "recall": len(hit) / max(1, len(events)), "precision": (len(alerts) - fp) / max(1, len(alerts)),
            "false_alarms_per_100_client_months": 100 * fp / max(1, client_months),
            "mean_lead_months": sum(leads) / max(1, len(leads)),
            "usd_per_1000_clients_per_month": 1000 * sum(c["cost"] for c in meter.calls)
            / max(1, client_months),
            "recall_by_kind": {k: v[0] / v[1] for k, v in sorted(by_kind.items())},
        }
    return out
