import math

from nova.evalstats import interval, mcnemar_exact, paired_bootstrap


def test_mcnemar_exact_matches_the_binomial_test():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(5, 5) == 1.0
    assert math.isclose(mcnemar_exact(10, 2), 0.03857421875)  # 2 * P(X <= 2), X ~ Bin(12, 0.5)
    assert mcnemar_exact(2, 10) == mcnemar_exact(10, 2)
    assert mcnemar_exact(0, 6) < 0.05 < mcnemar_exact(1, 5)


def test_paired_bootstrap_is_repeatable_and_brackets_the_change():
    a = [True, True, False, False] * 25
    b = [True, True, True, False] * 25
    first = paired_bootstrap(a, b, rounds=500, seed=7)
    assert first == paired_bootstrap(a, b, rounds=500, seed=7)
    assert first.estimate == 0.25 and first.low < 0.25 < first.high


def test_identical_runs_have_a_zero_width_interval():
    same = [True, False, True]
    diff = paired_bootstrap(same, same, rounds=200, seed=1)
    assert (diff.estimate, diff.low, diff.high) == (0.0, 0.0, 0.0)
    rate = interval(same, rounds=200, seed=1)
    assert rate.low <= rate.estimate <= rate.high
