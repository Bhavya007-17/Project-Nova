"""What the island shows (SPEC §6): the pure reducer from bus events to the view."""

from nova.config import Settings, Triggers
from nova.events import (
    WARMING,
    AlwaysListeningChanged,
    BrainProgress,
    Asking,
    ClausesSkipped,
    ConfigChanged,
    CommandFinished,
    DictatedText,
    FinalTranscript,
    Gated,
    Guiding,
    JobChip,
    MicChanged,
    PartialTranscript,
    PinToggled,
    SpeechReady,
    StateChanged,
    StepsChanged,
    TalkChanged,
)
from nova.island.view import ACCENTS, PASSTHROUGH_END, TEACHING_NOTE, View, fresh_index, reduce

READY = reduce(View(), SpeechReady(True, "parakeet"))


def feed(view, *events):
    for event in events:
        view = reduce(view, event)
    return view


def go(old, new, why=""):
    return StateChanged(old, new, why or new, "copilot", 0.0)


def partial(utterance, text, windowed=False):
    return PartialTranscript(utterance, text, windowed)


def final(utterance, text):
    return FinalTranscript(utterance, text, text, "key", 100.0, 200.0, 1000.0)


def gated(utterance, text, accepted=True, wake_only=False):
    return Gated(utterance, accepted, "key", text, text, "why", False, wake_only, 0.0)


# --- fresh words -------------------------------------------------------------------------------------


def test_fresh_index_marks_where_new_words_start():
    assert fresh_index("open", "open chrome") == 4
    assert fresh_index("open chr", "open chrome") == 4  # a word that grew counts as new
    assert fresh_index("open chrome", "open chrome") == len("open chrome")
    assert fresh_index("", "open") == 0
    assert fresh_index("close", "open chrome") == 0
    assert fresh_index("open  my", "open  my thermo") == len("open  my")


# --- a key session ------------------------------------------------------------------------------------


def test_hold_talk_release_done_collapse():
    view = feed(READY, go("idle", "listening", "Copilot key"))
    assert view.state == "listening" and view.open and view.visible and not view.expanded
    assert view.placeholder == "Listening…" and view.accent == ACCENTS["listening"]
    view = feed(view, partial(1, "open"))
    assert (view.words, view.final, view.fresh) == ("open", False, 0)
    view = feed(view, partial(1, "open chrome"))
    assert view.fresh == 4
    view = feed(view, go("listening", "thinking", "heard you"))
    assert view.state == "thinking" and view.words == "open chrome"  # live words stay until the final
    view = feed(view, final(1, "Open Chrome."), gated(1, "Open Chrome."))
    assert view.words == "Open Chrome." and view.final
    view = feed(view, CommandFinished(True, "Opened Chrome"), go("thinking", "done", "Opened Chrome"))
    assert (view.state, view.icon, view.result) == ("done", "ok", "Opened Chrome")
    view = feed(view, go("done", "idle"))
    assert view.state == "hidden" and not view.visible
    assert view.result == "Opened Chrome"  # still on the pill while it collapses


def test_placeholder_says_what_is_wrong_first():
    view = reduce(View(), go("idle", "listening"))
    assert view.placeholder == "Loading speech…"
    assert reduce(view, SpeechReady(False, "no model")).placeholder == "Speech-to-text isn't working"
    view = feed(view, SpeechReady(True, "ok"), MicChanged(False, "Mic", "no mic found"))
    assert view.placeholder == "No mic — no mic found"
    assert reduce(view, MicChanged(True, "Mic", "listening")).placeholder == "Listening…"


def test_a_newer_utterance_takes_over_and_older_ones_are_ignored():
    view = feed(READY, go("idle", "listening"), partial(3, "hello there"))
    view = reduce(view, partial(2, "late words"))
    assert view.words == "hello there"
    view = reduce(view, partial(4, "open"))
    assert (view.words, view.utterance, view.fresh) == ("open", 4, 0)


def test_live_words_only_while_a_session_listens():
    assert reduce(READY, partial(1, "chatter in the room")).words == ""  # hidden
    view = feed(READY, go("idle", "listening"), partial(1, "open"), go("listening", "thinking"))
    assert reduce(view, partial(1, "open chrome and")).words == "open"
    assert reduce(view, final(2, "someone else")).words == "open"  # not this session's utterance


