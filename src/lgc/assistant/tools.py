"""The tools the assistant (and Copilot, over MCP) can call. Each checks the client exists and that the books
cover the period asked about; a gap is an error with a reason, never a guess."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from lgc.assistant.periods import shift
from lgc.assistant.semantic import Fact, SemanticLayer


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Client:
    id: str
    name: str
    industry: str
    last_synced: str


class Toolbox:
    def __init__(self, con: sqlite3.Connection, semantic: SemanticLayer | None = None):
        self.con = con
        self.sem = semantic or SemanticLayer(con)
        self._first = con.execute("SELECT MIN(month) FROM lines").fetchone()[0]

    def client(self, client_id: str) -> Client:
        row = self.con.execute("SELECT client_id, name, industry, last_synced FROM clients WHERE client_id = ?",
                               (client_id,)).fetchone()
        if row is None:
            raise ToolError("unknown_client", f"no client {client_id}")
        return Client(*row)

    def clients(self) -> list[Client]:
        return [Client(*r) for r in self.con.execute(
            "SELECT client_id, name, industry, last_synced FROM clients ORDER BY client_id")]

    def _cover(self, c: Client, f: str, t: str) -> None:
        if t > c.last_synced:
            raise ToolError("stale_data", f"{c.name}'s books are synced to {c.last_synced}; {t} is not in yet")
        if f < self._first:
            raise ToolError("no_data", f"the books start in {self._first}")

    def get_metric(self, client_id: str, metric: str, f: str, t: str, definition: str = "canonical") -> Fact:
        c = self.client(client_id)
        if metric not in self.sem.metrics():
            raise ToolError("unknown_metric", f"{metric} is not in the metric catalogue")
        self._cover(c, f, t)
        return self.sem.metric(client_id, metric, f, t, definition)

    def compare(self, client_id: str, metric: str, a: tuple[str, str], b: tuple[str, str],
                definition: str = "canonical") -> list[Fact]:
        fa = self.get_metric(client_id, metric, *a, definition=definition)
        fb = self.get_metric(client_id, metric, *b, definition=definition)
        if fa.unit == "ratio":
            change = Fact("change_points", fa.value - fb.value, "points", fa.period, fa.line_ids + fb.line_ids)
        else:
            change = Fact("change_pct", fa.value / fb.value - 1 if fb.value else 0.0, "ratio", fa.period,
                          fa.line_ids + fb.line_ids)
        return [fa, fb, change]

    def top_counterparties(self, client_id: str, kind: str, f: str, t: str, k: int = 3):
        c = self.client(client_id)
        if kind not in ("customers", "suppliers"):
            raise ToolError("bad_argument", "kind is customers or suppliers")
        self._cover(c, f, t)
        return self.sem.ranking(client_id, kind, f, t, k)

    def margin_drivers(self, client_id: str, b: tuple[str, str], a: tuple[str, str]):
        c = self.client(client_id)
        self._cover(c, *b)
        self._cover(c, *a)
        gb = self.sem.metric(client_id, "gross_margin", *b)
        ga = self.sem.metric(client_id, "gross_margin", *a)
        return gb, ga, self.sem.drivers(client_id, b, a)

    def last_months(self, client_id: str, n: int) -> tuple[str, str]:
        c = self.client(client_id)
        return shift(c.last_synced, -(n - 1)), c.last_synced

    def ledger_lines(self, client_id: str, f: str, t: str) -> int:
        return int(self.con.execute("SELECT COUNT(*) FROM lines WHERE client_id = ? AND month BETWEEN ? AND ?",
                                    (client_id, f, t)).fetchone()[0])
