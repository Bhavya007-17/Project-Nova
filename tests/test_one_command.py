"""Fix F4b: one command at a time. With talks off (the default), the name and the key give one command, the island
closes after it, and the 8 s follow-up window comes back. The talk code stays reachable with ``Machine(talks=True)``."""

from catalog_fixture import CATALOG

from nova.brain.tier0 import Tier0Resolver
from nova.gate import Env, WakeName
from nova.keys import DoubleTap, Press, Release
from nova.state import (
    DONE_S,
    FOLLOW_UP_S,
    TAP_WAIT_S,
    WAKE_WAIT_S,
    Command,
    Dictation,
    Done,
    EndUtterance,
    Heard,
    Ignored,
    Machine,
    Power,
    SpeechStart,
    State,
    TalkEvent,
    Tick,
    WakeHeard,
    Woke,
    step,
)

ALWAYS = Env(WakeName.of("Nova"), True, Tier0Resolver(CATALOG))
NAME_ONLY = Env(WakeName.of("Nova"), False, Tier0Resolver(CATALOG))


class Run:
    def __init__(self, machine=None):
        self.m = machine or Machine()
        self.effects = ()
        self.all = []

    def __call__(self, *events):
        for event in events:
            result = step(self.m, event)
            self.m, self.effects = result.machine, result.effects
            self.all.extend(result.effects)
        return self

    def has(self, kind):
        return [e for e in self.effects if isinstance(e, kind)]

    def ever(self, kind):
        return [e for e in self.all if isinstance(e, kind)]


def heard(utterance, text, at, env=ALWAYS):
    return Heard(utterance, text, at, env)


def test_talks_are_off_by_default():
    assert Machine().talks is False
    assert Machine(talks=True).talks is True


def test_name_and_command_run_once_then_the_island_closes():
    run = Run()(SpeechStart(1, 1.0), WakeHeard(1, 1.3))
    assert run.m.state is State.LISTENING  # the island comes up at the name
    run(heard(1, "Nova, open Notepad and type hi", 2.5))
    commands = run.has(Command)
    assert len(commands) == 1 and commands[0].decision.text == "open Notepad and type hi"
    assert run.m.state is State.THINKING and run.m.talk is None
    run(Done(True, 4.0))
    assert run.m.state is State.DONE and run.m.deadline == 4.0 + DONE_S
    assert run.m.follow_up_until == 4.0 + FOLLOW_UP_S
    run(Tick(4.0 + DONE_S))
    assert run.m.state is State.IDLE and run.m.talk is None
    assert not run.ever(TalkEvent)


def test_a_run_of_commands_needs_the_name_once():
    run = Run()(SpeechStart(1, 1.0), heard(1, "Nova, open Chrome", 2.0), Done(True, 3.0))
    run(SpeechStart(2, 5.0), heard(2, "scroll down", 6.0, NAME_ONLY))
    assert run.has(Command) and run.has(Command)[0].decision.via == "follow-up"
    run(Done(True, 7.0))
    # The window starts again after each command: 7 + 8 s, not 3 + 8 s.
    run(SpeechStart(3, 13.0), heard(3, "type hello", 14.0, NAME_ONLY))
    assert run.has(Command) and run.has(Command)[0].decision.via == "follow-up"
    run(Done(True, 15.0))
    run(SpeechStart(4, 15.0 + FOLLOW_UP_S + 1.0), heard(4, "type hello", 15.0 + FOLLOW_UP_S + 2.0, NAME_ONLY))
    assert not run.has(Command) and run.has(Ignored)[0].decision.via == "off"
    assert not run.ever(TalkEvent)


