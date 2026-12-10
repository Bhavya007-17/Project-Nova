"""`nova latency`: p50 / p95 per command type from the trace log (SPEC §16)."""

import json

from nova.latency import GUIDE_RING, TASK_PICK, TASK_STEP, read_records, render, summarize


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
