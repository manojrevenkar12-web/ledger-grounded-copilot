"""Eval sets and the analysis that says whether a change made the assistant better or just different.

Two sets: one the team wrote (clean phrasing, mostly lookups) and one built from banker corrections (whatever the
assistant got wrong in use). A change is judged per case against the same questions: paired bootstrap on the
accuracy difference, plus how many answers flipped each way."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from lgc.evals.score import score


@dataclass
class Case:
    id: str
    client_id: str
    text: str
    type: str
    expect: dict
    source: str


def save(cases: list[Case], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(asdict(c), sort_keys=True) + "\n" for c in cases))


def load_cases(path: Path) -> list[Case]:
    return [Case(**json.loads(line)) for line in path.read_text().splitlines() if line.strip()]


def run(assistant, cases: list[Case]) -> list[bool]:
    out = []
    for c in cases:
        a = assistant.answer(c.id, c.client_id, c.text)
        out.append(score(a.numbers, a.names, a.abstained, c.expect) in ("correct", "correct_abstain"))
    return out


def paired(new: list[bool], old: list[bool], n_boot: int = 2000, flip_share: float = 0.05, seed: int = 0) -> dict:
    a, b = np.array(new, dtype=float), np.array(old, dtype=float)
    d = a - b
    rng = np.random.default_rng(seed)
    boots = d[rng.integers(0, len(d), size=(n_boot, len(d)))].mean(axis=1)
    lo, hi = float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))
    up, down = int((d > 0).sum()), int((d < 0).sum())
    if lo > 0:
        verdict = "better"
    elif hi < 0:
        verdict = "worse"
    elif (up + down) / max(1, len(d)) >= flip_share:
        verdict = "just different"
    else:
        verdict = "no measurable change"
    return {"n": len(d), "new": float(a.mean()), "old": float(b.mean()), "diff": float(d.mean()), "ci": [lo, hi],
            "flips_better": up, "flips_worse": down, "verdict": verdict}


def by_type(types: list[str], correct: list[bool]) -> dict[str, dict]:
    acc: dict[str, list[bool]] = defaultdict(list)
    for t, c in zip(types, correct, strict=True):
        acc[t].append(c)
    return {t: {"n": len(v), "accuracy": sum(v) / len(v)} for t, v in sorted(acc.items())}


def standardised(types: list[str], correct: list[bool], weights: dict[str, float]) -> float:
    """Accuracy re-weighted to a fixed question mix, so a change in mix is not read as a change in quality."""
    bt = by_type(types, correct)
    w = {t: weights[t] for t in bt if t in weights}
    return sum(bt[t]["accuracy"] * w[t] for t in w) / sum(w.values())


def learn_routing(results: dict[str, tuple[list[str], list[bool]]], order: list[str], max_loss: float,
                  min_cases: int = 0) -> dict:
    """Per question type, the cheapest model (order = cheapest first) whose accuracy is within max_loss of the
    best model on that type. A type with fewer than min_cases eval cases stays on the strongest model: a handful
    of cases cannot show a cheaper model is good enough."""
    table = {}
    types = sorted({t for ts, _ in results.values() for t in ts})
    for t in types:
        acc = {}
        for tier, (ts, cs) in results.items():
            v = [c for tt, c in zip(ts, cs, strict=True) if tt == t]
            acc[tier] = (sum(v) / len(v), len(v)) if v else (math.nan, 0)
        if min(n for _, n in acc.values()) < min_cases:
            table[t] = order[-1]
            continue
        best = max(a for a, _ in acc.values())
        table[t] = next(tier for tier in order if acc[tier][0] >= best - max_loss)
    return table
