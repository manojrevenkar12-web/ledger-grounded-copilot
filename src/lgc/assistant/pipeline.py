"""One banker question in, one answer out: parse the question into a metric and a period, call the tools, have a
model write the answer as structured output, check every number against the tool results, and render the text
with its sources. If the books cannot answer, say so and why."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from lgc.assistant.models import Draft, Meter, ModelClient
from lgc.assistant.periods import describe
from lgc.assistant.semantic import Fact
from lgc.assistant.tools import Toolbox, ToolError
from lgc.paths import load


@dataclass
class Design:
    mode: str = "tools"                 # tools | raw (ledger lines pasted into the prompt)
    raw_model: str = "large"
    parse_model: str = "small"
    parse_escalation: str | None = "large"
    compose_model: str | None = None    # fixed model; None = use routing, then the configured default
    routing: dict | None = None         # question type -> model, learned from evals
    compose_escalation: str | None = "large"
    verify: bool = True
    model_definitions: bool = False     # the model picks its own metric definition (ablation)


@dataclass
class Answer:
    question_id: str
    client_id: str
    text: str
    numbers: list[float]
    names: list[str]
    abstained: bool
    reason: str = ""
    intent: dict = field(default_factory=dict)
    citations: int = 0
    verified: bool = False
    fallback: bool = False
    cost: float = 0.0
    latency: float = 0.0
    calls: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    qtype: str = ""


NAMES = {"revenue": "Revenue", "gross_margin": "Gross margin", "operating_profit": "Operating profit",
         "cash_end": "Cash at period end", "dso": "Days sales outstanding", "fx_share": "Foreign-currency revenue"}


def fmt(value: float, unit: str) -> str:
    if unit == "usd":
        return f"${value:,.0f}"
    if unit in ("ratio", "points"):
        return f"{100 * value:+.1f} pts" if unit == "points" else f"{100 * value:.1f}%"
    if unit == "days":
        return f"{value:.0f} days"
    return f"{value:,.2f}"


def matches(a: float, b: float, cfg: dict) -> bool:
    return abs(a - b) <= max(cfg["relative_tolerance"] * abs(b), cfg["points_tolerance"])


class Assistant:
    def __init__(self, tools: Toolbox, models: dict[str, ModelClient], design: Design, cfg: dict | None = None):
        self.tools, self.models, self.d = tools, models, design
        self.cfg = cfg or load("platform")
        self.meter = Meter(self.cfg["models"], self.cfg["cache"]["prefix"])
        self.tok = self.cfg["tokens"]

    # -------------------------------------------------------------------------------------------------------
    def answer(self, qid: str, client_id: str, text: str) -> Answer:
        start = len(self.meter.calls)
        trace: list[dict] = []
        t0 = time.perf_counter()
        if self.d.mode == "raw":
            ans = self._raw(qid, client_id, text, trace)
        else:
            ans = self._tools(qid, client_id, text, trace)
        calls = self.meter.calls[start:]
        ans.calls = calls
        ans.cost = sum(c["cost"] for c in calls)
        tool_spans = sum(1 for s in trace if s["span"].startswith("tool."))
        ans.latency = sum(c["latency"] for c in calls) + tool_spans * self.cfg["tool_latency_s"]
        trace.append({"span": "done", "wall_ms": round(1000 * (time.perf_counter() - t0), 2),
                      "cost_usd": round(ans.cost, 6), "abstained": ans.abstained, "reason": ans.reason})
        ans.trace = trace
        return ans

    def _raw(self, qid, client_id, text, trace) -> Answer:
        f, t = self.tools.last_months(client_id, 12)
        n = self.tools.ledger_lines(client_id, f, t)
        model = self.models[self.d.raw_model]
        self.meter.charge(model.tier, "answer_raw", self.tok["system_prompt"],
                          n * self.tok["per_ledger_line"] + self.tok["question"], self.tok["answer_output"])
        draft = model.answer_raw(text, n)
        trace.append({"span": "model.answer_raw", "tier": model.tier, "ledger_lines": n})
        if draft.abstained:
            return Answer(qid, client_id, "I can't answer that from the books.", [], [], True, "model_declined")
        body = ", ".join(f"{x:,.4g}" for x in draft.numbers)
        return Answer(qid, client_id, f"{', '.join(draft.names)} {body}".strip(), draft.numbers, draft.names, False)

    def _parse(self, text, trace) -> dict:
        m = self.models[self.d.parse_model]
        self.meter.charge(m.tier, "parse", self.tok["system_prompt"], self.tok["question"], self.tok["parse_output"])
        p = m.parse(text)
        trace.append({"span": "model.parse", "tier": m.tier, "confidence": round(p.confidence, 3),
                      "intent": p.intent})
        esc = self.d.parse_escalation
        if esc and esc != m.tier and p.confidence < self.cfg["parse"]["escalate_below_confidence"]:
            e = self.models[esc]
            self.meter.charge(e.tier, "parse", self.tok["system_prompt"], self.tok["question"],
                              self.tok["parse_output"])
            p = e.parse(text, attempt=1)
            trace.append({"span": "model.parse.escalated", "tier": e.tier, "confidence": round(p.confidence, 3),
                          "intent": p.intent})
        return p.intent

    def _definition(self, metric: str, text: str, trace) -> str:
        if not self.d.model_definitions:
            return "canonical"
        m = self.models[self._compose_tier({"type": "lookup"})]
        options = self.tools.sem.definitions(metric)
        self.meter.charge(m.tier, "write_sql", self.tok["system_prompt"], self.tok["question"], 120)
        choice = m.choose_definition(metric, options, text)
        trace.append({"span": "model.write_sql", "tier": m.tier, "definition": choice})
        return choice

    def _facts(self, client_id, intent, text, trace) -> tuple[list[Fact], list[str], dict]:
        typ = intent["type"]
        span = {"span": f"tool.{typ}", "args": {k: v for k, v in intent.items() if k != "type"}}
        trace.append(span)
        if typ in ("lookup", "ratio"):
            fact = self.tools.get_metric(client_id, intent["metric"], *intent["period"],
                                         definition=self._definition(intent["metric"], text, trace))
            return [fact], [], {}
        if typ == "compare":
            facts = self.tools.compare(client_id, intent["metric"], tuple(intent["period"]),
                                       tuple(intent["compare_to"]),
                                       definition=self._definition(intent["metric"], text, trace))
            return facts, [], {}
        if typ == "ranking":
            names, shares, ids = self.tools.top_counterparties(client_id, intent["kind"], *intent["period"],
                                                               intent.get("k", 3))
            facts = [Fact(f"share_{i + 1}", s, "ratio", tuple(intent["period"]), ids) for i, s in enumerate(shares)]
            return facts, names, {}
        if typ == "explain":
            gb, ga, drivers = self.tools.margin_drivers(client_id, tuple(intent["period"]),
                                                        tuple(intent["compare_to"]))
            top = [s for s, drag in drivers[:3] if drag > 0]
            return [gb, ga], top, {"drivers": drivers[:5]}
        raise ToolError("unsupported", "no tool for that kind of question")

    def _compose_tier(self, intent: dict) -> str:
        if self.d.compose_model:
            return self.d.compose_model
        if self.d.routing and intent.get("type") in self.d.routing:
            return self.d.routing[intent["type"]]
        return self.cfg["compose"]["default_model"]

    def _verify(self, draft: Draft, facts: list[Fact], names: list[str], intent: dict) -> str | None:
        if len(draft.numbers) != len(facts):
            return f"{len(draft.numbers)} numbers written, {len(facts)} supported"
        for x, f in zip(draft.numbers, facts, strict=True):
            if not matches(x, f.value, self.cfg["verify"]):
                return f"{x:.6g} does not match {f.name} = {f.value:.6g}"
        if intent["type"] == "ranking" and draft.names != names:
            return "names differ from the ranking"
        if intent["type"] == "explain" and (not draft.names or draft.names[0] not in names):
            return "named driver is not among the suppliers that moved the margin"
        return None

    def _tools(self, qid, client_id, text, trace) -> Answer:
        intent = self._parse(text, trace)
        qtype = intent.get("type", "")
        if qtype == "unsupported":
            why = {"forecast": "it asks for a forecast, and the books only hold what has happened",
                   "outside_books": "the client's books don't hold that"}.get(intent.get("unsupported"), "")
            return Answer(qid, client_id, f"I can't answer that from the books: {why}.", [], [], True,
                          "unsupported", intent, qtype=qtype)
        try:
            facts, names, extra = self._facts(client_id, intent, text, trace)
        except ToolError as e:
            trace.append({"span": "tool.error", "code": e.code, "message": e.message})
            return Answer(qid, client_id, f"I can't answer that yet: {e.message}.", [], [], True, e.code, intent,
                          qtype=qtype)
        tier = self._compose_tier(intent)
        draft, verified, fallback = None, False, False
        for attempt, t in enumerate([tier, self.d.compose_escalation or tier]):
            m = self.models[t]
            self.meter.charge(m.tier, "compose", self.tok["system_prompt"],
                              len(facts) * self.tok["per_tool_result"] + self.tok["question"],
                              self.tok["answer_output"])
            draft = m.compose(text, [f.value for f in facts], names, attempt)
            if not self.d.verify:
                trace.append({"span": "model.compose", "tier": m.tier, "verified": None})
                break
            problem = self._verify(draft, facts, names, intent)
            trace.append({"span": "model.compose", "tier": m.tier, "verify": problem or "ok"})
            if problem is None:
                verified = True
                break
        if self.d.verify and not verified:
            fallback = True
            draft = Draft([f.value for f in facts], names[:1] if intent["type"] == "explain" else names)
            trace.append({"span": "fallback.template", "why": "model output failed verification twice"})
        text_out = self._render(intent, facts, draft, names)
        cites = len({lid for f in facts for lid in f.line_ids})
        return Answer(qid, client_id, text_out, draft.numbers, draft.names, False, "", intent, cites, verified,
                      fallback, qtype=qtype)

    def _render(self, intent, facts, draft, names) -> str:
        nums = draft.numbers
        units = [f.unit for f in facts] + ["ratio"] * max(0, len(nums) - len(facts))
        shown = [fmt(x, u) for x, u in zip(nums, units, strict=False)]
        f0 = facts[0]
        n = len({i for f in facts for i in f.line_ids})
        src = f"Source: {n} ledger line{'s' if n != 1 else ''}; definition: {f0.says}."
        typ = intent["type"]
        if typ in ("lookup", "ratio"):
            return f"{NAMES.get(f0.name, f0.name)}, {describe(*f0.period)}: {shown[0]}. {src}"
        if typ == "compare":
            return (f"{NAMES.get(f0.name, f0.name)} {describe(*facts[0].period)}: {shown[0]} against "
                    f"{shown[1]} in {describe(*facts[1].period)} ({' '.join(shown[2:])}). {src}")
        if typ == "ranking":
            pairs = "; ".join(f"{n} {s}" for n, s in zip(draft.names, shown, strict=False))
            return f"Top {intent['kind']}, {describe(*f0.period)}: {pairs}. {src}"
        return (f"Gross margin went from {shown[1] if len(shown) > 1 else '?'} to {shown[0]}. The biggest drag was "
                f"{draft.names[0] if draft.names else 'unclear'}, whose costs grew faster than revenue. {src}")
