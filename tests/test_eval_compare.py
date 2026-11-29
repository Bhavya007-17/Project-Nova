from nova.eval_compare import compare_rows


def _row(group, ok, got="x", text="t"):
    return {"group": group, "ok": ok, "got": got, "text": text}


LIMITS = {"bootstrap_rounds": 200, "seed": 1, "max_false_action_rise": 0}


def test_identical_runs_report_no_diffs_and_pass():
    rows = {"a": _row("positive", True), "b": _row("negative", True)}
    result = compare_rows(rows, dict(rows), ref="main", split="test", limits=LIMITS)
    assert not result.failed and "per-row diffs: none" in result.report


def test_a_new_false_action_fails_the_gate_and_is_listed():
    base = {"n1": _row("negative", True, "no plan", "nice weather"), "p1": _row("positive", True)}
    head = {"n1": _row("negative", False, "open Weather", "nice weather"), "p1": _row("positive", True)}
    result = compare_rows(base, head, ref="main", split="test", limits=LIMITS)
    assert result.failed and result.false_rise == 1
    assert "BROKE" in result.report and "nice weather" in result.report


def test_the_allowed_rise_comes_from_the_limits():
    base = {"n1": _row("negative", True)}
    head = {"n1": _row("negative", False)}
    assert not compare_rows(base, head, ref="r", split="dev", limits={**LIMITS, "max_false_action_rise": 1}).failed


def test_rows_only_on_one_side_are_counted_not_paired():
    result = compare_rows({"a": _row("positive", True), "gone": _row("positive", True)}, {"a": _row("positive", True)},
                          ref="main", split="all", limits=LIMITS)
    assert "1 only in main" in result.report
