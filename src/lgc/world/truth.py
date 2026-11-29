"""The right answers, computed in plain Python from the complete books (not the bank's synced copy, and not
through the assistant's SQL). These follow the agreed business definitions in config/semantic.yaml."""

from __future__ import annotations

from collections import defaultdict

from lgc.world.books import World


class Truth:
    def __init__(self, world: World):
        self.w = world
        self.idx = {m: i for i, m in enumerate(world.months)}
        self.by: dict[tuple[str, str], list[tuple]] = defaultdict(list)
        for ln in world.lines:
            self.by[(ln[1], ln[3])].append(ln)

    def _sum(self, cid: str, account: str, f: str, t: str, cond=None) -> float:
        return sum(ln[6] for ln in self.by[(cid, account)] if f <= ln[2] <= t and (cond is None or cond(ln)))

    def _snap(self, cid: str, account: str, t: str) -> float:
        return sum(ln[6] for ln in self.by[(cid, account)] if ln[2] == t)

    def _back(self, t: str, k: int) -> str:
        return self.w.months[max(0, self.idx[t] - k)]

    def metric(self, cid: str, name: str, f: str, t: str) -> float:
        rev = self._sum(cid, "revenue", f, t)
        if name == "revenue":
            return rev
        if name == "gross_margin":
            return (rev - self._sum(cid, "cogs", f, t)) / rev
        if name == "operating_profit":
            costs = sum(self._sum(cid, a, f, t) for a in ("cogs", "payroll", "rent", "other_opex"))
            return rev - costs
        if name == "cash_end":
            return self._snap(cid, "cash_balance", t)
        if name == "dso":
            return self._snap(cid, "ar_balance", t) / self._sum(cid, "revenue", self._back(t, 2), t) * 91
        if name == "fx_share":
            return self._sum(cid, "revenue", f, t, lambda ln: ln[5] != "USD") / rev
        raise KeyError(name)

    def ranking(self, cid: str, kind: str, f: str, t: str, k: int) -> tuple[list[str], list[float]]:
        account = "revenue" if kind == "customers" else "cogs"
        tot: dict[str, float] = defaultdict(float)
        for ln in self.by[(cid, account)]:
            if f <= ln[2] <= t:
                tot[ln[4]] += ln[6]
        total = sum(tot.values())
        top = sorted(tot.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
        return [n for n, _ in top], [v / total for _, v in top]