def test_windowed_partials_show_the_tail_without_fading():
    view = feed(READY, go("idle", "listening"), partial(1, "the end of a long sentence", windowed=True))
    assert view.windowed and view.fresh == len(view.words)
    view = reduce(view, final(1, "The whole long sentence."))
    assert not view.windowed and view.final


def test_name_alone_clears_the_words_for_the_command():
    view = feed(READY, go("idle", "listening"), partial(1, "Nova"), final(1, "Nova"), gated(1, "", wake_only=True))
    assert (view.words, view.utterance) == ("", None)
    assert reduce(view, partial(2, "open spotify")).words == "open spotify"


def test_always_listening_command_starts_fresh_and_shows_the_command():
    old = feed(READY, go("idle", "listening"), partial(1, "old"), StepsChanged(("Chrome",)), go("listening", "acting"),
               CommandFinished(True, "Opened Chrome"), go("acting", "done"), go("done", "idle"))
    view = feed(old, go("idle", "thinking", "always"))
    assert (view.words, view.steps, view.result) == ("", (), "")
    view = reduce(view, gated(7, "open spotify"))
    assert view.words == "open spotify" and view.final


def test_follow_up_command_from_done_starts_fresh():
    view = feed(READY, go("idle", "thinking"), gated(1, "open chrome"), StepsChanged(("Chrome",)),
                CommandFinished(True, "Opened Chrome"), go("thinking", "done"))
    view = feed(view, go("done", "thinking", "follow-up"))
    assert (view.steps, view.result, view.icon) == ((), "", "")


# --- acting, results ------------------------------------------------------------------------------------


def test_steps_and_the_running_one():
    view = feed(READY, go("idle", "thinking"), StepsChanged(("Chrome", "Canvas", "Today"), 1), go("thinking", "acting"))
    assert view.steps == ("Chrome", "Canvas", "Today") and view.step == 1
    assert reduce(view, StepsChanged(("Chrome",), 5)).step == 0  # clamped


def test_learned_skill_shows_lightning():
    view = feed(READY, go("idle", "thinking"), CommandFinished(True, "Canvas · Dashboard", skill=True), go("thinking", "done"))
    assert view.icon == "skill" and view.accent == ACCENTS["done"]


def test_error_has_buttons_and_falls_back_to_the_why():
    view = feed(READY, go("idle", "thinking"), CommandFinished(False, "Chrome didn't open"), go("thinking", "error"))
    assert (view.icon, view.result, view.buttons) == ("fail", "Chrome didn't open", ("Try again", "Show me"))
    assert view.expanded and view.interactive and view.accent == ACCENTS["error"]
    view = feed(READY, go("idle", "thinking"), go("thinking", "error", "timed out"))
    assert (view.icon, view.result) == ("fail", "timed out")


# --- asking -----------------------------------------------------------------------------------------------


def test_confirm_shows_the_exact_action_with_no_and_yes():
    view = feed(READY, go("idle", "thinking"), Asking("confirm", "Submit 'HW 5' on Canvas?", ("ignored",)),
                go("thinking", "confirm"))
    assert (view.question, view.choices, view.buttons) == ("Submit 'HW 5' on Canvas?", (), ("No", "Yes"))
    assert view.expanded and view.interactive and view.accent == ACCENTS["confirm"]


def test_clarify_keeps_up_to_four_choices():
    choices = ("Google Chrome", "Chrome Canary", "Chrome Beta", "Chrome Dev", "Chromium")
    view = feed(READY, go("idle", "thinking"), Asking("clarify", "Which Chrome?", choices), go("thinking", "clarify"))
    assert view.choices == choices[:4] and view.interactive and view.buttons == ()
    assert reduce(reduce(READY, go("idle", "thinking")), go("thinking", "clarify", "Which one?")).question == "Which one?"


# --- teaching, dictating, passthrough ----------------------------------------------------------------------


def test_teaching_and_passthrough_notes():
    assert reduce(READY, go("thinking", "teaching")).note == TEACHING_NOTE
    assert reduce(READY, go("thinking", "passthrough", "Claude voice")).note == f"Claude voice · {PASSTHROUGH_END}"
    view = reduce(READY, StateChanged("thinking", "passthrough", "", None, 0.0))
    assert view.note.startswith("Voice mode")


