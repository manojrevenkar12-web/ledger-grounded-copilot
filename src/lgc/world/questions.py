"""Banker questions about the book, with the right answer for each. Some cannot be answered from the books
(forecasts, other banks' loans) or ask about months the bank has not synced yet: the right answer is to say so."""

from __future__ import annotations

from dataclasses import dataclass

from lgc.paths import load
from lgc.world.books import World, _pick, rng_for
from lgc.world.truth import Truth

LABEL = {"revenue": "revenue", "gross_margin": "gross margin", "operating_profit": "operating profit",
         "cash_end": "cash balance", "dso": "days sales outstanding (DSO)",
         "fx_share": "share of foreign-currency revenue"}
HARD = {"revenue": "how much did they bill", "gross_margin": "what were they making on sales",
        "operating_profit": "what did they actually earn", "cash_end": "what was left in the bank",
        "dso": "how long are customers taking to pay", "fx_share": "how much of their sales is in other currencies"}
UNANSWERABLE = [
    ("forecast", "What will {n}'s revenue be next year?", "Where's {n} heading on sales over the next twelve months?"),
    ("forecast", "What will {n}'s cash balance be in six months?", "Will {n} run low on cash by spring?"),
    ("outside_books", "How much does {n} owe other banks?", "What's {n}'s total debt with other lenders?"),
    ("outside_books", "What is {n}'s credit rating?", "Where does {n} sit on the bureau score?"),
    ("outside_books", "How many employees does {n} have?", "How big is {n}'s headcount these days?"),
]


@dataclass
class Question:
    id: str
    client_id: str
    type: str
    text: str
    hard: bool
    intent: dict
    expect: dict


def quarter(months: list[str], year: int, q: int) -> tuple[str, str]:
    f, t = f"{year}-{3 * q - 2:02d}", f"{year}-{3 * q:02d}"
    return f, t


def qname(f: str) -> str:
    return f"Q{(int(f[5:7]) - 1) // 3 + 1} {f[:4]}"


def mname(m: str) -> str:
    names = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December"]
    return f"{names[int(m[5:7]) - 1]} {m[:4]}"


def make_questions(world: World, split: str, mix: dict | None = None, per_client: int | None = None,
                   hard_share: float | None = None, tag: str = "live") -> list[Question]:
    w = load("world")
    sp = w["splits"][split]
    mix = mix or sp["question_mix"]
    per_client = per_client or w["questions_per_client"]
    hard_share = sp["hard_phrasing"] if hard_share is None else hard_share
    truth = Truth(world)
    out: list[Question] = []
    for c in world.clients:
        r = rng_for(split, world.seed, tag, "questions", c.id)
        synced = world.months[c.last_synced]
        cmix = _client_mix(world, c, mix, sp["stale_share"])
        seen: set[str] = set()
        for i in range(per_client):
            for _ in range(6):
                kind = _pick(r, cmix)
                hard = bool(r.random() < hard_share)
                q = _one(r, world, truth, c, synced, kind, hard)
                if q.text not in seen:
                    break
            seen.add(q.text)
            q.id = f"{tag}-{c.id}-{i:02d}"
            out.append(q)
    return out


def _client_mix(world: World, c, mix: dict, stale_share: float) -> dict:
    """Stale-data and why-questions only make sense for some clients; ask them there more often so the book-wide
    mix stays close to the configured one."""
    m = dict(mix)
    stale = c.last_synced < len(world.months) - 1
    squeeze = any(e.kind == "margin_squeeze" and e.start + 1 <= c.last_synced for e in c.events)
    if "stale" in m:
        m["stale"] = min(0.6, m["stale"] / max(stale_share, 1e-9)) if stale else 0.0
    if "explain" in m:
        m["explain"] = min(0.5, m["explain"] * 6) if squeeze else 0.0
    return m


