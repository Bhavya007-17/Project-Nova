import pytest

from nova import cli


def test_default_command_runs_tray(monkeypatch):
    calls = []
    monkeypatch.setattr("nova.app.run", lambda: calls.append("run") or 0)
    assert cli.main([]) == 0
    assert cli.main(["run"]) == 0
    assert calls == ["run", "run"]


def test_doctor_dispatch(monkeypatch):
    monkeypatch.setattr("nova.doctor.main", lambda: 1)
    assert cli.main(["doctor"]) == 1


def test_eval_and_bench_dispatch(monkeypatch):
    seen = []
    monkeypatch.setattr("nova.evals.main", lambda **kw: seen.append(("eval", kw)) or 0)
    monkeypatch.setattr("nova.bench_llm.main", lambda models, **kw: seen.append(("bench", models, kw)) or 0)
    assert cli.main(["eval", "--tier1", "--model", "qwen3.5:4b", "--device", "cpu", "--limit", "5"]) == 0
    assert cli.main(["bench-llm", "a:1b", "b:2b", "--devices", "gpu,arc", "--save"]) == 0
    assert seen[0] == ("eval", {"model": "qwen3.5:4b", "device": "cpu", "tier1_only": True, "limit": 5,
                                "misses": True})
    assert seen[1] == ("bench", ("a:1b", "b:2b"), {"devices": ("gpu", "arc"), "cpu_cases": 40, "save": True})


def test_eval_sessions_flags_parse(monkeypatch):
    seen = []
    monkeypatch.setattr("nova.session_eval.main", lambda **kw: seen.append(kw) or 0)
    monkeypatch.setattr("nova.evals.main", lambda **kw: seen.append("intents") or 0)
    assert cli.main(["eval", "--sessions"]) == 0
    assert cli.main(["eval", "--sessions", "--replay", "1", "--device", "gpu", "--quiet"]) == 0
    assert seen == [{"replay": 0, "model": None, "device": None, "misses": True},
                    {"replay": 1, "model": None, "device": "gpu", "misses": False}]
    with pytest.raises(SystemExit):
        cli.main(["eval", "--replay", "1"])  # the replay is of a session
    with pytest.raises(SystemExit):
        cli.main(["eval", "--sessions", "--tier1"])  # sessions run Tier 0 -> Tier 1 as live


def test_say_and_latency_dispatch(monkeypatch):
    seen = []
    monkeypatch.setattr("nova.say.main", lambda text, dry=False, chrome_wait=0.0: seen.append((text, dry)) or 0)
    monkeypatch.setattr("nova.latency.main", lambda since=None, check=False: seen.append(("latency", since, check))
                        or (1 if check else 0))
    assert cli.main(["say", "open chrome"]) == 0
    assert cli.main(["say", "--dry", "new tab"]) == 0
    assert cli.main(["latency"]) == 0
    assert cli.main(["latency", "--since", "30m", "--check"]) == 1  # the check's exit code comes through (fix F5)
    assert seen == [("open chrome", False), ("new tab", True), ("latency", None, False), ("latency", "30m", True)]


def test_say_needs_text():
    with pytest.raises(SystemExit):
        cli.main(["say"])


def test_listen_dispatch(monkeypatch, tmp_path):
    seen = {}

    def fake(device=None, wavs=(), seconds=None, gate=False):
        seen.update(device=device, wavs=wavs, seconds=seconds, gate=gate)
        return 0

    monkeypatch.setattr("nova.listen.main", fake)
    assert cli.main(["listen"]) == 0
    assert seen == {"device": None, "wavs": (), "seconds": None, "gate": False}
    wav = tmp_path / "a.wav"
    assert cli.main(["listen", "--device", "Jabra", "--wav", str(wav), "--seconds", "30", "--gate"]) == 0
    assert seen == {"device": "Jabra", "wavs": [wav], "seconds": 30.0, "gate": True}


def test_keys_probe_dispatch(monkeypatch):
    seen = []
    monkeypatch.setattr("nova.keyprobe.main", lambda seconds=20.0, raw=False: seen.append((seconds, raw)) or 0)
    assert cli.main(["keys", "--probe"]) == 0
    assert cli.main(["keys", "--probe", "--seconds", "5", "--raw"]) == 0
    assert seen == [(20.0, False), (5.0, True)]
    with pytest.raises(SystemExit):
        cli.main(["keys"])  # --probe is the only thing it does


def test_bench_stt_dispatch(monkeypatch):
    seen = []
    monkeypatch.setattr("nova.stt.bench.run", lambda live=0, backend="parakeet": seen.append((live, backend)) or 0)
    assert cli.main(["bench-stt"]) == 0
    assert cli.main(["bench-stt", "--live", "5"]) == 0
    assert cli.main(["bench-stt", "--backend", "both"]) == 0
    assert seen == [(0, "parakeet"), (5, "parakeet"), (0, "parakeet"), (0, "sherpa")]


def test_bench_stt_set_dispatch(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr("nova.stt.bench.run_set", lambda folder, backends: seen.append((folder, backends)) or 0)
    assert cli.main(["bench-stt", "--set", str(tmp_path)]) == 0
    assert cli.main(["bench-stt", "--set", str(tmp_path), "--backend", "both"]) == 0
    assert seen == [(tmp_path, ("parakeet",)), (tmp_path, ("parakeet", "sherpa"))]


def test_record_set_dispatch(monkeypatch):
    seen = []
    monkeypatch.setattr("nova.recordset.main", lambda **kw: seen.append(kw) or 0)
    assert cli.main(["record-set"]) == 0
    assert cli.main(["record-set", "--list", "--seconds", "5", "--device", "Jabra"]) == 0
    assert seen == [{"list_only": False, "seconds": 4.0, "device": None},
                    {"list_only": True, "seconds": 5.0, "device": "Jabra"}]