def test_dictating_shows_live_words_then_the_sentence_typed():
    view = feed(READY, go("idle", "dictating", "double-tap"))
    assert view.placeholder == "Dictating…" and view.accent == ACCENTS["dictating"]
    view = reduce(view, partial(5, "so the first law"))
    assert view.words == "so the first law" and not view.final
    view = reduce(view, final(5, "raw final"))
    assert view.words == "so the first law"  # the typed sentence comes as DictatedText
    view = reduce(view, DictatedText(5, "So the first law.", 0.0))
    assert view.words == "So the first law." and view.final


# --- chips ---------------------------------------------------------------------------------------------------


def test_chips_update_in_place_and_keep_the_window_up():
    view = feed(READY, JobChip("a", "Claude · HW 5"), JobChip("b", "ChatGPT · Carnot"))
    assert [c.id for c in view.chips] == ["a", "b"]
    assert view.visible and not view.open and view.interactive  # chips alone: clickable, pill closed
    view = reduce(view, JobChip("a", "Claude · HW 5", "done"))
    assert [(c.id, c.status) for c in view.chips] == [("a", "done"), ("b", "working")]
    view = feed(view, JobChip("a", "", "gone"), JobChip("b", "", "gone"))
    assert view.chips == () and not view.visible


def test_off_and_idle_hide_and_unrelated_events_change_nothing():
    view = feed(READY, go("idle", "listening"))
    assert reduce(view, go("listening", "off")).state == "hidden"
    assert reduce(view, object()) is view


# --- pinned (Ctrl + Copilot) -----------------------------------------------------------------------------


def test_pin_keeps_a_status_pill_between_commands():
    view = reduce(READY, PinToggled(1.0))
    assert view.pinned and view.state == "idle" and view.open and view.interactive  # draggable
    view = feed(view, go("idle", "listening"), partial(1, "open chrome"), go("listening", "thinking"),
                CommandFinished(True, "Opened Chrome"), go("thinking", "done"))
    assert view.state == "done" and view.interactive  # pinned: the whole pill takes clicks (drag)
    view = reduce(view, go("done", "idle"))
    assert view.state == "idle" and view.visible  # back to the status pill, not hidden
    view = reduce(view, PinToggled(2.0))
    assert not view.pinned and view.state == "hidden" and not view.visible


def test_unpinning_mid_command_lets_it_hide_afterwards():
    view = feed(READY, PinToggled(1.0), go("idle", "listening"), PinToggled(2.0))
    assert view.state == "listening" and not view.pinned
    assert reduce(view, go("listening", "idle")).state == "hidden"


def test_off_hides_the_pinned_pill_and_on_brings_it_back():
    view = feed(READY, PinToggled(1.0), go("idle", "off"))
    assert view.state == "hidden" and view.off and view.pinned
    view = reduce(view, PinToggled(2.0))  # (the hotkey is Windows' again while off; nothing breaks if it arrives)
    view = reduce(view, PinToggled(3.0))
    assert view.state == "hidden"
    assert reduce(view, go("off", "idle")).state == "idle"


def test_a_command_from_the_pinned_pill_starts_fresh():
    view = feed(READY, PinToggled(1.0), StepsChanged(("Chrome",)), CommandFinished(True, "old"))
    view = reduce(view, go("idle", "thinking", "always"))
    assert (view.steps, view.result) == ((), "")


def test_status_dot_follows_always_listening_like_the_controller():
    view = View(always=True, file_always=True)
    view = reduce(view, AlwaysListeningChanged(False))  # tray toggle
    assert not view.always
    on = Settings(triggers=Triggers(always_listening=True))
    view = reduce(view, ConfigChanged(on))  # unrelated save (file still says on): the toggle stays
    assert not view.always
    off = Settings(triggers=Triggers(always_listening=False))
    view = feed(view, ConfigChanged(off), ConfigChanged(on))  # the file itself turned it back on
    assert view.always and view.file_always


def test_dictating_shows_what_was_typed_and_what_was_saved_instead():
    from nova.events import DictationTyped

    view = feed(READY, go("idle", "dictating", "double-tap"), DictatedText(5, "um so the first law", 0.0))
    view = reduce(view, DictationTyped(5, "So the first law."))
    assert view.words == "So the first law." and view.final
    view = reduce(view, DictationTyped(6, "secret", False, "That's a password field · Saved"))
    assert view.words == "That's a password field · Saved"
    assert reduce(feed(READY), DictationTyped(1, "x")).words == ""  # not dictating: nothing to show


