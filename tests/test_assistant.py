import sqlite3

import pytest

from lgc.assistant.models import Draft, Meter, Parse
from lgc.assistant.pipeline import Assistant, Design
from lgc.assistant.semantic import evaluate
from lgc.assistant.tools import Toolbox, ToolError
from lgc.paths import load

CFG = load("platform")


@pytest.fixture()
def books():
    con = sqlite3.connect(":memory:")
    con.executescript("""
        CREATE TABLE clients (client_id TEXT, name TEXT, industry TEXT, home_currency TEXT, last_synced TEXT);
        CREATE TABLE lines (line_id TEXT, client_id TEXT, month TEXT, account TEXT, counterparty TEXT,
                            currency TEXT, amount REAL, doc TEXT, days_to_pay REAL, card INTEGER);
        INSERT INTO clients VALUES ('A', 'Acme Ltd', 'retail', 'USD', '2026-09');
        INSERT INTO lines VALUES ('l1','A','2026-07','revenue','Big Co','USD',1000,'i1',30,NULL),
                                 ('l2','A','2026-08','revenue','Big Co','EUR',500,'i2',NULL,NULL),
                                 ('l3','A','2026-08','revenue','Small Co','USD',250,'i3',20,NULL),
                                 ('l4','A','2026-07','cogs','Steel Inc','USD',600,'b1',NULL,1),
                                 ('l5','A','2026-08','cogs','Steel Inc','USD',450,'b2',NULL,1),
                                 ('l6','A','2026-08','ar_balance','Receivables','USD',700,'a1',NULL,NULL),
                                 ('l7','A','2026-08','cash_balance','Bank','USD',4000,'c1',NULL,NULL);
    """)
    return Toolbox(con)


class Scripted:
    """A model whose answers are set by the test."""

    def __init__(self, tier, intent, numbers=None, names=None, confidence=0.9):
        self.tier, self.intent, self.numbers, self.names, self.conf = tier, intent, numbers, names, confidence
        self.compose_calls = 0

    def parse(self, text, attempt=0):
        return Parse(dict(self.intent), self.conf)

    def compose(self, text, facts, names, attempt=0):
        self.compose_calls += 1
        return Draft(list(self.numbers) if self.numbers is not None else list(facts),
                     list(self.names) if self.names is not None else list(names))


def lookup(metric, f, t):
    return {"type": "lookup", "metric": metric, "period": [f, t]}


def test_metrics_follow_the_catalogue(books):
    assert books.get_metric("A", "revenue", "2026-07", "2026-08").value == 1750
    gm = books.get_metric("A", "gross_margin", "2026-07", "2026-08")
    assert gm.value == pytest.approx((1750 - 1050) / 1750)
    assert sorted(gm.line_ids) == ["l1", "l2", "l3", "l4", "l5"]
    assert books.get_metric("A", "fx_share", "2026-07", "2026-08").value == pytest.approx(500 / 1750)
    assert books.get_metric("A", "dso", "2026-08", "2026-08").value == pytest.approx(700 / 1750 * 91)
    assert books.get_metric("A", "revenue", "2026-07", "2026-08", "cash_basis").value == 1250


def test_gaps_are_errors_with_reasons(books):
    with pytest.raises(ToolError) as e:
        books.get_metric("A", "revenue", "2026-10", "2026-10")
    assert e.value.code == "stale_data" and "2026-09" in e.value.message
    with pytest.raises(ToolError) as e:
        books.get_metric("A", "ebitda_forecast", "2026-07", "2026-08")
    assert e.value.code == "unknown_metric"
    with pytest.raises(ToolError):
        books.client("Z")


def test_formula_evaluator_only_does_arithmetic():
    assert evaluate("(a - b) / a", {"a": 4.0, "b": 1.0}) == 0.75
    with pytest.raises(ValueError):
        evaluate("__import__('os')", {})


def test_a_slipped_number_is_caught_retried_then_replaced_by_the_tool_value(books):
    small = Scripted("small", lookup("revenue", "2026-07", "2026-08"), numbers=[17500.0])
    large = Scripted("large", lookup("revenue", "2026-07", "2026-08"), numbers=[1750.0])
    a = Assistant(books, {"small": small, "large": large}, Design(compose_model="small"))
    ans = a.answer("q", "A", "revenue?")
    assert ans.numbers == [1750.0] and ans.verified and not ans.fallback and large.compose_calls == 1
    bad = Scripted("large", lookup("revenue", "2026-07", "2026-08"), numbers=[1.0])
    a = Assistant(books, {"small": small, "large": bad}, Design(compose_model="small"))
    ans = a.answer("q", "A", "revenue?")
    assert ans.fallback and ans.numbers == [1750.0]


def test_an_invented_number_fails_the_check_and_without_the_check_it_ships(books):
    m = Scripted("small", lookup("revenue", "2026-07", "2026-08"), numbers=[1750.0, 0.12])
    ok = Assistant(books, {"small": m, "large": m}, Design(compose_model="small")).answer("q", "A", "x")
    assert ok.numbers == [1750.0]
    raw = Assistant(books, {"small": m, "large": m}, Design(compose_model="small", verify=False)).answer("q", "A", "x")
    assert raw.numbers == [1750.0, 0.12]


def test_forecasts_and_unsynced_months_get_an_honest_no(books):
    m = Scripted("small", {"type": "unsupported", "unsupported": "forecast"})
    ans = Assistant(books, {"small": m, "large": m}, Design()).answer("q", "A", "next year?")
    assert ans.abstained and "forecast" in ans.text
    m = Scripted("small", lookup("cash_end", "2026-10", "2026-10"))
    ans = Assistant(books, {"small": m, "large": m}, Design()).answer("q", "A", "cash in October?")
    assert ans.abstained and ans.reason == "stale_data" and "2026-09" in ans.text


def test_unsure_parses_get_a_second_opinion(books):
    unsure = Scripted("small", lookup("revenue", "2026-07", "2026-07"), confidence=0.3)
    sure = Scripted("large", lookup("revenue", "2026-07", "2026-08"))
    ans = Assistant(books, {"small": unsure, "large": sure}, Design(compose_model="large")).answer("q", "A", "x")
    assert ans.intent["period"] == ["2026-07", "2026-08"]
    assert [c["tier"] for c in ans.calls][:2] == ["small", "large"]


def test_answers_carry_definition_and_source(books):
    m = Scripted("small", {"type": "compare", "metric": "revenue", "period": ["2026-08", "2026-08"],
                           "compare_to": ["2026-07", "2026-07"]})
    ans = Assistant(books, {"small": m, "large": m}, Design(compose_model="small")).answer("q", "A", "x")
    assert ans.numbers == pytest.approx([750.0, 1000.0, -0.25])
    assert "Source: 3 ledger lines" in ans.text and "accrual" in ans.text


def test_the_system_prompt_is_cached_after_the_first_call():
    m = Meter(CFG["models"])
    first = m.charge("small", "parse", 1000, 50, 10)
    second = m.charge("small", "parse", 1000, 50, 10)
    assert first["cached"] == 0 and second["cached"] == 1000 and second["cost"] < first["cost"]