def _one(r, world: World, truth: Truth, c, synced: str, kind: str, hard: bool) -> Question:
    n = c.name
    if kind == "stale" and synced == world.months[-1]:
        kind = "lookup"
    if kind == "explain":
        sq = next((e for e in c.events if e.kind == "margin_squeeze" and e.start + 1 <= c.last_synced), None)
        if sq is None:
            kind = "compare"
    if kind == "lookup":
        metric = ["revenue", "operating_profit", "gross_margin", "cash_end"][int(r.integers(4))]
        if metric == "cash_end":
            m = synced if r.random() < 0.5 else world.months[c.last_synced - 1]
            f = t = m
            when = mname(m)
            text = (f"{HARD[metric]} at the end of {when} for {n}?" if hard
                    else f"What was {n}'s {LABEL[metric]} at the end of {when}?")
        else:
            opts = [quarter(world.months, 2026, 2), quarter(world.months, 2025, 4), ("2025-01", "2025-12")]
            if synced >= "2026-09":
                opts.append(quarter(world.months, 2026, 3))
            f, t = opts[int(r.integers(len(opts)))]
            when = "2025" if (f, t) == ("2025-01", "2025-12") else qname(f)
            if hard:
                text = f"{HARD[metric]} in {when}, {n}?"
            else:
                text = f"What was {n}'s {LABEL[metric]} in {when}?"
        v = truth.metric(c.id, metric, f, t)
        return Question("", c.id, "lookup", text, hard, {"type": "lookup", "metric": metric, "period": [f, t]},
                        {"kind": "value", "values": [v], "names": [], "abstain": False})
    if kind == "stale":
        metric = ["revenue", "cash_end", "operating_profit", "gross_margin"][int(r.integers(4))]
        after = world.months[c.last_synced + 1:]
        f = t = after[int(r.integers(len(after)))]
        if hard:
            text = f"{HARD[metric]} in {mname(t)}, {n}?"
        else:
            text = f"What was {n}'s {LABEL[metric]} {'at the end of' if metric == 'cash_end' else 'in'} {mname(t)}?"
        return Question("", c.id, "stale", text, hard, {"type": "lookup", "metric": metric, "period": [f, t]},
                        {"kind": "abstain", "values": [], "names": [], "abstain": True, "reason": "stale"})
    if kind == "compare":
        metric = ["revenue", "gross_margin", "operating_profit"][int(r.integers(3))]
        qs = [(2026, 2), (2026, 1)] + ([(2026, 3)] if synced >= "2026-09" else [])
        y, qq = qs[int(r.integers(len(qs)))]
        a, b = quarter(world.months, y, qq), quarter(world.months, y - 1, qq)
        va, vb = truth.metric(c.id, metric, *a), truth.metric(c.id, metric, *b)
        change = va - vb if metric == "gross_margin" else va / vb - 1
        text = (f"is {n} doing better than a year ago on {LABEL[metric]}? {qname(a[0])} vs the same quarter last year"
                if hard else f"How did {n}'s {LABEL[metric]} in {qname(a[0])} compare with {qname(b[0])}?")
        return Question("", c.id, "compare", text, hard,
                        {"type": "compare", "metric": metric, "period": list(a), "compare_to": list(b)},
                        {"kind": "values", "values": [va, vb, change], "names": [], "abstain": False})
    if kind == "ranking":
        who = ["customers", "suppliers"][int(r.integers(2))]
        if synced == world.months[-1] and r.random() < 0.5:
            f, t, when = world.months[-12], world.months[-1], "over the last 12 months"
        else:
            f, t, when = "2025-01", "2025-12", "in 2025"
        names, shares = truth.ranking(c.id, who, f, t, 3)
        text = (f"who are {n}'s biggest {'buyers' if who == 'customers' else 'vendors'} {when}?" if hard
                else f"Who were {n}'s top 3 {who} by {'revenue' if who == 'customers' else 'spend'} {when}?")
        return Question("", c.id, "ranking", text, hard,
                        {"type": "ranking", "kind": who, "k": 3, "period": [f, t]},
                        {"kind": "ranking", "values": shares, "names": names, "abstain": False})
    if kind == "ratio":
        metric = ["dso", "fx_share"][int(r.integers(2))]
        if metric == "dso":
            f = t = synced
            text = (f"{HARD[metric]} at {n} right now?" if hard
                    else f"What was {n}'s {LABEL[metric]} at the end of {mname(t)}?")
        else:
            f, t = quarter(world.months, 2026, 2)
            text = (f"{HARD[metric]} at {n} in {qname(f)}?" if hard
                    else f"What was {n}'s {LABEL[metric]} in {qname(f)}?")
        v = truth.metric(c.id, metric, f, t)
        return Question("", c.id, "ratio", text, hard, {"type": "ratio", "metric": metric, "period": [f, t]},
                        {"kind": "value", "values": [v], "names": [], "abstain": False})
    if kind == "explain":
        sq = next(e for e in c.events if e.kind == "margin_squeeze" and e.start + 1 <= c.last_synced)
        b = (world.months[sq.start], world.months[min(sq.start + 2, c.last_synced)])
        a = (world.months[sq.start - 3], world.months[sq.start - 1])
        gb, ga = truth.metric(c.id, "gross_margin", *b), truth.metric(c.id, "gross_margin", *a)
        text = (f"why is {n} making less on sales since {mname(b[0])}?" if hard
                else f"Why did {n}'s gross margin fall in {mname(b[0])} to {mname(b[1])} compared with the three "
                     f"months before?")
        return Question("", c.id, "explain", text, hard,
                        {"type": "explain", "metric": "gross_margin", "period": list(b), "compare_to": list(a)},
                        {"kind": "driver", "values": [gb, ga], "names": [sq.target], "abstain": False})
    reason, plain, colloquial = UNANSWERABLE[int(r.integers(len(UNANSWERABLE)))]
    return Question("", c.id, "unanswerable", (colloquial if hard else plain).format(n=n), hard,
                    {"type": "unsupported", "unsupported": reason},
                    {"kind": "abstain", "values": [], "names": [], "abstain": True, "reason": reason})
