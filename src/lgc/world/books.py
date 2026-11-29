"""Simulated commercial clients and their books: invoices, bills, operating costs and month-end balances, with
hidden events (late payers, a supplier price rise, ...) that a good assistant should notice. The bank only sees a
synced copy of the books, which for some clients stops a month or two early."""

from __future__ import annotations

import hashlib
import math
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from lgc.paths import load, month_label

ADJ = ["Northwind", "Harbor", "Summit", "Bluewater", "Ironbridge", "Cedar", "Atlas", "Granite", "Silverline",
       "Oakfield", "Redstone", "Brightpath", "Keystone", "Meridian", "Pioneer", "Riverside", "Sterling", "Tidewater",
       "Westbrook", "Evergreen", "Highland", "Lakeshore", "Copperleaf", "Foxglove", "Stonegate", "Willow",
       "Crescent", "Falcon"]
NOUN = ["Foods", "Logistics", "Supply", "Builders", "Health", "Labs", "Textiles", "Metals", "Packaging", "Freight",
        "Systems", "Partners", "Clinics", "Outfitters", "Components", "Media", "Engineering", "Traders", "Plastics",
        "Electric", "Farms", "Robotics", "Interiors", "Analytics"]
SUFFIX = ["Inc", "LLC", "Co", "Group", "Ltd", "Corp"]


def rng_for(*parts) -> np.random.Generator:
    h = hashlib.sha256("|".join(map(str, parts)).encode()).digest()
    return np.random.default_rng(int.from_bytes(h[:8], "little"))


@dataclass
class Event:
    kind: str
    start: int
    target: str | None = None  # the customer or supplier involved
    size: float = 0.0


@dataclass
class Client:
    id: str
    name: str
    industry: str
    margin: float
    revenue_base: float
    growth: float
    customers: list[dict]
    suppliers: list[dict]
    payroll: float
    rent: float
    other_share: float
    cash0: float
    last_synced: int
    events: list[Event] = field(default_factory=list)


@dataclass
class World:
    split: str
    seed: int
    months: list[str]
    clients: list[Client]
    lines: list[tuple]  # (line_id, client_id, month, account, counterparty, currency, amount, doc, days_to_pay, card)
    shock: dict

    def client(self, cid: str) -> Client:
        return next(c for c in self.clients if c.id == cid)


def _names(r: np.random.Generator, n: int, taken: set[str]) -> list[str]:
    out = []
    while len(out) < n:
        nm = f"{ADJ[r.integers(len(ADJ))]} {NOUN[r.integers(len(NOUN))]} {SUFFIX[r.integers(len(SUFFIX))]}"
        if nm not in taken:
            taken.add(nm)
            out.append(nm)
    return out


def _pick(r: np.random.Generator, mix: dict) -> str:
    keys = list(mix)
    p = np.array([mix[k] for k in keys], dtype=float)
    return keys[r.choice(len(keys), p=p / p.sum())]


def make_clients(split: str, seed: int) -> tuple[list[Client], dict]:
    w = load("world")
    sp = w["splits"][split]
    n_months = w["months"]
    out = []
    for i in range(sp["clients"]):
        r = rng_for(split, seed, "client", i)
        ind = _pick(r, sp["industries"])
        ind_cfg = w["industries"][ind]
        taken: set[str] = set()
        name = _names(r, 1, taken)[0]
        lo, hi = w["revenue_per_month"]
        rev = float(math.exp(r.uniform(math.log(lo), math.log(hi))))
        nc = int(r.integers(ind_cfg["customers"][0], ind_cfg["customers"][1] + 1))
        ns = int(r.integers(ind_cfg["suppliers"][0], ind_cfg["suppliers"][1] + 1))
        cshare = r.dirichlet(np.full(nc, 0.9))
        sshare = r.dirichlet(np.full(ns, 1.0))
        customers = [{"name": nm, "share": float(s), "pay_days": float(r.uniform(*ind_cfg["pay_days"])),
                      "currency": "EUR" if r.random() < 0.05 else "USD", "start": 0}
                     for nm, s in zip(_names(r, nc, taken), cshare, strict=True)]
        suppliers = [{"name": nm, "share": float(s), "card": int(r.random() < ind_cfg["card"]), "price": 1.0,
                      "start": 0}
                     for nm, s in zip(_names(r, ns, taken), sshare, strict=True)]
        stale = r.random() < sp["stale_share"]
        margin = float(np.clip(r.normal(ind_cfg["margin"], 0.03), 0.05, 0.8))
        opex = w["opex_share_of_gross_profit"]
        c = Client(
            id=f"C{seed:02d}{i:03d}", name=name, industry=ind,
            margin=margin, revenue_base=rev,
            growth=float(r.normal(0.06, 0.08)), customers=customers, suppliers=suppliers,
            payroll=rev * margin * float(r.uniform(*opex["payroll"])),
            rent=rev * margin * float(r.uniform(*opex["rent"])),
            other_share=margin * float(r.uniform(*opex["other"])),
            cash0=rev * float(r.uniform(1.5, 4.0)),
            last_synced=n_months - 1 - (int(r.integers(1, 3)) if stale else 0),
        )
        k = _pick(r, {"0": w["events"]["rate"]["none"], "1": w["events"]["rate"]["one"],
                      "2": w["events"]["rate"]["two"]})
        kinds: list[str] = []
        while len(kinds) < int(k):
            kind = _pick(r, sp["event_mix"])
            if kind not in kinds:
                kinds.append(kind)
        for kind in kinds:
            c.events.append(_event(r, c, kind, w))
        out.append(c)
    return out, sp["industry_shock"]


