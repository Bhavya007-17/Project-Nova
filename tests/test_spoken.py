"""Spoken numbers as written ones (fix F4): one normalizer for both sides of a name match. Made-up names only."""

import pytest

from nova.spoken import digits, number_words


def said(text: str) -> str:
    return " ".join(digits(text.split()))


@pytest.mark.parametrize(("spoken", "written"), [
    ("forty hours", "40 hours"),
    ("forty four", "44"),
    ("episode three", "episode 3"),
    ("first place", "1st place"),
    ("twenty first century", "21st century"),
    ("one hundred and five", "105"),
    ("two thousand twenty six", "2026"),
    ("eleventh hour", "11th hour"),
    ("zero", "0"),
    ("season one", "season 1"),
    ("one hour", "1 hour"),
    ("the ninetieth day", "the 90th day"),
])
def test_spoken_numbers_become_digits(spoken, written):
    assert said(spoken) == written


@pytest.mark.parametrize("text", [
    "the blue one", "this one", "the one on the left", "which one", "that one there", "the new one", "the 2nd one",
])
def test_one_after_a_determiner_or_an_adjective_is_a_word(text):
    assert said(text) == text


def test_one_after_an_ordinal_is_a_word():
    assert said("the first one") == "the 1st one"
    assert said("the third one") == "the 3rd one"


@pytest.mark.parametrize("text", [
    "back to top", "for you", "go to page", "i ate", "a hundred", "oh no", "won",
])
def test_sound_alikes_and_bare_scales_stay_words(text):
    assert said(text) == text  # tag answers have their own sound-alikes (marks.parse_number); names never do


def test_numbers_said_apart_stay_apart():
    assert said("one two three") == "1 2 3"
    assert said("twenty twelve") == "20 12"  # not 32
    assert said("forty thirteen") == "40 13"


def test_second_after_a_number_is_a_unit_not_a_place():
    assert said("thirty second timer") == "30 second timer"  # not 32nd: "skip thirty seconds" is far more common
    assert said("one second") == "1 second"
    assert said("2 second delay") == "2 second delay"
    assert said("second page") == "2nd page"


def test_written_digits_and_other_words_pass_through():
    assert said("40 hours") == "40 hours"
    assert said("1st place") == "1st place"
    assert said("hw 5 due nov 4") == "hw 5 due nov 4"
    assert digits([]) == []


def test_both_sides_meet():
    assert said("forty hours") == said("40 hours")
    assert said("episode three") == said("episode 3")
    assert said("first place") == said("1st place")


def test_number_words_come_from_data():
    words = number_words()
    assert {"forty", "first", "hundred", "nineteenth"} <= words
    assert not {"to", "for", "ate", "won", "oh"} & words
