"""Tier 0 (SPEC §7.2): verb synonyms + entity resolution -> Plan, with "and / then" chains."""

import pytest
from catalog_fixture import CATALOG

from nova.brain.plan import step
from nova.brain.tier0 import describe, parse


def steps(text, strict=False):
    plan = parse(text, CATALOG, strict=strict)
    assert plan is not None, f"unresolved: {text!r}"
    assert plan.kind == "act", plan
    return list(plan.steps)


def one(text, strict=False):
    found = steps(text, strict)
    assert len(found) == 1, found
    return found[0]


CHROME = "Google Chrome"
FUSION = "Autodesk Fusion"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # open / switch: verb synonyms and loose forms
        ("open chrome", step("open_app", app=CHROME)),
        ("Open Chrome.", step("open_app", app=CHROME)),
        ("yo pull up chrome", step("open_app", app=CHROME)),
        ("can you open fusion real quick", step("open_app", app=FUSION)),
        ("could you please open notepad for me", step("open_app", app="Notepad")),
        ("um, launch spotify", step("open_app", app="Spotify")),
        ("fire up claude", step("open_app", app="Claude")),
        ("bring up chat gpt", step("open_app", app="ChatGPT")),
        ("get me the calculator app", step("open_app", app="Calculator")),
        ("open word document", step("open_app", app="Word")),
        ("open web server for chrome", step("open_app", app="Web Server for Chrome")),
        ("switch to chrome", step("switch_app", app=CHROME)),
        ("go to claude", step("switch_app", app="Claude")),
        ("jump over to fusion", step("switch_app", app=FUSION)),
        ("open teams", step("open_app", app="Microsoft Teams")),
        # sites
        ("pull up canvas", step("open_url", url="https://canvas.vt.edu")),
        ("go to github", step("open_url", url="https://github.com")),
        ("open youtube", step("open_url", url="https://www.youtube.com")),
        ("open reddit.com", step("open_url", url="https://reddit.com")),
        ("go to reddit dot com", step("open_url", url="https://reddit.com")),
        # close
        ("close notepad", step("close_app", app="Notepad")),
        ("quit spotify", step("close_app", app="Spotify")),
        ("close this window", step("window", op="close", target="active")),
        ("close it", step("window", op="close", target="active", tab=True)),
        ("close this", step("window", op="close", target="active", tab=True)),
        ("close that one", step("window", op="close", target="active", tab=True)),
        ("close this app", step("window", op="close", target="active")),
        ("quit this", step("window", op="close", target="active")),
        # window ops
        ("maximize this", step("window", op="maximize", target="active")),
        ("maximize", step("window", op="maximize", target="active")),
        ("maximise the window", step("window", op="maximize", target="active")),
        ("minimize chrome", step("window", op="minimize", target=CHROME)),
        ("restore the window", step("window", op="restore", target="active")),
        ("make it full screen", step("window", op="fullscreen", target="active")),
        ("full screen", step("window", op="fullscreen", target="active")),
        ("center this window", step("window", op="center", target="active")),
        ("snap it left", step("window", op="snap_left", target="active")),
        ("throw claude on the right side", step("window", op="snap_right", target="Claude")),
        ("put chrome on the left half", step("window", op="snap_left", target=CHROME)),
        ("claude on the right", step("window", op="snap_right", target="Claude")),
        ("move chrome to the top", step("window", op="snap_top", target=CHROME)),
        ("move chrome to the other monitor", step("window", op="move_monitor", target=CHROME, monitor="other")),
        ("move autodesk fusion to the second display", step("window", op="move_monitor", target=FUSION, monitor="next")),
        ("send this to the left screen", step("window", op="move_monitor", target="active", monitor="left")),
        # tabs / nav / scroll
        ("new tab", step("tab", op="new")),
        ("open a new tab", step("tab", op="new")),
        ("close the tab", step("tab", op="close")),
        ("close this tab", step("tab", op="close")),
        ("next tab", step("tab", op="next")),
        ("go to the previous tab", step("tab", op="prev")),
        ("reopen closed tab", step("tab", op="reopen")),
        ("reopen close tab", step("tab", op="reopen")),
        ("go back", step("nav", op="back")),
        ("back", step("nav", op="back")),
        ("go forward", step("nav", op="forward")),
        ("reload the page", step("nav", op="reload")),
        ("refresh", step("nav", op="reload")),
        ("scroll down", step("scroll", dir="down", amount="page")),
        ("scroll down a lot", step("scroll", dir="down", amount="large")),
        ("scroll up a little", step("scroll", dir="up", amount="small")),
        ("scroll to the top", step("scroll", dir="top")),
        ("page down", step("scroll", dir="down", amount="page")),
        # search
        ("search youtube for flood fill algorithm", step("web_search", query="flood fill algorithm", engine="youtube")),
        ("search for lofi hip hop on youtube", step("web_search", query="lofi hip hop", engine="youtube")),
        ("search for lofi hip hop", step("web_search", query="lofi hip hop", engine="google")),
        ("google how tall is mount everest", step("web_search", query="how tall is mount everest", engine="google")),
        ("look up thermodynamics notes", step("web_search", query="thermodynamics notes", engine="google")),
        # typing and keys
        ("type hello world", step("type_text", text="hello world", submit=False)),
        ("type hello world and press enter", step("type_text", text="hello world", submit=True)),
        ("Type Hello, World! and hit enter.", step("type_text", text="Hello, World!", submit=True)),
        ("type rock and roll", step("type_text", text="rock and roll", submit=False)),
        ("write dear professor", step("type_text", text="dear professor", submit=False)),
        ("press enter", step("press", keys="enter")),
        ("hit escape", step("press", keys="esc")),
        ("press control shift t", step("press", keys="ctrl+shift+t")),
        ("press ctrl plus c", step("press", keys="ctrl+c")),
        ("press f5", step("press", keys="f5")),
        ("press page down", step("press", keys="pagedown")),
        ("undo that", step("nova", op="undo")),
        ("select all", step("press", keys="ctrl+a")),
        ("show the desktop", step("press", keys="win+d")),
        # volume / media
        ("volume down", step("volume", op="down")),
        ("volume up a lot", step("volume", op="up", step=20)),
        ("turn it up", step("volume", op="up")),
        ("turn the volume down a bit", step("volume", op="down", step=4)),
        ("louder", step("volume", op="up")),
        ("mute", step("volume", op="mute")),
        ("unmute the sound", step("volume", op="unmute")),
        ("set volume to 30", step("volume", op="set", level=30)),
        ("volume 50 percent", step("volume", op="set", level=50)),
        ("pause the music", step("media", op="pause")),
        ("play", step("media", op="play")),
        ("next song", step("media", op="next")),
        ("skip this track", step("media", op="next")),
        ("previous track", step("media", op="prev")),
        # Nova itself
        ("start dictation", step("dictation", op="start")),
        ("stop dictation", step("dictation", op="stop")),
        ("stop listening", step("listening", op="sleep")),
        ("go to sleep", step("listening", op="sleep")),
    ],
)
def test_single_commands(text, expected):
    assert one(text) == expected


