"""Shortcuts in label data: things that give the answer away without being the reason for it."""
import random

from adaption_kit.preflight import PASS, lint_dataset
from conftest import write_csv

WORDS = "parcel meeting invoice garden ticket coffee update train doctor window account lunch river phone".split()


def make(n=400, seed=1):
    rng = random.Random(seed)
    return [{"q": f"{' '.join(rng.sample(WORDS, 5))} {i}", "a": rng.choice(["scam", "safe"]),
             "lang": ["en", "tr", "de"][i % 3], "id": str(i)} for i in range(n)]


def lint(tmp_path, data):
    path = write_csv(tmp_path / "d.csv", list(data[0]), data)
    return lint_dataset(path, prompt="q", completion="a")


def said(report, word):
    return [m for level, m in report.checks if level != PASS and word in m]


def test_clean_labels_raise_nothing(tmp_path):
    r = lint(tmp_path, make())
    assert not said(r, "one answer") and not said(r, "gives the answer away")


def test_a_language_that_is_always_a_scam_is_named(tmp_path):
    data = [dict(r, a="scam") if r["lang"] == "tr" else r for r in make()]
    found = said(lint(tmp_path, data), "one answer")
    assert len(found) == 1 and "lang" in found[0] and "'tr'" in found[0] and "'scam'" in found[0]
    assert "'en'" not in found[0]


def test_two_wrong_rows_do_not_hide_a_one_sided_group(tmp_path):
    data = [dict(r, a="scam") if r["lang"] == "tr" else r for r in make()]
    for r in [r for r in data if r["lang"] == "tr"][:2]:
        r["a"] = "safe"
    assert said(lint(tmp_path, data), "one answer")


def test_a_small_group_is_not_enough_to_say_anything(tmp_path):
    data = [dict(r, lang="fr", a="scam") if i < 10 else r for i, r in enumerate(make())]
    assert not said(lint(tmp_path, data), "one answer")


def test_a_group_like_the_rest_of_the_file_is_fine(tmp_path):
    data = [dict(r, a="safe" if i % 20 else "scam") for i, r in enumerate(make())]
    assert not said(lint(tmp_path, data), "one answer")


def test_a_mark_at_the_end_of_every_scam_is_found(tmp_path):
    data = [dict(r, q=r["q"] + "\n--") if r["a"] == "scam" else r for r in make()]
    found = said(lint(tmp_path, data), "gives the answer away")
    assert len(found) == 1 and "--" in found[0] and "'scam'" in found[0]


def test_a_mark_that_is_common_elsewhere_in_the_text_is_still_found_at_the_end(tmp_path):
    data = [dict(r, q="a -- b " + r["q"] + (" --" if r["a"] == "scam" else "")) for r in make()]
    assert said(lint(tmp_path, data), "gives the answer away")


def test_a_space_nobody_sees_is_found(tmp_path):
    data = [dict(r, q=r["q"] + " ") if r["a"] == "safe" else r for r in make()]
    assert said(lint(tmp_path, data), "gives the answer away")


def test_a_word_in_both_answers_is_fine(tmp_path):
    data = [dict(r, q="Is this a scam? " + r["q"] + " --") for r in make()]
    assert not said(lint(tmp_path, data), "gives the answer away")


def test_a_telling_word_in_some_scams_is_normal(tmp_path):
    data = [dict(r, q="prize " + r["q"]) if r["a"] == "scam" and i % 2 else r for i, r in enumerate(make())]
    assert not said(lint(tmp_path, data), "gives the answer away")


def test_written_answers_are_left_alone(tmp_path):
    data = [dict(r, a=f"Answer {i} about {r['q']}") for i, r in enumerate(make())]
    r = lint(tmp_path, data)
    assert not said(r, "one answer") and not said(r, "gives the answer away")
