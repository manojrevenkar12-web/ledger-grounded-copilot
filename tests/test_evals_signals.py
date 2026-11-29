from lgc.evals.harness import learn_routing, paired, standardised
from lgc.evals.score import score
from lgc.signals.detect import zscore


def test_scoring_separates_the_dangerous_errors():
    assert score([], [], True, {"abstain": True}) == "correct_abstain"
    assert score([5.0], [], False, {"abstain": True}) == "missed_abstain"
    assert score([], [], True, {"abstain": False, "kind": "value", "values": [1.0]}) == "unnecessary_abstain"
    assert score([1.004], [], False, {"abstain": False, "kind": "value", "values": [1.0]}) == "correct"
    assert score([1.1], [], False, {"abstain": False, "kind": "value", "values": [1.0]}) == "wrong"


def test_paired_verdicts():
    same = [True] * 90 + [False] * 10
    assert paired(same, same)["verdict"] == "no measurable change"
    worse = [True] * 70 + [False] * 30
    assert paired(worse, same)["verdict"] == "worse"
    shuffled = [False] * 10 + [True] * 90
    assert paired(shuffled, same)["verdict"] == "just different"


def test_a_change_in_mix_is_not_a_change_in_quality():
    types = ["easy"] * 80 + ["hard"] * 20
    ok = [True] * 80 + [True] * 10 + [False] * 10
    types2 = ["easy"] * 20 + ["hard"] * 80
    ok2 = [True] * 20 + [True] * 40 + [False] * 40
    w = {"easy": 0.8, "hard": 0.2}
    assert abs(standardised(types, ok, w) - standardised(types2, ok2, w)) < 1e-9


def test_routing_picks_the_cheapest_good_enough_model_and_keeps_thin_types_on_the_strongest():
    res = {"small": (["a"] * 30 + ["b"] * 30 + ["c"] * 5, [True] * 30 + [True] * 20 + [False] * 10 + [True] * 5),
           "large": (["a"] * 30 + ["b"] * 30 + ["c"] * 5, [True] * 30 + [True] * 29 + [False] + [True] * 5)}
    table = learn_routing(res, ["small", "large"], 0.02, min_cases=20)
    assert table == {"a": "small", "b": "large", "c": "large"}


def test_one_big_invoice_does_not_move_a_robust_baseline():
    series = [0.1] * 12 + [0.1, 0.1, 0.9]
    assert zscore(series, 14, 9, 0.01) > 10  # the spike itself is extreme ...
    assert abs(zscore(series + [0.1, 0.1, 0.1], 17, 9, 0.01)) < 1  # ... and gone once it passes