def test_chrome_is_google_chrome_not_web_server_for_chrome():
    assert one("open chrome") == step("open_app", app=CHROME)
    assert one("open chrome", strict=True) == step("open_app", app=CHROME)


@pytest.mark.parametrize(
    "text",
    [
        "fusion on the left, claude on the right",
        "Fusion on the left and Claude on the right.",
        "put fusion left and claude right",
        "fusion left half, claude right half",
        "put fusion on the left side and claude on the right side",
    ],
)
def test_two_window_layouts(text):
    assert one(text) == step("layout", slots=({"app": FUSION, "area": "left"}, {"app": "Claude", "area": "right"}))


def test_three_window_layouts():
    assert one("chrome on the left, claude top right and fusion bottom right") == step(
        "layout",
        slots=({"app": CHROME, "area": "left"}, {"app": "Claude", "area": "top_right"},
               {"app": FUSION, "area": "bottom_right"}),
    )
    assert one("chrome, claude and fusion side by side") == step(
        "layout",
        slots=({"app": CHROME, "area": "left_third"}, {"app": "Claude", "area": "middle_third"},
               {"app": FUSION, "area": "right_third"}),
    )
    assert one("chrome and claude side by side") == step(
        "layout", slots=({"app": CHROME, "area": "left"}, {"app": "Claude", "area": "right"})
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("open chrome and then maximize it", [step("open_app", app=CHROME), step("window", op="maximize", target="active")]),
        ("open google chrome and autodesk fusion", [step("open_app", app=CHROME), step("open_app", app=FUSION)]),
        ("open chrome, then go to canvas", [step("open_app", app=CHROME), step("open_url", url="https://canvas.vt.edu")]),
        ("open notepad then type hello and press enter",
         [step("open_app", app="Notepad"), step("type_text", text="hello", submit=True)]),
        ("new tab and go to github", [step("tab", op="new"), step("open_url", url="https://github.com")]),
        ("close claude, open google chrome", [step("close_app", app="Claude"), step("open_app", app=CHROME)]),
        ("type hi then press tab", [step("type_text", text="hi", submit=False), step("press", keys="tab")]),
    ],
)
def test_chains(text, expected):
    assert steps(text) == expected


