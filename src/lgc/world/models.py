"""How the simulated language models behave. They know the right answer (they are part of the simulation) and
get it wrong at the configured rates, so every design can be scored against the truth. The assistant only sees
what they return: structured output, the way a tool-calling model returns JSON."""

from __future__ import annotations

import math

from lgc.assistant.models import Draft, Parse
from lgc.paths import load
from lgc.world.books import World, rng_for
from lgc.world.questions import Question

SWAP = {"gross_margin": "operating_profit", "operating_profit": "gross_margin", "revenue": "operating_profit",
        "cash_end": "revenue", "dso": "fx_share", "fx_share": "dso"}


def _shift(label: str, k: int) -> str:
    y, m = int(label[:4]), int(label[5:7])
    i = y * 12 + m - 1 + k
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


class SimModel:
    def __init__(self, tier: str, world: World, questions: list[Question], salt: str = ""):
        cfg = load("world")
        self.tier, self.world, self.salt = tier, world, salt
        self.p = cfg["models"][tier]
        self.conf = cfg["models"]["confidence"]
        self.sig = cfg["models"]["signal_scan"]
        self.by_text = {q.text: q for q in questions}

    def add_questions(self, questions: list[Question]) -> None:
        self.by_text.update({q.text: q for q in questions})

    def _r(self, *parts):
        return rng_for(self.world.split, self.world.seed, self.tier, self.salt, *parts)

    # --- answering -------------------------------------------------------------------------------------------
    def parse(self, text: str, attempt: int = 0) -> Parse:
        q = self.by_text.get(text)
        r = self._r("parse", text, attempt)
        right = float(r.beta(*self.conf["right"]))
        wrong = float(r.beta(*self.conf["wrong"]))
        if q is None:
            return Parse({"type": "unsupported", "unsupported": "unknown"}, right)
        if q.type == "unanswerable":
            if r.random() < self.p["parse_misses_unsupported"]:
                return Parse({"type": "lookup", "metric": "revenue", "period": ["2025-11", "2026-10"]}, wrong)
            return Parse(dict(q.intent), right)
        if r.random() < self.p["parse_error"]["hard" if q.hard else "plain"]:
            return Parse(self._perturb(dict(q.intent), r), wrong)
        return Parse(dict(q.intent), right)

    def _perturb(self, intent: dict, r) -> dict:
        if intent["type"] == "ranking":
            intent["kind"] = "suppliers" if intent["kind"] == "customers" else "customers"
            return intent
        if r.random() < 0.5 and intent.get("metric") in SWAP and intent["type"] != "explain":
            intent["metric"] = SWAP[intent["metric"]]
            return intent
        f, t = intent["period"]
        k = -3 if f != t else -1
        intent["period"] = [_shift(f, k), _shift(t, k)]
        return intent

    def compose(self, text: str, facts: list[float], names: list[str], attempt: int = 0) -> Draft:
        r = self._r("compose", text, attempt)
        nums = list(facts)
        for i in range(len(nums)):
            if r.random() < self.p["compose_slip"]:
                kind = int(r.integers(3))
                if kind == 0:
                    nums[i] = nums[i] * (1000 if abs(nums[i]) < 1 else 0.001)
                elif kind == 1 and len(nums) > 1:
                    j = (i + 1) % len(nums)
                    nums[i], nums[j] = nums[j], nums[i]
                else:
                    nums[i] = nums[i] * (1 + float(r.choice([-1, 1])) * float(r.uniform(0.03, 0.12)))
        if r.random() < self.p["compose_invent"]:
            nums.append(round(float(r.uniform(0.02, 0.3)), 3))
        q = self.by_text.get(text)
        out_names = list(names)
        if q is not None and q.type == "explain" and names:
            target = q.expect["names"][0]
            others = [n for n in names if n != target]
            if target in names and (r.random() >= self.p["explain_wrong"] or not others):
                out_names = [target]
            else:
                out_names = [others[int(r.integers(len(others)))] if others else names[0]]
        return Draft(nums, out_names)

    def answer_raw(self, text: str, n_lines: int) -> Draft:
        q = self.by_text.get(text)
        r = self._r("raw", text)
        if q is None:
            return Draft([], [], abstained=True)
        if q.type == "unanswerable":
            if r.random() < self.p["raw_abstain"]:
                return Draft([], [], abstained=True)
            return Draft([float(r.uniform(1e5, 5e6))], [])
        if q.type == "stale":
            if r.random() < self.p["raw_abstain"] * 0.3:
                return Draft([], [], abstained=True)
            return Draft([float(r.uniform(1e5, 5e6))], [])
        p_right = math.exp(-n_lines / self.p["raw_line_scale"])
        nums = [v if r.random() < p_right else v * (1 + float(r.choice([-1, 1])) * float(r.uniform(0.03, 0.2)))
                for v in q.expect["values"]]
        names = list(q.expect["names"])
        if names and r.random() >= p_right * (1 - (self.p["explain_wrong"] if q.type == "explain" else 0)):
            names = names[1:] + names[:1] if len(names) > 1 else ["Various"]
        return Draft(nums, names)

    def choose_definition(self, metric: str, options: list[str], text: str) -> str:
        r = self._r("definition", metric, text)
        if len(options) > 1 and r.random() < self.p["sql_definition_error"]:
            return options[1 + int(r.integers(len(options) - 1))]
        return options[0]

    # --- signals ---------------------------------------------------------------------------------------------
    def scan(self, client_id: str, month: int) -> list[str]:
        """Read a monthly summary of one client's books and say which changes look important."""
        r = self._r("scan", client_id, month)
        c = self.world.client(client_id)
        flags = [e.kind for e in c.events
                 if e.start <= month <= e.start + 2 and r.random() < self.sig["recall"][self.tier] / 2]
        shock = self.world.shock
        in_shock = (shock and c.industry == shock["industry"]
                    and shock["from_month"] <= month < shock["from_month"] + shock["months"])
        if in_shock and r.random() < self.sig["false_alarm_in_industry_shock"] and "margin_squeeze" not in flags:
            flags.append("margin_squeeze")
        if r.random() < self.sig["false_alarm_per_client_month"][self.tier]:
            kinds = ["late_payers", "margin_squeeze", "concentration", "cash_drain", "new_supplier", "fx_shift"]
            flags.append(kinds[int(r.integers(len(kinds)))])
        return sorted(set(flags))

    def review(self, client_id: str, month: int, kind: str) -> bool:
        """Given a detector's candidate with the client's history and its peers, keep it or drop it."""
        r = self._r("review", client_id, month, kind)
        c = self.world.client(client_id)
        real = any(e.kind == kind and e.start <= month <= e.start + 3 for e in c.events)
        return r.random() < (self.sig["review_keeps_true"] if real else 1 - self.sig["review_drops_false"])