def test_without_the_name_only_safe_commands_run_after_the_window():
    later = 1.0 + FOLLOW_UP_S + 60.0
    run = Run()(SpeechStart(1, 1.0), heard(1, "Nova, open Chrome", 2.0), Done(True, 3.0), Tick(3.0 + DONE_S))
    run(SpeechStart(2, later), heard(2, "open Spotify", later + 1.0))
    assert run.has(Command) and run.has(Command)[0].decision.via == "always"
    run(Done(True, later + 2.0), Tick(later + 2.0 + DONE_S))
    late = later + 2.0 + FOLLOW_UP_S + 1.0
    run(SpeechStart(3, late), heard(3, "type hello", late + 1.0))
    assert not run.has(Command) and run.has(Ignored)[0].decision.via == "needs-name"
    assert not run.ever(TalkEvent)


def test_name_alone_listens_for_one_command():
    run = Run()(SpeechStart(1, 1.0), heard(1, "Nova", 1.5))
    assert run.has(Woke) and run.m.state is State.LISTENING and run.m.session.trigger == "wake"
    assert run.m.deadline == 1.5 + WAKE_WAIT_S and run.m.talk is None
    run(SpeechStart(2, 2.0), heard(2, "open Chrome", 3.0, NAME_ONLY))
    assert run.has(Command) and run.m.talk is None
    run(Done(True, 4.0), Tick(4.0 + DONE_S))
    assert run.m.state is State.IDLE and not run.ever(TalkEvent)


def test_name_alone_then_nothing_goes_back_to_idle():
    run = Run()(SpeechStart(1, 1.0), heard(1, "Nova", 1.5), Tick(1.5 + WAKE_WAIT_S))
    assert run.m.state is State.IDLE and not run.ever(TalkEvent)


def test_a_hold_is_one_command():
    run = Run()(Press("chord", 1.0), SpeechStart(1, 1.2), Release("chord", 2.5, 1.5, hold=True))
    assert run.has(EndUtterance)
    run(heard(1, "open Notepad and type hi", 3.0, NAME_ONLY))
    assert len(run.has(Command)) == 1 and run.m.talk is None
    run(Done(True, 4.0))
    assert run.m.follow_up_until == 4.0 + FOLLOW_UP_S
    run(Tick(4.0 + DONE_S))
    assert run.m.state is State.IDLE and not run.ever(TalkEvent)


def test_a_hold_with_nothing_said_goes_back_to_idle():
    run = Run()(Press("chord", 1.0), Release("chord", 2.0, 1.0, hold=True))
    assert run.m.state is State.IDLE and run.m.talk is None and not run.ever(TalkEvent)


def test_a_tap_listens_for_one_command():
    run = Run()(Press("chord", 1.0), Release("chord", 1.2, 0.2, hold=False))
    assert run.m.state is State.LISTENING and run.m.deadline == 1.2 + TAP_WAIT_S and run.m.talk is None
    run(SpeechStart(1, 2.0))
    run(heard(1, "open Chrome", 3.0, NAME_ONLY))
    assert len(run.has(Command)) == 1
    run(Done(True, 4.0), Tick(4.0 + DONE_S))
    assert run.m.state is State.IDLE and not run.ever(TalkEvent)


def test_a_tap_then_silence_goes_back_to_idle():
    run = Run()(Press("chord", 1.0), Release("chord", 1.2, 0.2, hold=False), Tick(1.2 + TAP_WAIT_S))
    assert run.m.state is State.IDLE and not run.ever(TalkEvent)


def test_a_double_tap_still_starts_dictation():
    run = Run()(Press("chord", 1.0), Release("chord", 1.1, 0.1, hold=False), DoubleTap("chord", 1.3))
    assert run.m.state is State.DICTATING and run.has(Dictation)[0].on and not run.ever(TalkEvent)


def test_talks_on_still_opens_a_talk():
    run = Run(Machine(talks=True))(SpeechStart(1, 1.0), heard(1, "Nova, open Chrome", 2.0))
    assert [e.what for e in run.ever(TalkEvent)] == ["opened"]


def test_power_off_and_on_keeps_talks_off():
    run = Run()(Power(False, 1.0), Power(True, 2.0))
    assert run.m.talks is False
    run = Run(Machine(talks=True))(Power(False, 1.0), Power(True, 2.0))
    assert run.m.talks is True