def test_type_payload_keeps_the_original_words():
    plan = parse("type See you at 5 PM, okay? and press enter", CATALOG)
    assert plan.steps == (step("type_text", text="See you at 5 PM, okay?", submit=True),)


def test_url_payloads_are_substrings_of_what_he_said():
    plan = parse("search youtube for Flood Fill Algorithm", CATALOG)
    assert plan.steps[0].get("query") == "Flood Fill Algorithm"


@pytest.mark.parametrize(("heard", "meant"), [("open foam", CHROME), ("Open home.", CHROME), ("close Claire", "Claude")])
def test_mishearings_ask_instead_of_guessing(heard, meant):
    plan = parse(heard, CATALOG)
    assert plan is not None and plan.kind == "clarify"
    assert meant in plan.choices
    chosen = plan.option(plan.choices.index(meant))
    assert chosen.kind == "act" and chosen.steps[0].get("app") == meant
    assert parse(heard, CATALOG, strict=True) is None  # always-listening never guesses


def test_partial_names_ask():
    plan = parse("open code", CATALOG)
    assert plan.kind == "clarify" and plan.choices[0] == "Visual Studio Code"
    assert "Visual Studio Code" in plan.question


@pytest.mark.parametrize(
    "text",
    [
        "",
        "the weather is nice today",
        "I'm gonna open a restaurant someday",
        "open the door",
        "go back home",
        "play the guitar",
        "pause for a second",
        "stop it",
        "turn off the lights",
        "put your coat on",
        "make sure you call me",
        "move the couch",
        "start the car",
        "switch to decaf",
        "close",
        "type",
    ],
)
def test_unresolved_or_chatter(text):
    plan = parse(text, CATALOG, strict=True)
    assert plan is None, plan


def test_strict_mode_takes_whole_names_and_aliases_only():
    assert parse("open store", CATALOG, strict=True) is None
    assert parse("go to the store", CATALOG, strict=True) is None
    assert parse("open calculater", CATALOG, strict=True) is None
    assert one("open calculater") == step("open_app", app="Calculator")  # with the key / name: a near spelling is fine
    assert one("open the calculator app", strict=True) == step("open_app", app="Calculator")


def test_commands_without_and_between_them():
    assert steps("close claude open google chrome") == [step("close_app", app="Claude"), step("open_app", app=CHROME)]
    assert steps("open chrome maximize it") == [step("open_app", app=CHROME), step("window", op="maximize", target="active")]


def test_clicks_by_name_find_the_element():
    assert one("click the first link") == step("page_click", description="the first link")
    assert one("click sign in") == step("ui_click", name="sign in")
    assert one("click the assignments link") == step("ui_click", name="the assignments link")


@pytest.mark.parametrize(
    ("text", "range_"),
    [("what's due this week", "week"), ("what's due today", "today"), ("what do I have due tomorrow", "tomorrow"),
     ("anything due tonight", "today"), ("do I have any homework due friday", "friday"),
     ("what assignments do I have next week", "next_week"), ("what's due", "upcoming"),
     ("is anything overdue", "overdue"), ("what's due on canvas this week", "week"),
     ("um, what's due this weekend", "weekend"), ("what homework do I have tonight", "today"),
     ("show me today's homework", "today")],
)
def test_canvas_questions(text, range_):
    assert one(text) == step("canvas_due", range=range_)