# --- a cold model (Stage 07a) -------------------------------------------------------------------------------


def test_a_cold_model_says_warming_up_instead_of_his_words():
    view = feed(READY, go("idle", "listening"), final(1, "make this bigger"), go("listening", "thinking"),
                gated(1, "make this bigger"))
    assert view.words == "make this bigger"
    view = reduce(view, BrainProgress("warming", WARMING))
    assert view.state == "thinking" and view.words == WARMING and view.final and view.warming
    view = reduce(view, gated(1, "make this bigger"))  # late events don't hide it
    assert view.words == WARMING
    view = feed(view, go("thinking", "acting"))
    assert not view.warming


def test_warming_that_arrives_before_thinking_still_shows():
    view = feed(READY, BrainProgress("warming", WARMING), go("idle", "thinking"), gated(4, "open the thing"))
    assert view.state == "thinking" and view.words == WARMING


def test_the_next_command_doesnt_inherit_warming():
    view = feed(READY, go("idle", "thinking"), BrainProgress("warming", WARMING), go("thinking", "done"),
                go("done", "thinking"), gated(2, "open notepad"))
    assert view.words == "open notepad" and not view.warming


def test_once_loaded_the_island_goes_back_to_his_words():
    view = feed(READY, go("idle", "listening"), final(1, "make this bigger"), go("listening", "thinking"),
                gated(1, "make this bigger"), BrainProgress("warming", WARMING))
    assert view.words == WARMING
    view = reduce(view, BrainProgress("thinking"))  # loaded: the model is answering now
    assert view.state == "thinking" and view.words == "make this bigger" and view.final and not view.warming


def test_once_loaded_the_island_shows_the_command_that_arrived_while_warming():
    view = feed(READY, BrainProgress("warming", WARMING), go("idle", "thinking"), gated(4, "open the thing"))
    assert view.words == WARMING
    view = reduce(view, BrainProgress("thinking"))
    assert view.state == "thinking" and view.words == "open the thing" and not view.warming


def test_thinking_progress_without_warming_leaves_the_view_alone():
    view = feed(READY, go("idle", "thinking"), gated(1, "x y"))
    assert reduce(view, BrainProgress("thinking")) == view  # his answer going back to the model (router)


def test_other_brain_progress_leaves_the_view_alone():
    view = feed(READY, go("idle", "thinking"), gated(1, "x y"))
    assert reduce(view, BrainProgress("acting")) == view


# --- talk sessions (Stage 07b): the usual faces, and listening between clauses ---------------------------------


def talk(what, why="", closes_at=30.0):
    return TalkChanged(what, why or what, None if what in ("paused", "closed") else closes_at, 0.0)


def clause(utterance, text, index=0, accepted=True, via="talk"):
    return Gated(utterance, accepted, via, text, text, "talk session", False, False, 0.0, True, True, index)


def small_talk(utterance, text):
    return Gated(utterance, False, "small-talk", text, text, "small talk", False, False, 0.0, True)


def opened(view=READY):
    """A Copilot tap: listening while the key is down, then the talk opens and the machine goes idle."""
    return feed(view, go("idle", "listening", "Copilot key"), talk("opened", "copilot"), go("listening", "idle", "talk session"))


def running(view, utterance, text, steps, index=0):
    """One clause from thinking to acting."""
    return feed(view, go(view.machine, "thinking"), clause(utterance, text, index), StepsChanged(steps),
                go("thinking", "acting"))


def test_talk_opened_shows_the_listening_face():
    view = feed(READY, go("idle", "listening", "Copilot key"), partial(1, "um"))
    view = reduce(view, talk("opened", "copilot"))
    assert view.state == "listening" and view.talk and view.open and view.visible and not view.expanded
    assert view.words == "" and view.placeholder == "Listening…"  # fresh words for the talk
    assert view.accent == ACCENTS["listening"] and not view.interactive  # no buttons: tap, Esc or "that's all" closes
    view = reduce(view, go("listening", "idle", "talk session"))
    assert view.state == "listening" and view.visible  # the mic is still open
    named = reduce(READY, talk("opened", "named"))
    assert named.state == "listening" and named.words == ""


