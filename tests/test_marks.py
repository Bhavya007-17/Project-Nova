import pytest

from nova.actions.marks import (
    MAX_TAGS,
    Box,
    Mark,
    Target,
    button_named,
    doc_tabs,
    grid_cells,
    grid_zoom,
    merge,
    name_score,
    normalize,
    number,
    parse_number,
    rank,
    reading_order,
    split_role,
)

SCREEN = Box(0, 0, 2880, 1800)


def t(name, x, y, w=80, h=30, role="button", source="uia"):
    return Target(Box(x, y, x + w, y + h), name, role, source)


SAVE_DIALOG = [t("Save", 0, 0), t("Don't save", 100, 0), t("Cancel", 200, 0), t("Don't save", 102, 2, role="text")]


@pytest.mark.parametrize("said,named", [
    ("don't save", "Don't save"),
    ("Dont save.", "Don't save"),
    ("cancel", "Cancel"),
    ("don't", None),  # only the whole name: "starts with" is a guess, not a bare answer
    ("please don't save that one", None),  # too long to be a button's name
    ("", None),
])
def test_a_button_named_exactly_what_he_said(said, named):
    assert button_named(said, SAVE_DIALOG) == named


def test_no_button_named_unless_one_plain_button_has_that_name():
    assert button_named("cancel", [t("Cancel", 0, 0), t("Cancel", 300, 300)]) is None  # two: which?
    assert button_named("save", [t("Save", 0, 0, role="hyperlink")]) is None  # buttons only
    assert button_named("ok", [t("OK", 0, 0, role="split button")]) == "OK"


def test_normalize_drops_apostrophes_and_punctuation():
    assert normalize("Don’t Save") == "dont save"
    assert normalize("  Save  As…") == "save as"


def test_split_role():
    assert split_role("the save button") == ("save", "button")
    assert split_role("OK") == ("ok", "")
    assert split_role("downloads folder") == ("downloads", "item")


def test_name_score_tiers():
    assert name_score("save", "Save") == 4
    assert name_score("save", "Save as") == 3
    assert name_score("save", "Auto save on") == 2
    assert name_score("save", "Unsaved") == 1
    assert name_score("ok", "Book") == 0  # short words never match inside others
    assert name_score("x", "") == 0


def test_spoken_numbers_match_written_names():  # fix F4: made-up names
    assert name_score("forty hours", "40 hours") == 4
    assert name_score("episode three", "Episode 3") == 4
    assert name_score("first place", "1st place") == 4
    assert name_score("volume forty four", "Volume 44%") == 4
    assert name_score("page two", "Page 2 of 9") == 3
    assert name_score("episode three", "Episode 30") == 0
    assert name_score("back to top", "Back 2 top") == 0  # sound-alikes are for tag answers only
    found = rank("forty hours", [t("4 hours", 0, 0), t("40 hours", 100, 0)])
    assert [x.name for x in found] == ["40 hours"]
    assert button_named("forty five", [t("45", 0, 0)]) == "45"


def test_parse_number_keeps_its_sound_alikes():
    assert parse_number("for") == 4
    assert parse_number("first") == 1
    assert parse_number("twenty one") == 21


def test_rank_prefers_exact_over_starts_with():
    found = rank("save", [t("Save as", 0, 0), t("Save", 100, 0), t("Autosave", 200, 0)])
    assert [f.name for f in found] == ["Save"]


def test_rank_several_equal_matches_stay_ambiguous():
    found = rank("close", [t("Close", 0, 0), t("Close", 0, 500)])
    assert len(found) == 2


def test_rank_role_narrows():
    found = rank("downloads link", [t("Downloads", 0, 0, role="button"), t("Downloads", 0, 100, role="link")])
    assert [f.role for f in found] == ["link"]


def test_rank_role_falls_back_when_nothing_has_it():
    found = rank("save button", [t("Save", 0, 0, role="menu item")])
    assert len(found) == 1


def test_rank_near_picks_the_closest():
    targets = [t("Edit", 0, 0), t("Edit", 0, 600), t("Shipping address", 100, 600, role="text")]
    found = rank("edit", targets, near="shipping address")
    assert found == [targets[1]]


def test_rank_drops_inner_duplicate():
    outer, inner = t("OK", 100, 100, 80, 30), t("OK", 110, 105, 60, 20, role="text")
    assert rank("ok", [outer, inner]) == [outer]


def test_rank_nothing():
    assert rank("print", [t("Save", 0, 0)]) == []


# fix F8: his words vs the names apps give their controls (made-up names in the shape his live apps read)
PLAYER = [t("Enable repeat", 1600, 1640, role="checkbox"), t("On Repeat Playlist", 24, 950),
          t("On Repeat", 1960, 180, role="hyperlink"), t("Disable Shuffle for On Repeat", 1210, 1640),
          t("What's New", 2290, 30), t("Add to Liked Songs", 900, 1640), t("Mute", 2430, 1670),
          t("Queue", 2290, 1670), t("Settings", 0, 0)]
TOOLBAR = [t("Reload", 100, 10), t("Bookmark this tab", 1500, 10), t("Bookmarks", 1600, 60),
           t("Extensions", 1700, 10), t("Tab search", 1800, 10)]


def test_state_words_in_a_toggle_name_dont_hide_it():
    assert name_score("repeat", "Enable repeat") == 4
    assert name_score("shuffle", "Disable Shuffle for On Repeat") == 3
    assert name_score("side panel", "Show side panel") == 4
    assert name_score("show", "Show") == 4  # a name that is only a state word stays itself
    assert name_score("repeat", "Turn off repeat") == 4
    assert [x.name for x in rank("the repeat button", PLAYER)] == ["Enable repeat"]