@pytest.mark.parametrize(
    ("text", "item"),
    [("click on my assignment for today", "my assignment for today"), ("open my thermo homework", "my thermo homework"),
     ("pull up my next assignment", "my next assignment"), ("open HW 5", "HW 5"),
     ("go to my quiz for next week", "my quiz for next week"), ("pull up today's homework", "today's homework"),
     ("click on the lab report due friday", "the lab report due friday")],
)
def test_canvas_items(text, item):
    assert one(text) == step("canvas_open_item", item=item)


def test_canvas_item_words_dont_hijack_files_or_handoffs():
    for text in ("open my homework folder", "open the assignment doc", "click the assignments tab",
                 "click submit assignment", "click start assignment", "click the quiz details"):
        plan = parse(text, CATALOG)
        assert plan is None or all(s.action != "canvas_open_item" for s in plan.steps), text


def test_scroll_to_a_part_of_the_page():
    assert one("scroll to the comments") == step("scroll_to", description="the comments")
    assert one("scroll down to the reviews") == step("scroll_to", description="the reviews")
    assert one("scroll to the top") == step("scroll", dir="top")
    assert one("go to the comments section") == step("scroll_to", description="the comments section")


def test_buttons_by_name():
    assert one("press the submit button") == step("ui_click", name="the submit button")
    assert one("hit the sign in button") == step("ui_click", name="the sign in button")
    assert one("tap the remember me checkbox") == step("ui_click", name="the remember me checkbox")
    assert one("press enter") == step("press", keys="enter")


def test_typing_into_a_named_box():
    assert one("type thermodynamics into the search box") == step(
        "page_fill", description="the search box", text="thermodynamics", submit=False)
    assert one("type Bhavya in the username field") == step(
        "page_fill", description="the username field", text="Bhavya", submit=False)
    assert one("type hello world") == step("type_text", text="hello world", submit=False)


def test_switch_to_a_named_tab():
    assert one("switch to the youtube tab") == step("tab", op="goto", match="youtube")
    assert one("go to my gmail tab") == step("tab", op="goto", match="gmail")
    assert one("go to the next tab") == step("tab", op="next")
    assert one("switch to the canvas tab") == step("tab", op="goto", match="canvas")
    assert parse("open a fresh tab", CATALOG) is None or one("open a fresh tab") == step("tab", op="new")


def test_always_listening_keeps_page_and_canvas_steps_behind_the_name():
    from nova.brain.tier0 import safe_plan

    for text, safe in (("scroll to the comments", True), ("switch to the youtube tab", True),
                       ("click sign in", False), ("what's due this week", False), ("open my thermo homework", False)):
        plan = parse(text, CATALOG)
        assert plan is not None and safe_plan(plan, text) is safe, text


# --- from Bhavya's first live demo (2026-11-03) ---------------------------------------------------------------------

RUNNING = frozenset({"Notepad", "Google Chrome", "Claude", "ChatGPT", "Terminal"})


def test_dangling_words_after_a_command_are_ignored():
    assert one("Open Chrome, but") == step("open_app", app=CHROME)
    assert one("open chrome and") == step("open_app", app=CHROME)
    assert one("um, volume down, uh") == step("volume", op="down")


@pytest.mark.parametrize("text", ["put notepad in front", "bring notepad to the front", "put notepad up front",
                                  "bring notepad forward", "move notepad to the front"])
def test_in_front_means_switch(text):
    assert one(text) == step("switch_app", app="Notepad")


def test_in_front_then_type():
    assert steps("Put notepad in front then type hello world and press enter.") == [
        step("switch_app", app="Notepad"), step("type_text", text="hello world", submit=True)]


@pytest.mark.parametrize("heard", ["Clothes not bad.", "Close not bad.", "Clothes know it bad", "close noteback"])
def test_misheard_close_notepad_asks_about_the_running_notepad(heard):
    plan = parse(heard, CATALOG, running=RUNNING)
    assert plan is not None and plan.kind == "clarify", plan
    assert plan.choices[0] == "Notepad" and plan.question == "Close Notepad?"
    assert plan.option(0).steps == (step("close_app", app="Notepad"),)
    assert parse(heard, CATALOG, strict=True, running=RUNNING) is None


def test_a_misheard_verb_is_asked_about():
    plan = parse("Skype hello world", CATALOG, running=RUNNING)
    assert plan.kind == "clarify" and plan.question == "Type “hello world”?"
    assert plan.option(0).steps == (step("type_text", text="hello world", submit=False),)
    assert parse("Flowers notepad", CATALOG, running=RUNNING) is None  # sounds like nothing he says
    assert parse("Clothes not bad.", CATALOG, running=frozenset({"Claude"})) is None  # Notepad isn't open: no guess


