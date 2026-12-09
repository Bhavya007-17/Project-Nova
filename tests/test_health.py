"""The health line (fix F2): one key=value line per minute from counters, pure maths + one meter beat."""

from nova.health import Decodes, HealthMeter, Sample, health_line

_NONE = Decodes()


def _sample(at, cycles, decodes=_NONE, late=0, reinstalls=0, mic="Microphone Array", brain="Brain ready"):
    return Sample(at=at, cycles=cycles, rss_mb=612.4, decodes=decodes, hook_late=late, hook_reinstalls=reinstalls,
                  mic=mic, brain=brain)


def test_line_is_per_minute_deltas():
    before = _sample(100.0, 1_000, Decodes(utterances=2, partials=10, finals=3, partial_s=1.0, final_s=0.5, skipped=1),
                     late=1, reinstalls=1)
    after = _sample(220.0, 1_000 + 6_000_000, Decodes(utterances=6, partials=30, finals=7, partial_s=4.0, final_s=1.5,
                                                      skipped=3), late=1, reinstalls=2)
    line = health_line(before, after, hz=1_000_000.0)  # 6 M cycles over 120 s at 1 M/s = 5 % of one core
    fields = dict(part.split("=", 1) for part in line.split(" ") if "=" in part and not part.startswith(("mic", "brain")))
    assert fields["cpu_pct"] == "5.0"
    assert fields["rss_mb"] == "612"
    assert fields["utterances_pm"] == "2.0"
    assert fields["partials_pm"] == "10.0"
    assert fields["finals_pm"] == "2.0"
    assert fields["skipped_pm"] == "1.0"
    assert fields["decode_s_pm"] == "2.00"  # (3.0 + 1.0) s over 2 min
    assert fields["partial_s_pm"] == "1.50"
    assert fields["hook_late"] == "0"
    assert fields["hook_reinstalls"] == "1"
    assert 'mic="Microphone Array"' in line
    assert line.endswith('brain="Brain ready"')


def test_line_quotes_names_with_spaces_and_quotes():
    line = health_line(_sample(0.0, 0), _sample(60.0, 0, mic='USB "PnP" mic', brain=""), hz=1.0)
    assert "mic=\"USB 'PnP' mic\"" in line
    assert 'brain="-"' in line


def test_zero_interval_does_not_divide_by_zero():
    line = health_line(_sample(5.0, 10), _sample(5.0, 10), hz=1.0)
    assert "cpu_pct=0.0" in line


def test_meter_logs_one_line_per_beat():
    lines = []
    clock = iter([0.0, 60.0, 120.0])
    cycles = iter([0, 600, 1200])
    beats = iter([False, False, True])  # stop.wait(): two beats, then stop

    def wait(seconds):
        assert seconds == 60.0
        return next(beats)

    meter = HealthMeter(
        decodes=Decodes, hook=lambda: (0, 0), mic=lambda: "m", brain=lambda: "b",
        hz=lambda: 10.0, cycles=lambda: next(cycles), clock=lambda: next(clock), rss=lambda: 1.0, log=lines.append,
    )
    meter.run(wait)
    assert len(lines) == 2
    assert all("cpu_pct=100.0" in line for line in lines)  # 600 cycles / 60 s at 10 Hz
