"""config/lang/<code>.yaml: the acknowledgement and filler words (rule 10)."""

import logging

import yaml

from nova import clauses, gate, lang
from nova.brain import answers, tier0
from nova.dictation import rules


def test_every_value_in_the_english_file_is_a_string():
    # YAML reads unquoted yes / no / on / off as booleans: "yes" would silently become "true".
    data = yaml.safe_load((lang.LANG_DIR / "en.yaml").read_text(encoding="utf-8"))
    for section, keys in data.items():
        assert isinstance(section, str)
        for key, values in keys.items():
            assert isinstance(key, str), (section, key)
            assert all(isinstance(v, str) for v in values), (section, key)


def test_the_modules_read_their_words_from_the_file():
    assert gate._FILLERS == lang.words("gate", "fillers")
    assert gate._WAKE_LEADS == lang.words("gate", "greetings") | lang.words("gate", "wake_leads")
    assert answers._YES == lang.words("answers", "yes")
    assert tier0._FILLERS == lang.words("tier0", "fillers")
    assert rules._FILLERS == lang.words("dictation", "fillers")
    assert {" ".join(p) for p in clauses.ACKS} == set(lang.phrases("clauses", "acks"))


def test_phrases_keep_file_order_and_normalize_spacing(tmp_path, monkeypatch):
    (tmp_path / "xx.yaml").write_text("s:\n  k: [b, '  A  b ', c]\n", encoding="utf-8")
    monkeypatch.setattr(lang, "LANG_DIR", tmp_path)
    lang.table.cache_clear()
    try:
        assert lang.phrases("s", "k", "xx") == ("b", "a b", "c")
        assert lang.words("s", "missing", "xx") == frozenset()
        assert lang.words("s", "k", "nofile") == frozenset()
    finally:
        lang.table.cache_clear()


def test_a_boolean_is_reported_and_skipped(tmp_path, monkeypatch, caplog):
    (tmp_path / "xx.yaml").write_text("s:\n  k: [yes, okay]\n", encoding="utf-8")
    monkeypatch.setattr(lang, "LANG_DIR", tmp_path)
    lang.table.cache_clear()
    try:
        with caplog.at_level(logging.WARNING):
            assert lang.phrases("s", "k", "xx") == ("okay",)
        assert "quote True" in caplog.text
    finally:
        lang.table.cache_clear()