def test_same_sound_opens_without_asking():
    assert one("Open cloud.") == step("open_app", app="Claude")  # "cloud" = "Claude" by sound, nothing else close
    plan = parse("close cloud", CATALOG, running=RUNNING)
    assert plan.kind == "clarify"  # closing still asks


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I need a new tab", step("tab", op="new")),
        ("get me a new tab", step("tab", op="new")),
        ("give me a new window", step("press", keys="ctrl+n")),
        ("give me full screen", step("window", op="fullscreen", target="active")),
    ],
)
def test_an_open_verb_before_a_fixed_command(text, expected):
    assert one(text) == expected


@pytest.mark.parametrize("text", ["write me a poem about robots", "write an essay on the french revolution",
                                  "write up a summary of this page", "write some notes for the meeting"])
def test_writing_something_new_is_left_to_tier_1(text):
    assert parse(text, CATALOG, running=RUNNING) is None  # work for Claude, not typing


@pytest.mark.parametrize(("text", "op"), [("go back a tab", "prev"), ("back one tab", "prev"), ("go forward a tab", "next")])
def test_tabs_back_and_forward(text, op):
    assert one(text) == step("tab", op=op)


def test_weak_sound_alike_questions_are_marked_as_guesses():
    guess = parse("I need a new dab", CATALOG)
    assert guess.kind == "clarify" and guess.guess  # "dab" ~ YouTube: Tier 1 may know it's a tab
    familiar = parse("close Claire", CATALOG, running=RUNNING)
    assert familiar.kind == "clarify" and not familiar.guess  # Claude is open: a real mishearing to ask about


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("show me the desktop", step("press", keys="win+d")),
        ("go to sleep for a bit", step("listening", op="sleep")),
        ("take me to the bottom of the page", step("scroll", dir="bottom")),
        ("go to the top of this page", step("scroll", dir="top")),
        ("get rid of fusion for now", step("close_app", app="Autodesk Fusion")),
        ("search the web for ros2 humble install guide",
         step("web_search", query="ros2 humble install guide", engine="google")),
    ],
)
def test_more_everyday_phrasings(text, expected):
    assert one(text) == expected


def test_talk_about_a_site_is_not_a_search():
    assert parse("youtube recommended me the weirdest video", CATALOG) is None
    assert one("youtube how to tie a tie") == step("web_search", query="how to tie a tie", engine="youtube")


def test_ordinals_on_the_page_are_clicks():
    assert one("open the second result") == step("page_click", description="the second result")
    assert one("go to the first link") == step("page_click", description="the first link")
    assert one("go to the next tab") == step("tab", op="next")


def test_what_an_assignment_says():
    assert one("what does my homework for today say") == step("canvas_item_text",
                                                              item="what does my homework for today say")
    assert one("what's the thermo homework about") == step("canvas_item_text", item="what's the thermo homework about")
    assert one("what's due today") == step("canvas_due", range="today")


def test_whats_due_for_one_course():
    assert one("do I have anything for physics due this week") == step(
        "canvas_due", range="week", item="do I have anything for physics due this week")
    assert one("what's due this week") == step("canvas_due", range="week")


# --- dictation (Stage 07) ---------------------------------------------------------------------------


@pytest.mark.parametrize(("text", "expected"), [
    ("type this: I'll be there at five", [step("dictation", op="start", text="I'll be there at five")]),
    ("Type this, um, see you soon and then we can go", [step("dictation", op="start",
                                                                text="um, see you soon and then we can go")]),
    ("type the following open the door and close the window",
     [step("dictation", op="start", text="open the door and close the window")]),  # all of it is text
    ("write this down", [step("dictation", op="start")]),
    ("type this", [step("dictation", op="start")]),
    ("take a note", [step("dictation", op="start")]),
    ("let me dictate", [step("dictation", op="start")]),
    ("type", [step("dictation", op="start")]),  # fix F3: bare "type" in a session starts dictation
    ("Type.", [step("dictation", op="start")]),
    ("start typing", [step("dictation", op="start")]),
    ("dictation mode", [step("dictation", op="start")]),
    ("paste my last dictation", [step("dictation", op="paste")]),
    ("paste the last dictation again", [step("dictation", op="paste")]),
    ("open a google doc", [step("docs_new")]),
    ("create a new doc", [step("docs_new")]),
    ("new google doc", [step("docs_new")]),
    ("Nova open a new Google Doc and type this: Dear team, the demo is Friday.",
     [step("docs_new"), step("dictation", op="start", text="Dear team, the demo is Friday.")]),
    ("open a google doc and type hello world", [step("docs_new"), step("dictation", op="start", text="hello world")]),
    ("open a google doc and start dictation", [step("docs_new"), step("dictation", op="start")]),
])
def test_dictation_phrasings(text, expected):
    assert steps(text.removeprefix("Nova ")) == expected


