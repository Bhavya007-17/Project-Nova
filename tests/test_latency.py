"""`nova latency`: p50 / p95 per command type from the trace log (SPEC §16)."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from nova import paths
from nova.latency import (GUIDE_RING, TASK_PICK, TASK_STEP, Budgets, load_budgets, main, parse_since, read_records,
                          records_since, render, summarize)


def rec(kind="command", type_="open_app", start=100.0, total=300.0, ok=True, via="key"):
    return {"kind": kind, "type": type_, "start_ms": start, "total_ms": total, "ok": ok, "via": via}


def test_percentiles_per_command_type():
    records = [rec(start=s, total=s + 200) for s in (100, 200, 300, 400, 500)] + [rec(type_="volume", start=50)]
    rows = {row.name: row for row in summarize(records)}
    assert rows["open_app"].count == 5 and rows["open_app"].p50 == 300 and rows["open_app"].p95 == 480
    assert rows["volume"].count == 1 and rows["volume"].p50 == 50
    assert rows["all commands"].count == 6


def test_speech_to_text_row_and_skips():
    records = [{"kind": "utterance", "final_ms": 180.0}, {"kind": "utterance", "final_ms": 220.0},
               rec(start=None, ok=False, type_="none"), {"kind": "gate"}]
    rows = {row.name: row for row in summarize(records)}
    assert rows["speech → text"].p50 == 200
    assert "none" not in rows  # nothing ran: no start time


def test_say_commands_are_kept_apart():
    rows = {row.name: row for row in summarize([rec(via="say"), rec()])}
    assert rows["open_app"].count == 1 and rows["(typed) open_app"].count == 1


def test_commands_that_asked_first_are_listed_apart():
    asked = {**rec(start=3000), "asked": "clarify"}
    rows = {row.name: row for row in summarize([asked, rec(start=100)])}
    assert rows["open_app (asked first)"].p50 == 3000 and rows["all commands"].count == 1


def test_task_hops_get_rows_of_their_own():
    def task(**times):
        return {**rec(type_="task"), "steps": [{"action": "task", "ok": True, "ms": 5000.0, "method": "task",
                                                "detail": "", **times}]}

    records = [task(pick_ms=[600, 700, 800], step_ms=[1500, 1700]), task(pick_ms=[650], ring_ms=[500, 700]),
               task(pick_ms=["x"]), rec()]
    rows = {row.name: row for row in summarize(records)}
    assert rows[TASK_PICK].count == 4 and rows[TASK_PICK].p50 == 675
    assert rows[TASK_STEP].count == 2 and rows[TASK_STEP].p50 == 1600
    assert rows[GUIDE_RING].count == 2 and rows[GUIDE_RING].p95 == 690
    assert rows["task"].count == 3  # the whole task is still a command row
    shown = render(list(rows.values()))
    assert TASK_PICK in shown and "0/4" not in shown  # a hop has no ok / not ok


def test_read_and_render(tmp_path):
    path = tmp_path / "traces.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in [rec(), rec(type_="layout", start=900)]) + "\nnot json\n",
                    encoding="utf-8")
    (tmp_path / "traces.jsonl.1").write_text(json.dumps(rec(start=50)) + "\n", encoding="utf-8")
    records = read_records(path)
    assert len(records) == 3
    text = render(summarize(records))
    assert "open_app" in text and "layout" in text and "p95" in text


def test_paths_per_tier_and_device():
    records = [{**rec(start=40), "tier": "0"}, {**rec(start=900), "tier": "1", "device": "gpu"},
               {**rec(start=1100), "tier": "1", "device": "gpu"}, {**rec(start=2100), "tier": "1", "device": "cpu"},
               {**rec(start=950, via="say"), "tier": "1", "device": "gpu"}]
    rows = {row.name: row for row in summarize(records)}
    assert rows["tier 0"].count == 1 and rows["tier 1 GPU"].count == 2 and rows["tier 1 GPU"].p50 == 1000
    assert rows["tier 1 CPU"].p50 == 2100 and rows["(typed) tier 1 GPU"].count == 1


def test_talk_commands_are_their_own_path():
    records = [{**rec(start=40), "tier": "0"},
               {**rec(start=500), "tier": "0", "talk": True, "queue_ms": None},
               {**rec(start=1700), "tier": "0", "talk": True, "queue_ms": 1100.0},
               {**rec(start=1300), "tier": "1", "device": "gpu", "talk": True, "queue_ms": None}]
    rows = {row.name: row for row in summarize(records)}
    assert rows["tier 0"].count == 1 and rows["tier 0"].p50 == 40  # outside a session only
    assert rows["session tier 0"].count == 2 and rows["session tier 0"].p50 == 550  # the queue wait taken out
    assert rows["session tier 1 GPU"].p50 == 1300
    assert rows["session queue wait"].count == 1 and rows["session queue wait"].p50 == 1100
    assert rows["all commands"].count == 4


def test_dictation_segments_from_the_pause_and_from_speech():
    records = [
        {"kind": "dictation", "after_pause_ms": 80.0, "total_ms": 690.0, "llm": "pending", "landed": True},
        {"kind": "dictation", "after_pause_ms": 90.0, "total_ms": 700.0, "llm": "off", "landed": None},
        {"kind": "dictation", "after_pause_ms": 95.0, "total_ms": 705.0, "llm": "off", "landed": False},
        {"kind": "dictation", "after_pause_ms": 5000.0, "total_ms": 9000.0, "initial": True},  # includes the plan
        {"kind": "dictation_fix", "after_pause_ms": 1100.0, "total_ms": 1700.0, "applied": "yes"},
        {"kind": "dictation_fix", "llm": "clean"},  # nothing to fix: no timing
    ]
    rows = {row.name: row for row in summarize(records)}
    assert rows["dictation segment"].count == 3 and rows["dictation segment"].ok == 2
    assert rows["dictation segment"].p50 == 90.0 and rows["dictation segment"].total_p50 == 700.0
    assert rows["  misheard word fixed"].p50 == 1100.0


def test_click_rungs_get_rows_per_rung_and_per_answer():  # fix F4
    def click(rung, ok=True):
        return {**rec(type_="ui_click", ok=ok), "steps": [{"action": "ui_click", "ok": ok, "ms": 900.0, "method": "",
                                                           "detail": "", "click_rung": rung}]}

    records = [click({"answered": "page", "page": 40.0}), click({"answered": "page", "page": 60.0}),
               click({"answered": "model", "page": 50.0, "chrome_ui": 30.0, "model": 700.0}),
               click({"answered": "", "page": 20.0}, ok=False), click({"answered": "page", "page": "x"}), rec()]
    rows = {row.name: row for row in summarize(records)}
    assert rows["click rung page"].count == 4 and rows["click rung page"].p50 == 45
    assert rows["click rung model"].count == 1 and rows["click rung model"].p50 == 700
    assert rows["click by page"].count == 2 and rows["click by page"].p50 == 50 and rows["click by page"].ok == 2
    assert rows["click by model"].p50 == 780  # the whole ladder
    assert rows["click by nothing"].ok == 0
    shown = render(list(rows.values()))
    assert "click by model" in shown and "2/2" in shown and "1/1" in shown
    assert "click rows" in shown


# fix F5: budgets as data, --since and --check

def clicked(start, answered=None, tier="0", queue=None, **extra):
    step = {"action": "ui_click", "ok": True, "ms": 100.0, "method": "", "detail": ""}
    if answered is not None:
        step["click_rung"] = {"answered": answered, answered or "page": 50.0}
    return {**rec(type_="ui_click", start=start), "tier": tier, "talk": True, "queue_ms": queue, "steps": [step],
            **extra}


def test_clicks_are_a_path_of_their_own():
    records = [{**rec(start=400), "tier": "0", "talk": True, "queue_ms": None},
               clicked(500, "page"), {**clicked(700), "type": "page_click", "queue_ms": 200.0},
               clicked(600, "uia"), clicked(2000, "numbers"),
               clicked(1400, "model", tier="1", device="gpu"), {**clicked(450, "page"), "via": "say"}]
    rows = {row.name: row for row in summarize(records)}
    assert rows["session tier 0"].count == 1 and rows["session tier 0"].p50 == 400  # no clicks in it
    assert rows["click"].count == 2 and rows["click"].p50 == 500  # Chrome's ladder or no rung; the queue wait out
    assert rows["native click"].count == 1 and rows["native click"].p50 == 600  # UIA answered
    assert rows["click → numbers"].count == 1  # the numbers wait for him: no budget
    assert "click → vision" not in rows
    assert rows["click tier 1 GPU"].p50 == 1400
    assert rows["(typed) click"].count == 1
    assert rows["ui_click"].count == 4 and rows["all commands"].count == 6


def write_budgets(tmp_path, text):
    path = tmp_path / "budgets.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_budgets_file_parses(tmp_path):
    budgets = load_budgets(write_budgets(tmp_path, "min_samples: 3\nbudgets:\n  tier 0: 500\n  click: 1500.5\n"))
    assert budgets == Budgets({"tier 0": 500.0, "click": 1500.5}, 3)
    assert load_budgets(write_budgets(tmp_path, "budgets:\n  tier 0: 500\n")).min_samples == 5  # the default


@pytest.mark.parametrize("text", ["budgets:\n  tier 0: fast\n", "budgets:\n  tier 0: -5\n", "budgets:\n  tier 0: true\n",
                                  "min_samples: 5\n", "budgets: [500]\n", "min_samples: 0\nbudgets:\n  tier 0: 5\n",
                                  "- just\n- a list\n", "budgets: {tier 0: 500\n"])
def test_bad_budgets_files_are_refused(tmp_path, text):
    with pytest.raises(ValueError):
        load_budgets(write_budgets(tmp_path, text))


def test_shipped_budgets_are_spec_16():
    budgets = load_budgets(paths.CONFIG / "latency_budgets.yaml")
    assert budgets.min_samples == 5
    assert budgets.p95 == {
        "tier 0": 500, "tier 1 GPU": 1200, "tier 1 CPU": 2500,
        "session tier 0": 800, "session tier 1 GPU": 1500, "session tier 1 CPU": 2500,
        "click": 1500, "native click": 1000, "click rung vision": 1500, "dictation segment": 1000,
        TASK_PICK: 1500, TASK_STEP: 2000, GUIDE_RING: 800,
    }


EST = timezone(timedelta(hours=-5))
NOW = datetime(2026, 12, 10, 15, 0, tzinfo=EST)


@pytest.mark.parametrize(("text", "expected"), [
    ("30m", NOW - timedelta(minutes=30)), ("2h", NOW - timedelta(hours=2)), ("1d", NOW - timedelta(days=1)),
    (" 45 M ", NOW - timedelta(minutes=45)),
    ("2026-12-10T14:05-05:00", datetime(2026, 12, 10, 14, 5, tzinfo=EST)),
    ("2026-12-10", datetime(2026, 12, 10).astimezone()),  # no zone: this laptop's
    ("2026-12-10 14:05", datetime(2026, 12, 10, 14, 5).astimezone()),
])
def test_since_takes_a_time_or_how_long_ago(text, expected):
    assert parse_since(text, now=NOW) == expected


@pytest.mark.parametrize("text", ["yesterday", "5x", "", "-2h", "2026-13-01"])
def test_since_refuses_what_it_cannot_read(text):
    with pytest.raises(ValueError):
        parse_since(text, now=NOW)


def test_since_keeps_records_from_then_on():
    records = [{"ts": "2026-12-10T13:59:59.999-05:00", "n": 1}, {"ts": "2026-12-10T14:00:00.000-05:00", "n": 2},
               {"ts": "2026-12-10T20:30:00.000+01:00", "n": 3},  # 14:30 EST
               {"n": 4}, {"ts": "not a time", "n": 5}, {"ts": 5, "n": 6}]
    kept = records_since(records, datetime(2026, 12, 10, 14, 0, tzinfo=EST))
    assert [r["n"] for r in kept] == [2, 3]


def traces(tmp_path, starts, ts="2026-12-10T14:30:00.000-05:00"):
    path = tmp_path / "traces.jsonl"
    with path.open("a", encoding="utf-8") as file:
        for start in starts:
            file.write(json.dumps({**rec(start=start), "tier": "0", "talk": True, "queue_ms": None, "ts": ts}) + "\n")
    return path


BUDGETS = "min_samples: 5\nbudgets:\n  session tier 0: 800\n  click: 1500\n"


def test_check_is_green_then_red_after_a_fixture_is_made_slow(tmp_path, capsys):
    budgets = write_budgets(tmp_path, BUDGETS)
    path = traces(tmp_path, [300, 320, 340, 360, 380])
    assert main(path, check=True, budgets_path=budgets) == 0
    shown = capsys.readouterr().out
    assert "800" in shown and "within budget" in shown and "OVER" not in shown
    path.write_text("", encoding="utf-8")
    traces(tmp_path, [300, 320, 340, 360, 2000])  # p95 = 1664 ms
    assert main(path, check=True, budgets_path=budgets) == 1
    shown = capsys.readouterr().out
    assert "OVER" in shown and "session tier 0" in shown.splitlines()[-1]


def test_check_skips_rows_with_too_few_samples(tmp_path, capsys):
    path = traces(tmp_path, [3000, 3000, 3000, 3000])
    assert main(path, check=True, budgets_path=write_budgets(tmp_path, BUDGETS)) == 0
    assert "fewer than 5" in capsys.readouterr().out


def test_check_with_since_leaves_older_sessions_out(tmp_path, capsys):
    path = traces(tmp_path, [3000] * 5, ts="2026-12-09T20:00:00.000-05:00")
    traces(tmp_path, [300] * 5)
    budgets = write_budgets(tmp_path, BUDGETS)
    assert main(path, check=True, budgets_path=budgets) == 1
    assert main(path, since="2026-12-10T00:00-05:00", check=True, budgets_path=budgets) == 0
    capsys.readouterr()


def test_bad_since_or_budgets_file_is_a_usage_error(tmp_path, capsys):
    path = traces(tmp_path, [300] * 5)
    assert main(path, since="whenever") == 2
    assert main(path, check=True, budgets_path=write_budgets(tmp_path, "budgets: [1]\n")) == 2
    assert main(path, check=True, budgets_path=tmp_path / "missing.yaml") == 2
    assert "whenever" in capsys.readouterr().err


def test_plain_latency_has_no_budget_column(tmp_path, capsys):
    assert main(traces(tmp_path, [300] * 5)) == 0
    assert "budget" not in capsys.readouterr().out


def test_a_click_vision_found_is_a_path_of_its_own():  # fix F6: after every other rung, not inside "click"
    rows = {row.name: row for row in summarize([clicked(500, "page"), clicked(2300, "vision")])}
    assert rows["click"].count == 1 and rows["click → vision"].p50 == 2300
    assert rows["click rung vision"].count == 1