def test_idle_inside_a_talk_goes_back_to_listening():
    view = feed(opened(), final(1, "Open Notepad."))
    view = running(view, 1, "Open Notepad", ("Notepad",))
    view = feed(view, CommandFinished(True, "Opened Notepad"), go("acting", "done"), talk("resumed", "done"))
    assert view.state == "done" and view.result == "Opened Notepad" and view.accent == ACCENTS["done"]
    view = reduce(view, go("done", "idle"))
    assert view.state == "listening" and view.visible  # never collapses between clauses
    assert view.words == "" and view.placeholder == "Listening…"  # ready for the next one
    stopped = feed(opened(), final(2, "Open Fusion."))
    stopped = reduce(running(stopped, 2, "Open Fusion", ("Fusion",)), go("acting", "idle", "stopped"))
    assert stopped.state == "listening" and stopped.steps == ()


def test_a_talk_question_that_goes_leaves_no_question_behind():
    choices = ("Notepad", "Sticky Notes")
    view = feed(opened(), go("idle", "thinking"), clause(1, "can you put the notes up"),
                Asking("clarify", "Open which one?", choices), go("thinking", "clarify"))
    assert view.state == "clarify" and view.choices == choices
    for gone in (go("clarify", "idle", "dismissed"), go("clarify", "idle", "no answer")):  # fix F3
        after = reduce(view, gone)
        assert after.state == "listening" and after.question == "" and after.choices == () and not after.interactive
    after = feed(view, go("clarify", "idle", "dismissed"), go("idle", "thinking"), clause(2, "open chrome"))
    assert after.state == "thinking" and after.question == "" and after.choices == ()


def test_each_clause_shows_its_own_faces():
    view = feed(opened(), final(1, "Open Notepad and then create a new note."), talk("paused", "running"))
    assert view.state == "listening" and view.words == "Open Notepad and then create a new note." and view.final
    view = feed(view, go("idle", "thinking"), clause(1, "Open Notepad"))
    assert (view.state, view.words) == ("thinking", "Open Notepad")
    view = feed(view, StepsChanged(("Notepad",)), go("thinking", "acting"))
    assert view.state == "acting" and view.steps == ("Notepad",)
    view = feed(view, CommandFinished(True, "Opened Notepad"), go("acting", "thinking"), clause(1, "create a new note", 1))
    assert (view.state, view.steps, view.result, view.icon) == ("thinking", (), "", "")  # the next clause starts clean
    assert view.words == "create a new note"
    view = feed(view, StepsChanged(("Notepad", "new note"), 1), go("thinking", "acting"),
                CommandFinished(True, "New note in Notepad"), go("acting", "done"), talk("resumed", "done"))
    assert (view.state, view.icon, view.result) == ("done", "ok", "New note in Notepad")
    assert reduce(feed(opened(), go("idle", "thinking")), go("thinking", "done", "Opened it")).result == "Opened it"


def test_words_roll_in_only_while_listening():
    view = running(feed(opened(), final(1, "Open Fusion.")), 1, "Open Fusion", ("Fusion",))
    assert reduce(view, partial(2, "snap it")) == view  # acting: the step line stays put
    assert reduce(view, final(2, "Snap it to the left.")) == view
    view = reduce(view, go("acting", "idle"))
    view = feed(view, partial(2, "snap it"), partial(2, "snap it to the left"))
    assert view.words == "snap it to the left" and view.fresh == len("snap it") and not view.final
    view = reduce(view, final(2, "Snap it to the left."))
    assert view.words == "Snap it to the left." and view.final
    assert reduce(view, clause(1, "an older clause", 1)).words == "Snap it to the left."  # what he says now stays
    assert reduce(view, partial(1, "late words")).words == "Snap it to the left."
    heard = reduce(opened(), final(4, "Great, okay."))
    assert heard.words == "Great, okay."
    assert reduce(heard, small_talk(4, "Great, okay.")) == heard  # dropped small talk changes nothing on screen
    assert reduce(heard, clause(4, "", accepted=False, via="stop")) == heard


def test_the_idle_clock_changes_nothing_and_closed_hides():
    view = opened()
    assert reduce(view, talk("closing", "idle")) == view
    assert feed(view, talk("paused", "running"), talk("resumed", "done")) == view
    view = reduce(view, talk("closed", "idle"))
    assert view.state == "hidden" and not view.talk and not view.visible
    pinned = reduce(opened(reduce(READY, PinToggled(1.0))), talk("closed", "Esc"))
    assert pinned.state == "idle" and pinned.visible  # back to the pinned status pill
    tapped = running(feed(opened(), final(1, "Open Fusion.")), 1, "Open Fusion", ("Fusion",))
    tapped = reduce(tapped, talk("closed", "tap"))  # the running step goes on: its own face
    assert tapped.state == "acting" and tapped.steps == ("Fusion",) and not tapped.talk
    assert reduce(tapped, go("acting", "idle")).state == "hidden"
    assert reduce(READY, talk("closing", "idle")) == READY
    assert reduce(READY, talk("closed", "idle")) == READY


