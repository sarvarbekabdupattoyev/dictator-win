"""The `automatic` engine rule (T09): text distance, the stored measurements and the native-or-faster-whisper rule."""
from __future__ import annotations

import json

import pytest

from dictator.dictation import engine_bench as eb


def run(engine: str, rows: list[tuple[str, str, float, int, int]], *, model: str = "small") -> eb.EngineRun:
    """rows: (clip, language, seconds, word_errors, words)."""
    return eb.EngineRun(engine, model, "cpu", 1.0, [
        eb.ClipResult(clip, lang, seconds, seconds * 2, errors, words, errors * 3, words * 6)
        for clip, lang, seconds, errors, words in rows])


def measurement(native_rows, whisper_rows, *, model="auto", device="auto", machine="m1", version="0.6.1"):
    return eb.Measurement(model, device, machine, version, "2026-12-17T10:00:00Z",
                          run("native", native_rows), run("whisper", whisper_rows))


BASE = [("uz-5s", "uz", 1.0, 10, 100), ("ru-5s", "ru", 1.0, 5, 100), ("en-5s", "en", 1.0, 2, 100)]


# ---------------------------------------------------------------------------------------------------- distance
def test_normalize_folds_case_punctuation_and_uzbek_apostrophes():
    assert eb.normalize("Oʻzbekiston — to‘rtinchi, G'alaba!") == ["o'zbekiston", "to'rtinchi", "g'alaba"]
    assert eb.normalize("«Привет», мир…") == ["привет", "мир"]
    assert eb.normalize("'quoted' words") == ["quoted", "words"]
    assert eb.normalize("") == []
    assert eb.normalize("ＡＢＣ 123") == ["abc", "123"]          # NFKC


def test_uzbek_cyrillic_is_scored_in_the_latin_alphabet():
    assert eb.uzbek_latin("Ўзбекистон ғалаба қилди, ер юзи") == "o'zbekiston g'alaba qildi, yer yuzi"
    assert eb.uzbek_latin("Даслап") == "daslap" and eb.uzbek_latin("шароит") == "sharoit"
    assert eb.uzbek_latin("Latin stays") == "latin stays"
    s = eb.score("Dastlab ko'ylakka", "Дастлаб кўйлакка", "uz")
    assert s.word_errors == 0 and s.words == 2
    assert eb.score("Dastlab ko'ylakka", "Дастлаб кўйлакка").word_errors == 2       # only for Uzbek
    assert eb.score("привет мир", "привет мир", "ru").wer == 0.0


def test_edit_distance():
    assert eb.edit_distance([], []) == 0
    assert eb.edit_distance(["a"], []) == 1
    assert eb.edit_distance([], ["a", "b"]) == 2
    assert eb.edit_distance("kitten", "sitting") == 3
    assert eb.edit_distance(["a", "b", "c"], ["a", "x", "c", "d"]) == 2


def test_score_counts_words_and_characters():
    s = eb.score("The quick brown fox.", "the quick brown box")
    assert (s.word_errors, s.words) == (1, 4)
    assert s.wer == pytest.approx(25.0)
    assert (s.char_errors, s.chars) == (1, len("the quick brown fox"))
    assert eb.score("", "").wer == 0.0
    assert eb.score("one", "one two three").wer == pytest.approx(200.0)
    assert (eb.Score(1, 4, 1, 10) + eb.Score(1, 6, 0, 10)).wer == pytest.approx(20.0)


# ---------------------------------------------------------------------------------------------------- the rule
def test_native_is_preferred_when_as_accurate_and_faster():
    faster = [(c, lang, 0.5, e, w) for c, lang, _s, e, w in BASE]
    assert eb.prefers_native(measurement(faster, BASE))


def test_two_points_worse_is_still_as_accurate_but_more_is_not():
    within = [("uz-5s", "uz", 0.5, 12, 100), ("ru-5s", "ru", 0.5, 7, 100), ("en-5s", "en", 0.5, 4, 100)]
    assert eb.prefers_native(measurement(within, BASE))
    beyond = [("uz-5s", "uz", 0.5, 13, 100), ("ru-5s", "ru", 0.5, 5, 100), ("en-5s", "en", 0.5, 2, 100)]
    assert not eb.prefers_native(measurement(beyond, BASE))          # Uzbek 3 points worse


