"""Scoring an answer against an expected answer (an eval label or, in the lab, the truth)."""

from __future__ import annotations

OUTCOMES = ["correct", "correct_abstain", "wrong", "missed_abstain", "unnecessary_abstain"]


def close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.005 * abs(b), 0.0015)


def score(numbers: list[float], names: list[str], abstained: bool, expect: dict) -> str:
    if expect.get("abstain"):
        return "correct_abstain" if abstained else "missed_abstain"
    if abstained:
        return "unnecessary_abstain"
    vals = expect["values"]
    if len(numbers) != len(vals) or not all(close(a, b) for a, b in zip(numbers, vals, strict=True)):
        return "wrong"
    if expect["kind"] == "ranking" and list(names) != list(expect["names"]):
        return "wrong"
    if expect["kind"] == "driver" and (not names or names[0] != expect["names"][0]):
        return "wrong"
    return "correct"


def summary(outcomes: list[str]) -> dict:
    n = max(1, len(outcomes))
    c = {o: outcomes.count(o) for o in OUTCOMES}
    return {"n": len(outcomes), "accuracy": (c["correct"] + c["correct_abstain"]) / n,
            "confidently_wrong": (c["wrong"] + c["missed_abstain"]) / n,
            "unnecessary_abstain": c["unnecessary_abstain"] / n, **{k: v / n for k, v in c.items()}}