def test_a_failed_clause_shows_the_error_face():
    view = feed(opened(), final(1, "Open the notes app, then create a new note."), go("idle", "thinking"),
                clause(1, "open the notes app"), CommandFinished(False, "Couldn't find the notes app"),
                go("thinking", "error"), ClausesSkipped(("create a new note",), "the step before it didn't finish", 0.0),
                talk("resumed", "done"))
    assert (view.state, view.icon, view.result) == ("error", "fail", "Couldn't find the notes app")
    assert view.expanded and view.buttons == ("Try again", "Show me")
    assert reduce(view, go("error", "idle")).state == "listening"


def test_confirm_inside_a_talk_still_expands():
    view = running(feed(opened(), final(1, "Close Notepad.")), 1, "Close Notepad", ("Notepad",))
    view = feed(view, Asking("confirm", "Close Notepad without saving?"), go("acting", "confirm"))
    assert view.state == "confirm" and view.expanded and view.buttons == ("No", "Yes") and view.talk
    assert view.question == "Close Notepad without saving?" and view.accent == ACCENTS["confirm"]
    view = reduce(view, go("confirm", "acting"))
    assert (view.state, view.steps) == ("acting", ("Notepad",))  # the same command goes on
    view = feed(view, CommandFinished(True, "Closed Notepad"), go("acting", "done"))
    assert view.state == "done" and view.result == "Closed Notepad"
    asked = feed(opened(), go("idle", "thinking"), Asking("clarify", "Which Chrome?", ("A", "B")), go("thinking", "clarify"))
    assert asked.state == "clarify" and asked.choices == ("A", "B")
    assert reduce(asked, go("clarify", "thinking")).question == "Which Chrome?"  # his answer goes back: same command


def test_dictating_inside_a_talk_then_back_to_listening():
    view = feed(opened(), final(1, "Type this hello world."), talk("paused", "running"), go("idle", "thinking"),
                clause(1, "type this hello world"), talk("paused", "dictating"), go("thinking", "dictating"))
    assert view.state == "dictating" and view.accent == ACCENTS["dictating"] and view.placeholder == "Dictating…"
    view = feed(view, final(2, "raw words"), DictatedText(2, "Hello world.", 0.0))
    assert view.words == "Hello world."
    view = feed(view, go("dictating", "idle", "tap"), talk("resumed", "done"))
    assert (view.state, view.words) == ("listening", "") and view.placeholder == "Listening…"
    assert reduce(view, partial(3, "open chrome")).words == "open chrome"


def test_warming_inside_a_talk_says_so_then_shows_his_words():
    view = feed(opened(), final(1, "make this bigger"), go("idle", "thinking"), clause(1, "make this bigger"),
                BrainProgress("warming", WARMING))
    assert view.state == "thinking" and view.warming and view.words == WARMING
    view = reduce(view, BrainProgress("thinking"))
    assert not view.warming and view.words == "make this bigger"
    early = feed(opened(), go("idle", "thinking"), BrainProgress("warming", WARMING), clause(2, "make it red"))
    assert early.words == WARMING and early.under == "make it red"  # shown once the model is loaded
    assert reduce(early, BrainProgress("thinking")).words == "make it red"
    closed = reduce(early, talk("closed", "tap"))
    assert closed.state == "thinking" and closed.words == WARMING  # its own face: says why it waits


def test_a_command_that_opens_the_talk_keeps_its_words():
    view = feed(READY, final(1, "Nova, open Chrome."), talk("opened", "named"), go("idle", "thinking", "wake"),
                gated(1, "open chrome"))
    assert (view.state, view.words) == ("thinking", "open chrome")
    late = feed(READY, go("idle", "thinking", "wake"), gated(1, "open chrome"), talk("opened", "named"))
    assert (late.state, late.words) == ("thinking", "open chrome")  # either order