def test_every_language_must_hold_not_only_the_total():
    # Much better in English and Russian, 5 points worse in Uzbek: the total is better, the rule still says no.
    rows = [("uz-5s", "uz", 0.5, 15, 100), ("ru-5s", "ru", 0.5, 0, 100), ("en-5s", "en", 0.5, 0, 100)]
    m = measurement(rows, BASE)
    assert m.native.total.wer < m.whisper.total.wer
    assert not eb.prefers_native(m)


def test_not_faster_means_faster_whisper():
    same_speed = [(c, lang, 1.0, 0, w) for c, lang, _s, _e, w in BASE]
    assert not eb.prefers_native(measurement(same_speed, BASE))       # equal time is not faster
    slower = [(c, lang, 2.0, 0, w) for c, lang, _s, _e, w in BASE]
    assert not eb.prefers_native(measurement(slower, BASE))


def test_different_clips_or_languages_are_no_comparison():
    assert not eb.prefers_native(measurement(BASE[:2], BASE))
    other = [("uz-15s", "uz", 0.5, 10, 100), ("ru-5s", "ru", 0.5, 5, 100), ("en-5s", "en", 0.5, 2, 100)]
    assert not eb.prefers_native(measurement(other, BASE))


# ---------------------------------------------------------------------------------------------------- the stored file
FAST = [(c, lang, 0.5, e, w) for c, lang, _s, e, w in BASE]


def test_store_and_load_round_trip_and_replace_the_same_key(tmp_path):
    path = tmp_path / eb.RECORD_FILE
    first = measurement(BASE, BASE)
    eb.store(path, first)
    eb.store(path, measurement(BASE, BASE, device="cpu"))
    eb.store(path, measurement(FAST, BASE))                           # replaces `first` (same key)
    loaded = eb.load(path)
    assert [(m.whisper_device, m.native.seconds) for m in loaded] == [("cpu", 3.0), ("auto", 1.5)]
    assert loaded[1].native.clips[0] == eb.ClipResult("uz-5s", "uz", 0.5, 1.0, 10, 100, 30, 600)
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == eb.FORMAT


def test_the_preference_needs_the_same_settings_machine_and_version(tmp_path):
    path = tmp_path / eb.RECORD_FILE
    eb.store(path, measurement(FAST, BASE))
    stored = eb.load(path)
    key = {"whisper_model": "auto", "whisper_device": "auto", "machine": "m1", "version": "0.6.1"}
    assert eb.native_preferred(stored, **key)
    for change in ({"whisper_model": "small"}, {"whisper_device": "cpu"}, {"machine": "m2"}, {"version": "0.6.2"}):
        assert not eb.native_preferred(stored, **{**key, **change}), change
    assert not eb.native_preferred([], **key)


@pytest.mark.parametrize("content", [
    "", "not json", "[]", '{"format": 2, "measurements": []}', '{"format": 1, "measurements": {}}',
    '{"format": 1, "measurements": [{"native": 1}]}',
])
def test_unreadable_files_are_no_measurement(tmp_path, content):
    path = tmp_path / eb.RECORD_FILE
    path.write_text(content, encoding="utf-8")
    assert eb.load(path) == []
    assert eb.load(tmp_path / "missing.json") == []


def test_malformed_numbers_drop_only_that_measurement(tmp_path):
    path = tmp_path / eb.RECORD_FILE
    good = measurement(FAST, BASE).to_json()
    bad = measurement(FAST, BASE, device="cpu").to_json()
    bad["native"]["clips"][0]["seconds"] = -1
    nan = measurement(FAST, BASE, device="cuda").to_json()
    nan["whisper"]["clips"][0]["words"] = True
    path.write_text(json.dumps({"format": 1, "measurements": [bad, good, nan]}), encoding="utf-8")
    assert [m.whisper_device for m in eb.load(path)] == ["auto"]


def test_a_huge_file_is_ignored(tmp_path):
    path = tmp_path / eb.RECORD_FILE
    path.write_bytes(b" " * (eb.MAX_FILE_BYTES + 1))
    assert eb.load(path) == []


def test_machine_id_is_short_stable_and_hashed():
    a, b = eb.machine_id(), eb.machine_id()
    assert a == b and len(a) == 16 and all(c in "0123456789abcdef" for c in a)
