"""Which decodes run for speech nobody addressed (fix F2): partials only while the name can still come, the final only
for short utterances, unless he claimed it (a key, a session, the name...)."""

import pytest

from nova.hearing import FinalVerdict, final_verdict, wants_partial

W, F = 1.25, 2.5


@pytest.mark.parametrize("end_s", [0.4, 1.25, 3.0, 9.0])
@pytest.mark.parametrize("heard_s", [0.0, 0.8, 1.3])
def test_claimed_speech_decodes_every_partial(end_s, heard_s):
    assert wants_partial(claimed=True, end_s=end_s, heard_s=heard_s, window_s=W)


@pytest.mark.parametrize(("end_s", "heard_s", "want"), [
    (0.4, 0.0, True),  # the name can still come
    (0.83, 0.42, True),
    (1.25, 0.83, True),  # the last look ends at the window
    (1.28, 0.83, False),  # past the window: only the last look (scheduled by the worker) runs
    (1.0, 1.28, False),  # the window was looked at and had no name
    (5.0, 1.28, False),
])
def test_unclaimed_partials_stop_at_the_window(end_s, heard_s, want):
    assert wants_partial(claimed=False, end_s=end_s, heard_s=heard_s, window_s=W) is want


@pytest.mark.parametrize(("claimed", "speech_s", "heard_s", "verdict"), [
    (True, 9.0, 0.0, FinalVerdict.KEEP),  # a key / a session / the name: always
    (True, 0.5, 1.3, FinalVerdict.KEEP),
    (False, 0.6, 0.42, FinalVerdict.KEEP),  # "Nova?": short, never depends on a partial
    (False, 1.2, 0.0, FinalVerdict.KEEP),
    (False, 2.5, 1.28, FinalVerdict.KEEP),  # "Nova, open Chrome" at 2 s: still short
    (False, 2.6, 1.28, FinalVerdict.DROP),  # long, and the first 1.25 s had no name
    (False, 9.9, 1.28, FinalVerdict.DROP),
    (False, 2.6, 0.83, FinalVerdict.WAIT),  # long, the last look isn't back yet
    (False, 9.9, 0.0, FinalVerdict.WAIT),
])
def test_final_verdict_table(claimed, speech_s, heard_s, verdict):
    assert final_verdict(claimed=claimed, speech_s=speech_s, heard_s=heard_s, window_s=W, short_s=F) is verdict


def test_a_short_limit_under_the_window_still_keeps_utterances_inside_the_window():
    """The prompt's original rule (keep the final only within W) is the special case short_s <= window_s."""
    assert final_verdict(claimed=False, speech_s=1.0, heard_s=0.4, window_s=W, short_s=0.5) is FinalVerdict.KEEP
    assert final_verdict(claimed=False, speech_s=1.3, heard_s=1.3, window_s=W, short_s=0.5) is FinalVerdict.DROP