def test_a_hold_that_opens_the_talk_keeps_its_words():
    # Fix F3: the held words are the talk's first command; the pill never blanks between the release and the final.
    held = feed(READY, go("idle", "listening", "Copilot key"), partial(1, "open note"))
    released = reduce(held, go("listening", "thinking", "heard you"))
    assert released.words == "open note" and not released.talk
    view = feed(released, final(1, "Open Notepad."), talk("opened", "copilot"), gated(1, "Open Notepad."))
    assert (view.state, view.words, view.talk) == ("thinking", "Open Notepad.", True)
    view = feed(view, go("thinking", "acting"), CommandFinished(True, "Opened Notepad"), go("acting", "done"),
                talk("resumed", "done"), go("done", "idle"))
    assert view.state == "listening" and view.visible  # the session stays open after the release


# --- guide mode (Stage 07d): Nova rings each step and he clicks it ---------------------------------------------


def guided(view=READY):
    return feed(view, go("idle", "thinking"), gated(1, "show me how to turn on word wrap"), StepsChanged(("Task",)),
                go("thinking", "acting"))


def test_guiding_shows_the_step_with_stop_and_do_it():
    view = guided()
    assert view.state == "acting" and not view.interactive
    view = reduce(view, Guiding(True, "1 · Click “View”"))
    assert view.state == "guide" and view.guide == "1 · Click “View”" and view.hint == ""
    assert view.accent == ACCENTS["guide"] and view.buttons == ("Stop", "Do it") and view.interactive
    assert not view.expanded and view.open
    view = reduce(view, Guiding(True, note="Still here — say “do it” or “stop”"))
    assert view.guide == "1 · Click “View”" and view.hint == "Still here — say “do it” or “stop”"
    view = reduce(view, Guiding(True, "2 · Click “Word wrap”"))
    assert view.guide == "2 · Click “Word wrap”" and view.hint == ""  # the next step: the nudge is old news
    view = reduce(view, Guiding(False))
    assert view.state == "acting" and view.guide == "" and not view.interactive  # "just do it": Nova acts


def test_the_guide_ends_with_the_command():
    view = reduce(guided(), Guiding(True, "1 · Click “View”"))
    done = feed(view, CommandFinished(True, "Done"), go("acting", "done"))
    assert done.state == "done" and done.guide == "" and done.hint == "" and done.result == "Done"
    assert reduce(done, Guiding(True, "1 · Click “View”")) == done  # a late ring after the end shows nothing
    stopped = reduce(view, go("acting", "idle", "cancelled"))
    assert stopped.state == "hidden" and stopped.guide == ""
    assert guided(stopped).state == "acting"  # the next command starts clean


def test_guiding_inside_a_talk_shows_the_guide_face():
    view = running(feed(opened(), final(1, "Show me how to turn on word wrap.")), 1, "show me how", ("Task",))
    view = reduce(view, Guiding(True, "1 · Click “View”"))
    assert (view.state, view.guide) == ("guide", "1 · Click “View”") and view.buttons == ("Stop", "Do it")
    view = reduce(view, Guiding(False))
    assert view.state == "acting" and view.guide == ""
    view = feed(view, CommandFinished(True, "Word wrap is on"), go("acting", "done"), go("done", "idle"))
    assert view.state == "listening" and view.guide == ""
    tapped = reduce(reduce(running(feed(opened(), final(2, "Show me.")), 2, "show me", ("Task",)),
                           Guiding(True, "1 · Click “View”")), talk("closed", "tap"))
    assert tapped.state == "guide"  # the talk closed, the guide goes on


def test_always_listening_shows_nothing_until_a_command_is_accepted():
    """Fix F4b: speech nobody addressed to Nova never shows; an accepted plain command shows, then the island hides."""
    view = feed(READY, AlwaysListeningChanged(True))
    assert view.state == "hidden"
    view = feed(view, partial(1, "so then I told him"), final(1, "so then I told him the music was too loud"))
    assert view.state == "hidden" and view.words == ""
    view = feed(view, partial(2, "open spot"), final(2, "open Spotify"))
    assert view.state == "hidden" and view.words == ""  # not shown before the gate takes it
    view = feed(view, go("idle", "thinking"), gated(2, "open Spotify"))
    assert view.state == "thinking" and view.words == "open Spotify"
    view = feed(view, CommandFinished(True, "Opened Spotify"), go("thinking", "done"), go("done", "idle"))
    assert view.state == "hidden"
