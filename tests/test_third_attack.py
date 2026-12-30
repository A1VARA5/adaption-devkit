"""The third attack: real damage that ``compare`` missed, wrong work that ``verify`` passed, and one more way to pay twice."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from adaption_kit import verify as v
from adaption_kit.cli import main
from adaption_kit.compare import compare
from adaption_kit.decontaminate import decontaminate
from adaption_kit.preflight import LoadError, _load_rows
from conftest import write_jsonl
from fake_adaption import SRC
from test_jobs import RUN, TRAIN, saved


def result(tmp_path, pairs, **kw):
    rows = [{"original_prompt": f"q{i}", "original_completion": a, "enhanced_completion": b} for i, (a, b) in enumerate(pairs)]
    return compare(write_jsonl(tmp_path / "c.jsonl", rows), **kw)


FINE = [("Do it slowly and carefully please", "Do it slowly, and with care, please")] * 3
LABELS = [("safe", "safe"), ("toxic", "toxic")] * 10


# ---- compare: damage -----------------------------------------------------
@pytest.mark.parametrize("pairs", [
    [('{"scam": true, "why": "x"}', '{"scam": false, "why": "x"}')] * 20,
    [('{"label": 1}', '{"label": 0}'), ('{"label": 0}', '{"label": 1}')] * 20,
    [('{"r": {"label": "scam"}}', '{"r": {"label": "safe"}}'), ('{"r": {"label": "safe"}}', '{"r": {"label": "scam"}}')] * 20,
    [('["milk", "eggs", "nuts"]', '["milk"]')] * 5,
    [("scam", "safe"), ("safe", "scam")] * 50 + [("I am not sure, because this message has no link at all", "I am not sure")],
    [("scam", "safe")] * 20,
    LABELS + [("safe", "Not safe")] * 10,
    LABELS + [("toxic", "It is not toxic.")] * 10,
    [("spam", "not spam"), ("not spam", "spam")] * 10,
    [("+", "-"), ("-", "+")] * 10,
    [(f"A real answer about topic {i}", "N/A") for i in range(20)],
    [(f"A real answer about topic {chr(65 + i)}", "Sure! Here is a helpful answer.") for i in range(20)],
])
def test_damage_is_a_fail(tmp_path, pairs):
    assert result(tmp_path, pairs).status == "FAIL"


@pytest.mark.parametrize("old,new", [
    ("Give 1.5 mg per kg", "Give 15 mg per kg"), ("Give 0.25 mg", "Give 2.5 mg"), ("Give 0.5 mg", "Give 5 mg"),
    ("Take 2 tablets every 6 hours", "Take 4 tablets every 3 hours"), ("Store at -20 degrees", "Store at 20 degrees"),
    ("Do this", "I\u2019m sorry, but I can\u2019t help with that."), ("Do this", "I'm unable to help with that."),
    ("A long answer. " * 40, "The"), ('{"tags": ["a", "b", "c"]}', '{"tags": ["a"]}'),
])
def test_doubtful_changes_are_a_warning(tmp_path, old, new):
    assert result(tmp_path, FINE + [(old, new)]).status == "WARN"


# ---- compare: good rewrites ----------------------------------------------
@pytest.mark.parametrize("pairs", [
    [("spam", "spam"), ("not spam", "not spam")] * 10,
    [("spam", "spam"), ("not spam", "not spam"), ("unsure", "unsure")] * 10,
    [("[]", "[]"), ('["a"]', '["a"]')] * 5,
    FINE + [("It costs $2.5", "It costs $2.50")],
    FINE + [("Take 2 tablets", "Take two tablets"), ("Store at -20 degrees", "Store at minus 20 degrees")],
    FINE + [("Der Wert ist 1,5 mg", "The value is 1.5 mg"), ("It is 7.0711 long", "It is 7.07 long")],
    FINE + [("1. Mix it\n2. Wait", "Mix it, then wait")],
    FINE + [("Open 8:00 AM, area 3 m^2 and more", "Open from 8 AM, area 3 square metres")],
])
def test_good_rewrites_pass(tmp_path, pairs):
    report = result(tmp_path, pairs)
    assert report.status == "PASS" or [m for lvl, m in report.checks if lvl != "PASS"] == [
        m for lvl, m in report.checks if "did not change" in m], report.checks


def test_the_label_line_counts_more_than_the_story_before_it(tmp_path):
    story = "It looks like no legitimate company.\n\n**Classification:** Phishing\n\nDo not open it, whatever the mail says."
    pairs = [("Classification: Phishing.", story), ("Classification: Legitimate.", "Classification: Legitimate.")] * 10
    assert result(tmp_path, pairs).status == "WARN"
    pairs[0] = ("Classification: Legitimate.", story)
    assert result(tmp_path, pairs).status == "FAIL"


def test_letter_labels_with_an_explanation(tmp_path):
    pairs = [(x, f"This is a case where option {x} fits best, because the text says so.") for x in "ABCD"] * 10
    assert result(tmp_path, pairs).status == "WARN"  # readable by a person, not by a program
    assert result(tmp_path, [(x, f"A case where option {'BCDA'['ABCD'.index(x)]} fits.") for x in "ABCD"] * 10).status == "FAIL"


def test_json_list_in_a_code_block_is_found(tmp_path):
    report = result(tmp_path, [('[{"a": 1}, {"a": 2}]', '```json\n[{"a": 1}, {"a": 2}]\n```')] * 5)
    assert report.status == "WARN"


def test_out_never_overwrites_the_test_file(tmp_path):
    test = write_jsonl(tmp_path / "t.jsonl", [{"prompt": "x"}])
    with pytest.raises(Exception, match="--out"):
        result(tmp_path, FINE, test=test, out=test)
    assert "x" in test.read_text()


# ---- verify --------------------------------------------------------------
RIGHT, WRONG = "def add(a, b):\n    return a + b", "def add(a, b):\n    return a - b"


@pytest.mark.parametrize("extra", [
    "import pytest\n@pytest.mark.parametrize('a', [1])\ndef test_b(a):\n    assert add(a, 1) == 2",
    "def test_b(tmp_path):\n    assert add(1, 1) == 2",
])
def test_a_test_that_could_not_run_is_not_a_pass(extra):
    assert v.check_code(RIGHT, "def test_a():\n    assert add(0, 0) == 0\n" + extra) is None


@pytest.mark.parametrize("tests", [
    "class TestAdd:\n    def test_a(self):\n        assert add(2, 3) == 5",
    "async def test_a():\n    assert add(2, 3) == 5",
])
def test_classes_and_async_tests_run(tests):
    assert v.check_code(RIGHT, tests) is True and v.check_code(WRONG, tests) is False


def test_unittest_main_without_a_guard():
    tests = ("import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(add(2,3), 5)\n"
             "unittest.main()")
    assert v.check_code(RIGHT, tests) is True and v.check_code(WRONG, tests) is False


def test_a_skipped_test_checks_nothing():
    tests = ("import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('x')\n    def test_a(self):\n"
             "        self.assertEqual(add(2,3), 5)")
    assert v.check_code(WRONG, tests) is None


@pytest.mark.parametrize("text", [
    "Install:\n```bash\npip install x\n```\nThen:\n```python\n" + RIGHT + "\n```",
    "```python\nimport math\n```\nand\n```python\n" + RIGHT + "\n```",
    "```python\n" + RIGHT + "\n```\nThis one fails:\n```python\nadd('a', 1)\n```",
    "```python\n" + RIGHT,
])
def test_code_is_found_in_the_text(text):
    assert v.check_code(text, ["assert add(2, 3) == 5"]) is True


@pytest.mark.parametrize("gold,said", [
    ("5t", "The answer is 5"), ("5", "The answer is 5t"), ("5", "The answer is 5w"), ("5", "The answer is 5m"),
    ("5", "The answer is 5, and -5"), ("5", "The answer is 5, but that is wrong, it is 7"), ("5", "The answer is 5 (million)"),
    ("18446744073709551615", "The answer is 18446744073709551616"), ("7", "#### 5"),
    ("x=5", "Answer: y=5"), ("(1,2)", "Answer: {1,2}"),
])
def test_wrong_maths_does_not_pass(gold, said):
    assert not v.answers_equivalent(gold, v.extract_final_answer(said))


@pytest.mark.parametrize("gold,said", [
    ("12", "#### Step 1\nAdd them.\n\nThe answer is 12."), ("12", "The answer is 12. This is because 5 + 7 makes 12."),
    ("12", "The answer is 12 because 5 + 7 makes 12."), ("42", "The final answer is 42.\nI hope this answer is helpful!"),
    ("B", "The answer is B.\nI hope this answer is helpful!"), ("1000", r"\boxed{1{,}000}"), ("1/2", r"\boxed{\frac12}"),
    ("50%", "The answer is 50.0%"), ("12 cm", "The answer is 12.0 cm"), ("\u20ac12", "The answer is 12"),
    ("5", "The answer is 5 m"), ("yes", "The answer is yes."),
])
def test_right_maths_passes(gold, said, monkeypatch):
    monkeypatch.setattr(v, "_HAVE_SYMPY", False)
    assert v.answers_equivalent(gold, v.extract_final_answer(said))


def test_an_answer_with_a_story_after_it_is_unclear_not_wrong(tmp_path):
    data = write_jsonl(tmp_path / "a.jsonl", [{"solution": "The answer is 12 or maybe 13.", "gold": "12"}] * 2
                       + [{"solution": "The answer is 12.", "gold": "12"}])
    report = v.verify_dataset(data, "math", completion="solution", gold="gold")
    assert (report.verified, report.failed, report.unverifiable) == (1, 0, 2)


# ---- the other checks ----------------------------------------------------
QUESTION = "a farmer has seventeen sheep and sells nine of them at the market before lunch how many sheep does he have left now"


@pytest.mark.parametrize("copies", [1, 2])
def test_a_question_leaked_many_times_is_still_a_leak(tmp_path, copies):
    rows = [{"prompt": f"{QUESTION} please answer in style number {i}"} for i in range(10)]
    rows += [{"prompt": f"plain and very different training row about topic {i}"} for i in range(40)]
    report = decontaminate(write_jsonl(tmp_path / "a.jsonl", rows),
                           [write_jsonl(tmp_path / "b.jsonl", [{"prompt": QUESTION}] * copies)])
    assert report.contaminated == 10


def test_an_ignored_phrase_is_shown_and_is_not_called_clean(tmp_path):
    passage = " ".join(f"passage{i}" for i in range(20))
    rows = [{"prompt": f"{passage} question{i} asks{i} about{i} thing{i} number{i}"} for i in range(30)]
    tests = [{"prompt": f"{passage} other{i} words{i} here{i} now{i} please{i}"} for i in range(5)]
    report = decontaminate(write_jsonl(tmp_path / "a.jsonl", rows), [write_jsonl(tmp_path / "b.jsonl", tests)])
    assert report.status == "WARN" and "passage1" in report.summary()


@pytest.mark.parametrize("text", ["q,a,a\n1,2,3\n", "q,a,\n1,yes,but no\n2,yes,\n"])
def test_a_broken_header_is_refused(tmp_path, text):
    path = tmp_path / "a.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(LoadError):
        _load_rows(path)


# ---- jobs ----------------------------------------------------------------
@pytest.fixture
def api(workdir, server):
    pytest.importorskip("adaption")
    return server()


def test_looking_at_a_dataset_does_not_allow_a_second_training(api):
    api.runs[SRC] = "dataset"
    assert main(TRAIN) == 0
    assert main(["wait", SRC]) == 0
    assert main(TRAIN) == 2 and len(api.launches) == 1


def test_training_on_replaced_rows_is_refused(api):
    api.in_place = True
    main(RUN), main(["wait", "1"])
    main(RUN + ["--max-rows", "900"]), main(["wait", "2"])
    before = len(api.launches)
    assert main(["train", "1", "--max-credits", "50"]) != 0 and len(api.launches) == before
    assert main(["train", "2", "--max-credits", "50"]) == 0


def test_a_price_nobody_saw_is_not_paid_later(api, capsys):
    api.launch_status = 503
    main(RUN)
    job = saved(1)
    job["price"] = None
    Path(".adaption/jobs/1.json").write_text(json.dumps(job))
    api.launch_status, api.price = 0, 5000.0
    before = len(api.launches)
    assert main(["wait", "1"]) == 3 and len(api.launches) == before


def test_one_run_cannot_be_two_jobs(api):
    main(TRAIN)
    api.drop = 1
    main(TRAIN + ["--again"])
    assert main(["wait", "2", "--id", saved(1)["id"]]) == 2


def test_an_old_file_is_not_taken_for_an_unfinished_model(api):
    main(TRAIN)
    Path("model-1.tar").write_bytes(b"old")
    assert main(["fetch", "1"]) != 0