def _event(r: np.random.Generator, c: Client, kind: str, w: dict) -> Event:
    eff = w["events"]["effects"][kind]
    start = int(r.integers(12, 22))
    top_c = sorted(c.customers, key=lambda x: -x["share"])
    top_s = sorted(c.suppliers, key=lambda x: -x["share"])
    if kind == "late_payers":
        return Event(kind, start, top_c[0]["name"], float(r.uniform(*eff["days_added"])))
    if kind == "margin_squeeze":
        target = top_s[int(r.integers(0, min(2, len(top_s))))]["name"]
        return Event(kind, start, target, float(r.uniform(*eff["price_up"])))
    if kind == "concentration":
        cand = top_c[2:] or top_c
        return Event(kind, start, cand[int(r.integers(len(cand)))]["name"], float(r.uniform(*eff["share"])))
    if kind == "cash_drain":
        return Event(kind, start, None, float(r.uniform(*eff["monthly_outflow_of_revenue"])))
    if kind == "new_supplier":
        name = f"{ADJ[int(r.integers(len(ADJ)))]} Wholesale Partners"
        return Event(kind, start, name, float(r.uniform(*eff["share_of_cogs"])))
    return Event(kind, start, None, float(r.uniform(*eff["foreign_share"])))


def generate(split: str, seed: int) -> World:
    w = load("world")
    n = w["months"]
    months = [month_label(w["first_month"], i) for i in range(n)]
    clients, shock = make_clients(split, seed)
    lines: list[tuple] = []
    for c in clients:
        lines += _books(c, months, shock, w, split, seed)
    return World(split, seed, months, clients, lines, shock)


