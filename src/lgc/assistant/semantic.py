"""The semantic layer: metrics bankers and analysts agreed on, run as SQL against the synced books. Every value
comes back with the ledger lines it was computed from, so it can be recomputed and cited."""

from __future__ import annotations

import ast
import operator
import sqlite3
from dataclasses import dataclass, field

from lgc.assistant.periods import shift
from lgc.paths import load

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


@dataclass
class Fact:
    name: str
    value: float
    unit: str
    period: tuple[str, str]
    line_ids: list[str] = field(default_factory=list)
    says: str = ""
    definition: str = "canonical"


def evaluate(formula: str, values: dict[str, float]) -> float:
    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            return float(node.value)
        raise ValueError(f"not allowed in a metric formula: {ast.dump(node)}")

    return ev(ast.parse(formula, mode="eval"))


def names_in(formula: str) -> list[str]:
    return sorted({n.id for n in ast.walk(ast.parse(formula, mode="eval")) if isinstance(n, ast.Name)})


class SemanticLayer:
    def __init__(self, con: sqlite3.Connection, spec: dict | None = None):
        self.con = con
        self.spec = spec or load("semantic")

    def metrics(self) -> list[str]:
        return list(self.spec["metrics"])

    def definitions(self, metric: str) -> list[str]:
        return ["canonical", *self.spec.get("pitfalls", {}).get(metric, {})]

    def measure(self, name: str, client: str, f: str, t: str) -> tuple[float, list[str]]:
        rows = self.con.execute(self.spec["measures"][name], {"c": client, "f": f, "t": t}).fetchall()
        return float(sum(a for a, _ in rows)), [lid for _, lid in rows]

    def metric(self, client: str, metric: str, f: str, t: str, definition: str = "canonical") -> Fact:
        m = self.spec["metrics"][metric]
        formula, windows, sh = m["formula"], m.get("windows", {}), 0
        if definition != "canonical":
            alt = self.spec["pitfalls"][metric][definition]
            if isinstance(alt, str):
                formula = alt
            else:
                formula, windows, sh = alt.get("formula", formula), alt.get("windows", windows), alt.get("shift", 0)
        if m.get("point"):
            f = t
        f, t = shift(f, sh), shift(t, sh)
        values, lines = {}, []
        for meas in names_in(formula):
            ff = shift(t, -(windows[meas] - 1)) if meas in windows else f
            values[meas], ids = self.measure(meas, client, ff, t)
            lines += ids
        value = evaluate(formula, values)
        return Fact(metric, value, m["unit"], (f, t), sorted(set(lines)), m["says"], definition)

    def ranking(self, client: str, kind: str, f: str, t: str, k: int) -> tuple[list[str], list[float], list[str]]:
        rows = self.con.execute(self.spec["rankings"][kind], {"c": client, "f": f, "t": t}).fetchall()
        total = sum(r[1] for r in rows) or 1.0
        top = rows[:k]
        ids = [lid for r in top for lid in (r[2] or "").split(",") if lid]
        return [r[0] for r in top], [r[1] / total for r in top], ids

    def drivers(self, client: str, b: tuple[str, str], a: tuple[str, str]) -> list[tuple[str, float]]:
        """Margin drag per supplier: change in that supplier's cost as a share of revenue, period b against a."""
        def shares(f, t):
            rev, _ = self.measure("revenue", client, f, t)
            rows = self.con.execute(self.spec["rankings"]["suppliers"], {"c": client, "f": f, "t": t}).fetchall()
            return {r[0]: r[1] / rev for r in rows}

        sb, sa = shares(*b), shares(*a)
        drag = {s: sb.get(s, 0.0) - sa.get(s, 0.0) for s in set(sb) | set(sa)}
        return sorted(drag.items(), key=lambda kv: (-kv[1], kv[0]))

    def recompute(self, ids: list[str]) -> float:
        """Sum of the cited lines, for checking a value that is a plain sum."""
        if not ids:
            return 0.0
        q = f"SELECT SUM(amount) FROM lines WHERE line_id IN ({','.join('?' * len(ids))})"
        return float(self.con.execute(q, ids).fetchone()[0] or 0.0)