def test_plain_type_and_paste_and_google_docs_home_stay_as_they_were():
    assert one("type hello world") == step("type_text", text="hello world", submit=False)
    assert one("paste") == step("press", keys="ctrl+v")
    assert one("open google docs") == step("open_url", url="https://docs.google.com")
    assert one("type mode") == step("type_text", text="mode", submit=False)


@pytest.mark.parametrize(("text", "expected"), [
    ("Open Google Doc and type this.", [step("docs_new"), step("dictation", op="start")]),
    ("open google document", [step("docs_new")]),
    ("open google docs and type this hello there", [step("docs_new"), step("dictation", op="start", text="hello there")]),
])
def test_a_google_doc_without_the_a_is_still_a_new_doc(text, expected):
    assert steps(text) == expected


# --- talk sessions (Stage 07b) ----------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "that's all", "That's all.", "thanks that's all", "thank you that's all", "that's all for now", "okay that's all",
    "that is all", "that will be all", "that'll be all", "we're done", "I'm done", "all done", "end the session",
    "end session", "end this session", "goodbye", "bye", "bye for now", "that's all nova", "that's all thank you",
])
def test_closing_phrases_end_the_session(text):
    plan = parse(text, CATALOG)
    assert plan is not None and plan.kind == "act" and plan.steps == (step("listening", op="end_session"),), plan
    assert describe(plan) == "End the talk session"


# Each expected plan is what parse() gave at 150fff1, before the closing phrase existed: free text is never cut.
@pytest.mark.parametrize(("text", "expected"), [
    ("type hello and then goodbye", [step("type_text", text="hello and then goodbye", submit=False)]),
    ("write see you later and bye", [step("type_text", text="see you later and bye", submit=False)]),
    ("type we're done and bye", [step("type_text", text="we're done and bye", submit=False)]),
    ("type hello and goodbye", [step("type_text", text="hello and goodbye", submit=False)]),
    ("type thanks, that's all", [step("type_text", text="thanks, that's all", submit=False)]),
    ("write I'm done and goodbye", [step("type_text", text="I'm done and goodbye", submit=False)]),
    ("google goodbye songs and that's all", [step("web_search", query="goodbye songs and that's all", engine="google")]),
    ("type all done, bye", [step("type_text", text="all done, bye", submit=False)]),
    ("search youtube for goodbye and bye", [step("web_search", query="goodbye and bye", engine="youtube")]),
    ("type see you then bye for now", [step("type_text", text="see you then bye for now", submit=False)]),
    ("type hello. Goodbye.", [step("type_text", text="hello. Goodbye", submit=False)]),
])
def test_a_closing_phrase_never_cuts_free_text(text, expected):
    assert steps(text) == expected


def test_a_closing_phrase_after_dictate_is_what_it_was_before():
    assert parse("dictate we're done for now", CATALOG) is None  # as at 150fff1


@pytest.mark.parametrize("text", ["stop listening", "stop listening for now", "go to sleep"])
def test_stop_listening_still_sleeps(text):
    assert one(text) == step("listening", op="sleep")


@pytest.mark.parametrize("text", [
    "Great great. Okay.", "great great", "Nice nice.", "Cool cool cool", "Perfect, perfect.", "Awesome. Thanks.",
    "Wow. Okay. Great.", "Sweet sweet", "Okay great great",
])
def test_acknowledgements_are_never_guessed_into_commands(text):
    assert parse(text, CATALOG) is None


