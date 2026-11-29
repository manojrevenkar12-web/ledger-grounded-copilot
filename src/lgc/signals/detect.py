"""Telling a banker when something important changes for a client, before they ask.

Classical detectors run on monthly series built from the synced books: each client against its own last year
(median and MAD, so one big invoice does not trip them), held for two months, and checked against the client's
industry peers so a move the whole industry made is not reported as this client's problem. A model can review
the candidates; it is not asked to find them."""

from __future__ import annotations

import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field

from lgc.assistant.models import Meter, ModelClient

KINDS = {  # series -> (event kind, direction, minimum scale, months it must hold; smoothed series need fewer)
    "dso": ("late_payers", +1, 2.0, 2),
    "gross_margin": ("margin_squeeze", -1, 0.004, 2),
    "concentration": ("concentration", +1, 0.01, 1),
    "new_supplier_share": ("new_supplier", +1, 0.03, 1),
    "fx_share": ("fx_shift", +1, 0.02, 1),
    "cash_flow": ("cash_drain", -1, 0.03, 1),
}


@dataclass
class Alert:
    client_id: str
    kind: str
    month: int
    score: float
    action: str
    evidence: dict = field(default_factory=dict)


def panel(con: sqlite3.Connection) -> tuple[list[str], dict[str, dict], dict[str, dict[str, list[float | None]]]]:
    months = [r[0] for r in con.execute("SELECT DISTINCT month FROM lines ORDER BY month")]
    idx = {m: i for i, m in enumerate(months)}
    n = len(months)
    clients = {r[0]: {"industry": r[1], "last_synced": idx.get(r[2], n - 1)}
               for r in con.execute("SELECT client_id, industry, last_synced FROM clients")}
    rev = defaultdict(lambda: [0.0] * n)
    cogs = defaultdict(lambda: [0.0] * n)
    fx = defaultdict(lambda: [0.0] * n)
    snap = defaultdict(lambda: [None] * n)
    cust = defaultdict(lambda: defaultdict(lambda: [0.0] * n))
    sup = defaultdict(lambda: defaultdict(lambda: [0.0] * n))
    for cid, month, account, cp, cur, amount in con.execute(
            "SELECT client_id, month, account, counterparty, currency, SUM(amount) FROM lines "
            "GROUP BY client_id, month, account, counterparty, currency"):
        i = idx[month]
        if account == "revenue":
            rev[cid][i] += amount
            cust[cid][cp][i] += amount
            if cur != "USD":
                fx[cid][i] += amount
        elif account == "cogs":
            cogs[cid][i] += amount
            sup[cid][cp][i] += amount
        elif account in ("cash_balance", "ar_balance"):
            snap[(cid, account)][i] = amount
    series: dict[str, dict[str, list[float | None]]] = {}
    for cid, info in clients.items():
        last = info["last_synced"]
        s: dict[str, list[float | None]] = {k: [None] * n for k in [*KINDS, "runway"]}
        cash = snap[(cid, "cash_balance")]
        first_seen = {name: next((i for i, v in enumerate(vals) if v > 0), n) for name, vals in sup[cid].items()}
        for m in range(2, last + 1):
            r3 = sum(rev[cid][m - 2:m + 1])
            c3 = sum(cogs[cid][m - 2:m + 1])
            ar = snap[(cid, "ar_balance")][m]
            s["dso"][m] = ar / r3 * 91 if r3 and ar is not None else None
            r1 = rev[cid][m]
            s["gross_margin"][m] = (r1 - cogs[cid][m]) / r1 if r1 else None
            s["fx_share"][m] = sum(fx[cid][m - 2:m + 1]) / r3 if r3 else None
            hh = []
            for k in range(m - 2, m + 1):
                tot = rev[cid][k]
                hh.append(sum((v[k] / tot) ** 2 for v in cust[cid].values()) if tot else 0.0)
            s["concentration"][m] = statistics.median(hh)
            new = sum(sum(v[m - 2:m + 1]) for name, v in sup[cid].items() if 3 <= first_seen[name] >= m - 2)
            s["new_supplier_share"][m] = new / c3 if c3 else None
            if m >= 3 and cash[m] is not None and cash[m - 3] is not None:
                s["cash_flow"][m] = (cash[m] - cash[m - 3]) / r3 if r3 else None
                burn = (cash[m - 2] - cash[m]) / 2
                s["runway"][m] = max(0.0, cash[m]) / burn if burn > 0 else 99.0
        series[cid] = s
    return months, clients, series