def _books(c: Client, months: list[str], shock: dict, w: dict, split: str, seed: int) -> list[tuple]:
    r = rng_for(split, seed, "books", c.id)
    ind_cfg = w["industries"][c.industry]
    n = len(months)
    ev = {e.kind: e for e in c.events}
    rows: list[tuple] = []
    seq = 0

    def add(m, account, cp, cur, amount, doc, dtp=None, card=None):
        nonlocal seq
        seq += 1
        rows.append((f"{c.id}-{months[m]}-{seq:05d}", c.id, months[m], account, cp, cur, round(float(amount), 2),
                     doc, dtp, card))

    customers = [dict(x) for x in c.customers]
    if "fx_shift" in ev:
        e = ev["fx_shift"]
        k = max(2, len(customers) // 4)
        taken = {x["name"] for x in customers} | {s["name"] for s in c.suppliers}
        for nm in _names(r, k, taken):
            customers.append({"name": nm, "share": 0.0, "pay_days": float(r.uniform(*ind_cfg["pay_days"])),
                              "currency": "EUR" if r.random() < 0.6 else "GBP", "start": e.start, "fx": True})
    suppliers = [dict(s) for s in c.suppliers]
    if "new_supplier" in ev:
        suppliers.append({"name": ev["new_supplier"].target, "share": 0.0, "card": 1, "price": 1.0,
                          "start": ev["new_supplier"].start, "new": True})
    invoices = []  # (issue month, amount, paid_time)
    cash = c.cash0
    for m in range(n):
        moy = int(months[m][5:7])
        season = 1 + ind_cfg["season"] * math.sin(2 * math.pi * (moy - 8) / 12)
        rev_m = c.revenue_base * (1 + c.growth) ** (m / 12) * season * float(r.lognormal(0, 0.05))
        # customer weights this month
        weights = []
        for cu in customers:
            if m < cu["start"]:
                weights.append(0.0)
                continue
            wgt = cu["share"]
            if cu.get("fx"):
                wgt = ev["fx_shift"].size / max(1, sum(1 for x in customers if x.get("fx")))
            weights.append(wgt)
        base_total = sum(x["share"] for x in customers if not x.get("fx"))
        fx_total = sum(wt for wt, cu in zip(weights, customers, strict=True) if cu.get("fx"))
        scale = rev_m / max(1e-9, base_total) * (1 - fx_total) if fx_total else rev_m / max(1e-9, base_total)
        if "concentration" in ev and m >= ev["concentration"].start:
            e = ev["concentration"]
            share = e.size * min(1.0, (m - e.start + 1) / 3)
            j = next(k for k, cu in enumerate(customers) if cu["name"] == e.target)
            own = weights[j] * scale
            others = rev_m - own
            weights[j] = max(own, share / (1 - share) * others) / scale
        revenue_month = 0.0
        for cu, wt in zip(customers, weights, strict=True):
            if wt <= 0:
                continue
            amount = (wt * rev_m) if cu.get("fx") else wt * scale
            if amount < 50:
                continue
            parts = 2 if amount > 40000 and r.random() < 0.5 else 1
            for p in range(parts):
                a = amount / parts * float(r.lognormal(0, 0.04))
                dtp = max(0.0, cu["pay_days"] + float(r.normal(0, 6)))
                if "late_payers" in ev and cu["name"] == ev["late_payers"].target and m >= ev["late_payers"].start:
                    dtp += ev["late_payers"].size
                issue = m + (0.3 + 0.4 * p)
                paid = issue + dtp / 30.4
                invoices.append((m, a, paid))
                add(m, "revenue", cu["name"], cu["currency"], a, f"INV-{c.id}-{m:02d}-{len(invoices):05d}",
                    round(dtp, 1) if paid <= n else None)
                revenue_month += a
        if r.random() < w["one_off_invoice_rate"]:
            cu = customers[int(r.integers(len(customers)))]
            a = rev_m / max(1, len(customers)) * float(r.uniform(6, 12))
            dtp = cu["pay_days"]
            invoices.append((m, a, m + 0.5 + dtp / 30.4))
            add(m, "revenue", cu["name"], cu["currency"], a, f"INV-{c.id}-{m:02d}-X", round(dtp, 1))
            revenue_month += a
        margin = c.margin
        in_shock = shock and shock["from_month"] <= m < shock["from_month"] + shock["months"]
        if in_shock and c.industry == shock["industry"]:
            margin += shock["margin_points"]
        cogs_total = revenue_month * (1 - margin)
        sw = []
        for s in suppliers:
            if m < s["start"]:
                sw.append(0.0)
            elif s.get("new"):
                sw.append(-1.0)
            else:
                sw.append(s["share"])
        new_share = ev["new_supplier"].size if "new_supplier" in ev and m >= ev["new_supplier"].start else 0.0
        norm = sum(x for x in sw if x > 0)
        cogs_month = 0.0
        for s, wt in zip(suppliers, sw, strict=True):
            if wt == 0:
                continue
            share = new_share if wt < 0 else wt / norm * (1 - new_share)
            price = 1.0
            if "margin_squeeze" in ev and s["name"] == ev["margin_squeeze"].target and m >= ev["margin_squeeze"].start:
                price = 1 + ev["margin_squeeze"].size
            a = cogs_total * share * price * float(r.lognormal(0, 0.03))
            if a < 50:
                continue
            add(m, "cogs", s["name"], "USD", a, f"BILL-{c.id}-{m:02d}-{s['name'][:6]}", None, s["card"])
            cogs_month += a
        payroll = c.payroll * (1 + c.growth) ** (m / 12) * float(r.lognormal(0, 0.01))
        other = revenue_month * c.other_share * float(r.lognormal(0, 0.1))
        add(m, "payroll", "Payroll", "USD", payroll, f"PAY-{c.id}-{m:02d}")
        add(m, "rent", "Landlord", "USD", c.rent, f"RENT-{c.id}-{m:02d}")
        add(m, "other_opex", "Various", "USD", other, f"OPEX-{c.id}-{m:02d}")
        collections = sum(a for (_, a, paid) in invoices if m < paid <= m + 1)
        drain = c.revenue_base * ev["cash_drain"].size if "cash_drain" in ev and m >= ev["cash_drain"].start else 0.0
        cash += collections - cogs_month - payroll - c.rent - other - drain
        add(m, "cash_balance", "Bank", "USD", cash, f"BAL-{c.id}-{m:02d}")
        ar = sum(a for (im, a, paid) in invoices if im <= m and paid > m + 1)
        add(m, "ar_balance", "Receivables", "USD", ar, f"AR-{c.id}-{m:02d}")
    return rows


def write_synced(world: World, path: Path) -> Path:
    """The bank's copy of each client's books: everything up to that client's last sync."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE clients (client_id TEXT PRIMARY KEY, name TEXT, industry TEXT, home_currency TEXT,
                              last_synced TEXT);
        CREATE TABLE lines (line_id TEXT PRIMARY KEY, client_id TEXT, month TEXT, account TEXT, counterparty TEXT,
                            currency TEXT, amount REAL, doc TEXT, days_to_pay REAL, card INTEGER);
        CREATE INDEX lines_cma ON lines (client_id, account, month);
    """)
    synced = {c.id: world.months[c.last_synced] for c in world.clients}
    con.executemany("INSERT INTO clients VALUES (?,?,?,?,?)",
                    [(c.id, c.name, c.industry, "USD", synced[c.id]) for c in world.clients])
    con.executemany("INSERT INTO lines VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [ln for ln in world.lines if ln[2] <= synced[ln[1]]])
    con.commit()
    con.close()
    return path
