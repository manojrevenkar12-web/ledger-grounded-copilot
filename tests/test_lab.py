import pytest

pytestmark = pytest.mark.pipeline


@pytest.fixture(scope="module")
def dev_run():
    from lgc.lab import report
    from lgc.lab.run import run_world

    return run_world("dev", 1, report.routing())


def test_semantic_layer_reproduces_the_truth_when_the_question_is_understood(dev1):
    from lgc.assistant.models import Draft, Parse
    from lgc.assistant.pipeline import Assistant, Design
    from lgc.evals.score import score

    w, qs, tools, _, _ = dev1
    by = {q.text: q for q in qs}

    class Oracle:
        tier = "large"

        def parse(self, text, attempt=0):
            return Parse(dict(by[text].intent), 0.99)

        def compose(self, text, facts, names, attempt=0):
            q = by[text]
            return Draft(list(facts), [q.expect["names"][0]] if q.type == "explain" else list(names))

    o = Oracle()
    a = Assistant(tools, {"small": o, "medium": o, "large": o}, Design())
    for q in qs:
        ans = a.answer(q.id, q.client_id, q.text)
        assert score(ans.numbers, ans.names, ans.abstained, q.expect) in ("correct", "correct_abstain"), q.text


def test_assistant_beats_the_status_quo_on_accuracy_and_cost(dev_run):
    a, raw = dev_run["answers"]["platform"], dev_run["answers"]["raw_large"]
    assert a["accuracy"] > raw["accuracy"] + 0.1
    assert a["confidently_wrong"] < raw["confidently_wrong"] / 3
    assert a["usd_per_1000_answers"] < raw["usd_per_1000_answers"] / 10
    assert a["checked_share"] == 1.0


def test_ablations_show_what_each_part_is_for(dev_run):
    d = dev_run["answers"]
    assert d["platform_no_verifier"]["confidently_wrong"] > d["platform"]["confidently_wrong"]
    assert d["platform_model_definitions"]["accuracy"] < d["platform"]["accuracy"]
    assert d["platform_small_only"]["accuracy"] < d["platform"]["accuracy"]
    assert d["platform_large_only"]["usd_per_1000_answers"] > 3 * d["platform"]["usd_per_1000_answers"]


def test_peers_cut_false_alarms_and_the_model_scan_costs_more_for_less(dev_run):
    s = dev_run["signals"]
    assert s["classical_peers"]["precision"] > s["classical"]["precision"]
    assert s["classical_peers"]["precision"] > s["llm_scan"]["precision"]
    assert s["classical_peers"]["usd_per_1000_clients_per_month"] == 0
    assert s["llm_scan"]["usd_per_1000_clients_per_month"] > s["hybrid"]["usd_per_1000_clients_per_month"]