@pytest.mark.parametrize(("text", "query"), [
    ("google search Norbert Wiener", "Norbert Wiener"),
    ("Google search for the history of cybernetics", "the history of cybernetics"),
    ("google for cats", "cats"),
    ("google how tall is the eiffel tower", "how tall is the eiffel tower"),
])
def test_google_search_drops_the_word_search(text, query):
    assert one(text) == step("web_search", query=query, engine="google")


# --- tasks (Stage 07d): show me how / walk me through / where is / just do it ------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("show me how to turn on word wrap", [step("task", goal="turn on word wrap", mode="guide")]),
        ("can you show me how to turn on word wrap?", [step("task", goal="turn on word wrap", mode="guide")]),
        ("Walk me through exporting this as a PDF", [step("task", goal="exporting this as a PDF", mode="guide")]),
        ("teach me how to add a page number", [step("task", goal="add a page number", mode="guide")]),
        ("show me how I change the font size", [step("task", goal="change the font size", mode="guide")]),
        ("how do I turn on word wrap in notepad",
         [step("open_app", app="Notepad"), step("task", goal="turn on word wrap", mode="guide")]),
        ("where's the export button", [step("task", goal="the export button", mode="guide", point=True)]),
        ("where is the status bar setting?", [step("task", goal="the status bar setting", mode="guide", point=True)]),
        ("where do I find the zoom controls", [step("task", goal="the zoom controls", mode="guide", point=True)]),
        ("just do it", [step("task", mode="do")]),
        ("you do it", [step("task", mode="do")]),
        ("do it for me please", [step("task", mode="do")]),
        ("go ahead and do it", [step("task", mode="do")]),
        ("let me do it", [step("task", mode="guide")]),
        ("I'll do it myself", [step("task", mode="guide")]),
        ("show me again", [step("task", mode="guide")]),
        ("walk me through it", [step("task", mode="guide")]),
    ],
)
def test_task_requests(text, expected):
    assert steps(text) == expected


def test_a_task_in_an_open_app_switches_to_it():
    plan = parse("how do I turn on word wrap in notepad", CATALOG, running=["Notepad"])
    assert plan.steps == (step("switch_app", app="Notepad"), step("task", goal="turn on word wrap", mode="guide"))


def test_a_task_is_one_job_even_with_and_in_it():
    assert steps("show me how to cut and paste a picture") == [
        step("task", goal="cut and paste a picture", mode="guide")]


@pytest.mark.parametrize("text", ["how do I make pancakes", "how do I get to the airport",
                                  "how to tie a tie", "how do I get to the airport from here",
                                  "how do I get out of here", "how do I find a good cafe near here"])
def test_how_questions_without_an_app_are_left_to_tier_1(text):
    assert parse(text, CATALOG) is None


@pytest.mark.parametrize(
    ("text", "goal"),
    [("how do I change the font size here", "change the font size"),
     ("how can I turn on word wrap in this app?", "turn on word wrap"),
     ("how do I add a page number in here", "add a page number"),
     ("how do I zoom out on this page", "zoom out"),
     ("show me how to turn on dark mode here", "turn on dark mode")],
)
def test_how_questions_about_the_window_in_front_are_guides(text, goal):
    assert steps(text) == [step("task", goal=goal, mode="guide")]


def test_task_words_dont_take_other_commands():
    maps = parse("where's the nearest coffee shop on maps", CATALOG)  # a search (Tier 1 words it)
    assert maps is None or all(s.action != "task" for s in maps.steps)
    assert one("show me the desktop") == step("press", keys="win+d")
    assert one("do that again") == step("nova", op="again")


def test_tasks_never_run_from_chatter():
    from nova.brain.tier0 import safe_plan

    for text in ("where's my phone", "just do it", "show me how to turn on word wrap"):
        plan = parse(text, CATALOG)
        assert plan is not None and not safe_plan(plan, text), text


def test_task_descriptions():
    from nova.brain.plan import act

    assert describe(act(step("task", goal="turn on word wrap", mode="guide"))) == "Show you how to “turn on word wrap”"
    assert describe(act(step("task", goal="turn on word wrap", mode="do"))) == "Do “turn on word wrap”"
    assert describe(act(step("task", goal="the export button", mode="guide", point=True))) == (
        "Show you where “the export button” is")
    assert describe(act(step("task", mode="do"))) == "Do it for you"