def test_icon_words_find_the_named_control():
    assert [x.name for x in rank("the bell", PLAYER)] == ["What's New"]
    assert [x.name for x in rank("the heart", PLAYER)] == ["Add to Liked Songs"]
    assert [x.name for x in rank("the speaker icon", PLAYER)] == ["Mute"]
    assert [x.name for x in rank("the gear", PLAYER)] == ["Settings"]
    assert [x.name for x in rank("puzzle piece", TOOLBAR)] == ["Extensions"]


def test_icon_words_rank_below_the_words_themselves():
    assert name_score("gear", "Settings") == 3  # one tier under a real exact name
    named = [t("Star", 0, 0), *TOOLBAR]
    assert [x.name for x in rank("star", named)] == ["Star"]
    assert [x.name for x in rank("queue", PLAYER)] == ["Queue"]


def test_icon_words_that_fit_several_controls_stay_ambiguous():
    assert {x.name for x in rank("the star", TOOLBAR)} == {"Bookmark this tab", "Bookmarks"}
    assert rank("the bell", TOOLBAR) == []  # nothing like it: vision's turn


def test_dont_save_matches_dialog_button():
    found = rank("don't save", [t("Save", 0, 0), t("Don't save", 100, 0), t("Cancel", 200, 0)])
    assert [f.name for f in found] == ["Don't save"]


def test_merge_dom_wins_over_uia_and_ocr_names_unnamed():
    dom = [t("Sign in", 100, 100, source="dom")]
    uia = [t("Sign in", 102, 101, source="uia"), t("", 500, 500, 40, 40)]
    ocr = [t("Settings", 505, 510, 30, 15, role="text", source="ocr"), t("Help", 900, 900, 40, 20, role="text",
                                                                        source="ocr")]
    merged = merge(uia, dom, ocr, screen=SCREEN)
    assert [(m.name, m.source) for m in merged] == [("Sign in", "dom"), ("Settings", "uia"), ("Help", "ocr")]


def test_merge_drops_tiny_and_huge():
    merged = merge([t("dot", 0, 0, 10, 10), t("page", 0, 0, 2000, 1500), t("ok", 0, 0, 40, 40)], [], [],
                   screen=SCREEN, scale=2.0)
    assert [m.name for m in merged] == ["ok"]


def test_merge_same_box_once():
    merged = merge([t("", 0, 0, 100, 40, role="item"), t("Readme.md", 1, 1, 99, 39, role="item")], [], [],
                   screen=SCREEN)
    assert [m.name for m in merged] == ["Readme.md"]


def test_reading_order_rows_then_left_to_right():
    a, b, c = t("a", 300, 10), t("b", 10, 14), t("c", 10, 200)
    assert [x.name for x in reading_order([a, b, c])] == ["b", "a", "c"]


def test_number_pages_at_99():
    targets = [t(str(i), (i % 20) * 100, (i // 20) * 50) for i in range(150)]
    first, second = number(targets), number(targets, page=1)
    assert len(first) == MAX_TAGS and first[0].number == 1 and first[-1].number == 99
    assert len(second) == 51


def test_number_keeps_tags_that_barely_moved():
    before = number([t("a", 0, 0), t("b", 200, 0)])
    after = number([t("new", 0, 0, 30, 30), t("b", 203, 2)], previous=[m for m in before if m.target.name == "b"])
    assert {m.target.name: m.number for m in after} == {"b": 2, "new": 1}


def test_parse_number():
    assert parse_number("12") == 12
    assert parse_number("twelve") == 12
    assert parse_number("twenty one") == 21
    assert parse_number("twenty-one") == 21
    assert parse_number("number 7") == 7
    assert parse_number("Seven.") == 7
    assert parse_number("to") == 2
    assert parse_number("100") is None
    assert parse_number("open chrome") is None
    assert parse_number("zero") is None
    assert parse_number("twenty") == 20


def test_grid_cells_and_zoom():
    cells = grid_cells(Box(0, 0, 900, 900))
    assert len(cells) == 9 and cells[0] == Box(0, 0, 300, 300) and cells[8] == Box(600, 600, 900, 900)
    assert grid_zoom(Box(0, 0, 900, 900), 5) == Box(300, 300, 600, 600)


def test_mark_is_frozen():
    m = Mark(1, t("a", 0, 0))
    try:
        m.number = 2  # type: ignore[misc]
    except AttributeError:
        return
    raise AssertionError("Mark must be frozen")


@pytest.mark.parametrize(
    "title, tabs",
    [
        ("notes.txt - Notepad", ["notes.txt", "todo.txt"]),
        ("*Untitled - Notepad", ["Untitled. Modified.", "notes.txt"]),
        ("Downloads and 2 more tabs - File Explorer", ["Downloads", "Documents", "Pictures"]),
        ("Administrator: Windows PowerShell", ["Administrator: Windows PowerShell", "Command Prompt"]),
        ("● plan.py - nova - Visual Studio Code", ["plan.py", "router.py"]),
    ],
)
def test_document_tabs_carry_the_window_title(title, tabs):
    assert doc_tabs(title, tabs)


@pytest.mark.parametrize(
    "title, tabs",
    [
        ("Budget - Word", ["File", "Home", "Insert", "Layout"]),
        ("Home budget - Excel", ["File", "Home", "Insert"]),  # a ribbon tab named like part of the book
        ("System Properties", ["Computer Name", "Hardware", "Advanced"]),
        ("notes.txt - Notepad", []),
        ("", ["notes.txt"]),
    ],
)
def test_ribbon_and_property_sheet_tabs_are_not_documents(title, tabs):
    assert not doc_tabs(title, tabs)