def zscore(vals: list[float | None], m: int, need: int, floor: float) -> float | None:
    """Robust z of month m against the twelve months that ended three months earlier, so a change that started
    a month or two ago is not already part of its own baseline."""
    hist = [v for v in vals[max(0, m - 14):m - 2] if v is not None]
    if len(hist) < need or vals[m] is None:
        return None
    med = statistics.median(hist)
    mad = statistics.median(abs(v - med) for v in hist)
    return (vals[m] - med) / max(1.4826 * mad, floor)


class Detector:
    def __init__(self, cfg: dict, mode: str = "classical_peers", model: ModelClient | None = None,
                 meter: Meter | None = None):
        self.cfg, self.mode, self.model, self.meter = cfg, mode, model, meter
        self.sig = cfg["signals"]

    def run(self, con: sqlite3.Connection, from_month: int = 12) -> list[Alert]:
        months, clients, series = panel(con)
        if self.mode == "llm_scan":
            return self._scan(clients, from_month)
        candidate = self.mode == "hybrid"
        thr = self.sig["candidate_z_threshold"] if candidate else self.sig["z_threshold"]
        alerts: list[Alert] = []
        open_episode: set[tuple[str, str]] = set()  # one alert per episode: the series must settle before re-alerting
        z: dict[tuple[str, str], list[float | None]] = {}
        for cid in clients:
            for name, (_, _, floor, _) in KINDS.items():
                vals = series[cid][name]
                z[(cid, name)] = [zscore(vals, m, self.sig["history_months"], floor) for m in range(len(months))]
        for cid, info in clients.items():
            for m in range(from_month, info["last_synced"] + 1):
                found = []
                for name, (kind, sign, _, hold) in KINDS.items():
                    zs = z[(cid, name)]
                    persist = 1 if candidate else hold
                    window = zs[m - persist + 1:m + 1]
                    if zs[m] is not None and sign * zs[m] < thr / 2:
                        open_episode.discard((cid, kind))
                    if any(v is None or sign * v < thr for v in window):
                        continue
                    if self.mode in ("classical_peers", "hybrid") and self._industry_wide(cid, name, m, clients, z):
                        continue
                    found.append((kind, zs[m], name))
                for kind, score, name in found:
                    if (cid, kind) in open_episode:
                        continue
                    if candidate and not self._review(cid, m, kind):
                        continue
                    open_episode.add((cid, kind))
                    alerts.append(Alert(cid, kind, m, round(float(score), 2), self.cfg["next_best_action"][kind],
                                        {"series": name, "month": months[m], "value": series[cid][name][m],
                                         "runway_months": series[cid]["runway"][m],
                                         "peer_percentile": self._percentile(cid, name, m, clients, series)}))
        return alerts

    def _industry_wide(self, cid, name, m, clients, z) -> bool:
        sign = KINDS[name][1]
        peers = [p for p, i in clients.items() if p != cid and i["industry"] == clients[cid]["industry"]]
        moved = [z[(p, name)][m] for p in peers if z[(p, name)][m] is not None]
        if len(moved) < 3:
            return False
        share = sum(1 for v in moved if sign * v >= self.sig["z_threshold"] / 2) / len(moved)
        return share >= self.sig["peer_shift_ignore"]

    def _percentile(self, cid, name, m, clients, series) -> float | None:
        if name not in series[cid]:
            return None
        mine = series[cid][name][m]
        peers = [series[p][name][m] for p, i in clients.items()
                 if p != cid and i["industry"] == clients[cid]["industry"] and series[p][name][m] is not None]
        if mine is None or not peers:
            return None
        return round(sum(1 for v in peers if v <= mine) / len(peers), 2)

    def _charge(self, step: str) -> None:
        if self.meter and self.model:
            self.meter.charge(self.model.tier, step, self.cfg["tokens"]["system_prompt"],
                              self.cfg["tokens"]["signal_summary"], 200)

    def _review(self, cid, m, kind) -> bool:
        self._charge("signal_review")
        return self.model.review(cid, m, kind)

    def _scan(self, clients, from_month) -> list[Alert]:
        alerts, last = [], {}
        for cid, info in clients.items():
            for m in range(from_month, info["last_synced"] + 1):
                self._charge("signal_scan")
                for kind in self.model.scan(cid, m):
                    if m - last.get((cid, kind), -99) < 6:
                        continue
                    last[(cid, kind)] = m
                    alerts.append(Alert(cid, kind, m, 0.0, self.cfg["next_best_action"][kind], {"source": "model"}))
        return alerts
