"""What a second attack found: checks so strict that they refuse good work, and money lost on the way back."""
from __future__ import annotations

import random
import time
from pathlib import Path

import pytest

from adaption_kit import jobs
from adaption_kit import verify as v
from adaption_kit.cli import main
from adaption_kit.decontaminate import decontaminate
from adaption_kit.preflight import LoadError, _load_rows
from conftest import write_csv, write_jsonl
from test_jobs import RUN, TRAIN, saved

FULL = RUN + ["--max-rows", "900"]


# ---- decontaminate -------------------------------------------------------
TASKS = ["Translate the following English sentence into formal French and keep any names exactly as written. Sentence:",
         "Decide whether the email below is spam or not spam and answer with a single word. Email:",
         "Write a polite reply of at most three sentences to the customer message below. Message:",
         "Correct the spelling and grammar in the text below without changing its meaning. Text:"]


def _message(i):
    pick = random.Random(i)
    return " ".join(f"w{pick.randrange(10**6)}" for _ in range(14))


@pytest.mark.parametrize("per_task", [2, 3, 5, 20])
def test_an_instruction_is_never_a_leak(tmp_path, per_task):
    prompt = lambda i: TASKS[i % 4] + " " + _message(i)  # noqa: E731
    leaked = [{"prompt": prompt(i)} for i in range(9000, 9003)]
    train = write_jsonl(tmp_path / "a.jsonl", [{"prompt": prompt(i)} for i in range(400)] + leaked)
    test = write_jsonl(tmp_path / "b.jsonl", [{"prompt": prompt(i)} for i in range(9000, 9000 + 4 * per_task)])
    assert decontaminate(train, [test]).contaminated == 3


def test_code_tasks_that_differ_in_one_word_are_not_leaks(tmp_path):
    ask = "Write a Python function that takes a list of integers and returns the sum of every {}th element."
    train = write_jsonl(tmp_path / "a.jsonl", [{"prompt": ask.format(i)} for i in range(4, 200)])
    test = write_jsonl(tmp_path / "b.jsonl", [{"prompt": ask.format(i)} for i in range(500, 520)])
    assert decontaminate(train, [test]).contaminated == 0


def test_losing_much_of_the_file_is_a_fail(tmp_path):
    rows = [{"prompt": _message(i)} for i in range(100)]
    report = decontaminate(write_jsonl(tmp_path / "a.jsonl", rows), [write_jsonl(tmp_path / "b.jsonl", rows[:60])])
    assert report.contaminated == 60 and report.status == "FAIL"


# ---- verify code ---------------------------------------------------------
RIGHT = "def add(a, b):\n    if not isinstance(a, int): raise ValueError('x')\n    return a + b"
WRONG = "def add(a, b):\n    return str(a) + str(b)"


@pytest.mark.parametrize("tests", [
    ["import math", "assert add(2,3)==5"],
    ["def h(x): return x", "assert h(add(2,3))==5"],
    "def test_add():\n    assert add(2,3)==5\n",
    "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(add(2,3),5)\n"
    "if __name__=='__main__':\n    unittest.main()",
    ["assert add(2,3)==5", "try:\n    add('a',3)\n    assert False\nexcept ValueError:\n    pass"],
    ["try:\n    add('a',3)\n    assert False\nexcept ValueError:\n    pass"],
    ["import pytest\nwith pytest.raises(ValueError):\n    add('a',3)"],
    "if add(2,3)!=5: raise AssertionError('no')",
])
def test_every_usual_way_to_write_a_test_counts(tests):
    assert v.check_code(RIGHT, tests) is True
    assert v.check_code(WRONG, tests) is False


@pytest.mark.parametrize("tests", ["add(2,3)", "def helper():\n    assert add(2,3)==5", '{"inputs": ["2 3"], "outputs": ["5"]}',
                                   "try:\n    add(2,3)\nexcept Exception:\n    pass", "not python at all"])
def test_nothing_checked_is_not_a_failure(tests, tmp_path):
    assert v.check_code(RIGHT, tests) is None
    row = [{"solution": RIGHT, "tests": tests}]
    report = v.verify_dataset(write_jsonl(tmp_path / "a.jsonl", row), "code", completion="solution", tests="tests")
    assert (report.verified, report.failed, report.unverifiable) == (0, 0, 1)


@pytest.mark.parametrize("wrap", ["```Python\n{}\n```", "```python3\n{}\n```", "{}\nif __name__ == '__main__':\n    print(input())"])
def test_code_as_models_write_it(wrap):
    assert v.check_code(wrap.format(RIGHT), ["assert add(2,3)==5"]) is True


def test_code_that_does_not_run_fails_even_without_a_check():
    assert v.check_code("def add(:", "add(2,3)") is False


# ---- verify maths --------------------------------------------------------
@pytest.mark.parametrize("gold,said", [
    ("12", "12 cm"), ("12", "**Answer: 12**"), ("12", "The answer is:\n\n**12**"), ("12", "$$x = 12$$"),
    ("50", r"\boxed{50\%}"), ("12", "The answer is 12 cm."), ("12", "The final answer is: 12"),
    ("12", "The answer is **12**."), ("12", "#### 12 apples"), ("12", r"\boxed{12\text{ cm}}"),
    ("12", r"The answer is \(12\)."), ("1/2", "The answer is 1/2 cup."), ("12", "The answer is 12.\n\nI hope this helps!"),
    ("12", "The answer is 12, as required."), ("12", "The answer is 12 (twelve)."), ("50%", "The answer is 50 percent."),
    ("12 cm", "The answer is 12"),
    ("5", r"\boxed{x = 5}"), ("1/2", r"\boxed{\frac{1}{2}}"), ("0.5", r"\boxed{\frac{1}{2}}"), ("x = 5", "The answer is 5"),
])
def test_the_usual_ways_to_write_an_answer(gold, said, monkeypatch):
    monkeypatch.setattr(v, "_HAVE_SYMPY", False)
    assert v.answers_equivalent(gold, v.extract_final_answer(said))


@pytest.mark.parametrize("gold,said", [
    ("5", "The answer is 5x."), ("5", "The answer is 5 x"), ("12", "The answer is 12 million."), ("12", "The answer is 13 cm."),
    ("12", "The answer is not 12."), ("12", "The answer is 12 or 13."), ("12 cm", "The answer is 12 kg."),
    ("5", r"\boxed{x = 6}"), ("12", "The answer is 12.5"), ("12", "The answer is 12, or 13."), ("2", "The answer is 2 pi"),
])
def test_wrong_answers_stay_wrong(gold, said):
    assert not v.answers_equivalent(gold, v.extract_final_answer(said))


def test_no_clear_answer_is_unverifiable_not_wrong(tmp_path):
    rows = [{"solution": "So she has 12 apples left.", "gold": "12"}, {"solution": "The answer is 9.", "gold": "12"}]
    report = v.verify_dataset(write_jsonl(tmp_path / "a.jsonl", rows), "math", completion="solution", gold="gold")
    assert (report.failed, report.unverifiable) == (1, 1)


@pytest.mark.skipif(not v._HAVE_SYMPY, reason="needs sympy")
def test_endless_maths_is_stopped_and_the_next_answer_still_works():
    start = time.monotonic()
    assert not v.answers_equivalent("99^(9*99999999)", "x+1", timeout=1)
    assert not v.answers_equivalent("(x+y+z+w)^99", "x+1", timeout=1)
    assert v.answers_equivalent("x^2-1", "(x-1)*(x+1)")
    assert time.monotonic() - start < 30


# ---- csv -----------------------------------------------------------------
@pytest.mark.parametrize("count,lines", [(6, 25), (8, 30), (1, 25)])
def test_long_answers_in_quotes_load(tmp_path, count, lines):
    code = "\n".join(f"line {i} = {i}, x" for i in range(lines))
    path = write_csv(tmp_path / "a.csv", ["q", "a"], [{"q": f"q{i}", "a": code} for i in range(count)])
    assert len(_load_rows(path)[1]) == count


def test_a_very_long_cell_loads(tmp_path):
    assert len(_load_rows(write_csv(tmp_path / "a.csv", ["q", "a"], [{"q": "x", "a": "word " * 60000}]))[1]) == 1


def test_brackets_are_only_dropped_as_a_pair():
    assert v._normalize("(x-1)*(x+1)") == "(x-1)*(x+1)" and v._normalize("((5))") == "5"


def test_an_empty_last_cell_is_fine(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("q,a\n" + "".join(f"what {i},yes,\n" for i in range(30)), encoding="utf-8")
    _, rows, _ = _load_rows(path)
    assert len(rows) == 30 and None not in rows[0]


@pytest.mark.parametrize("broken", [(500,), (100, 300)])
def test_an_open_quote_is_refused(tmp_path, broken):
    path = tmp_path / "a.csv"
    path.write_text("q,a\n" + "".join(f'what is {i}?,{chr(34) if i in broken else ""}yes {i}\n' for i in range(1000)),
                    encoding="utf-8")
    with pytest.raises(LoadError, match="quote"):
        _load_rows(path)


# ---- jobs ----------------------------------------------------------------
@pytest.fixture
def api(workdir, server):
    pytest.importorskip("adaption")
    return server()


def test_wait_never_sends_an_old_run_after_a_newer_one(api):
    api.launch_status = 503
    main(RUN)
    api.launch_status = 0
    assert main(FULL) == 0
    before = len(api.launches)
    assert main(["wait", "1"]) != 0
    assert len(api.launches) == before


def test_wait_never_pays_more_than_was_agreed(api, capsys):
    api.launch_status = 503
    main(RUN)
    api.launch_status, api.price = 0, 500.0
    before = len(api.launches)
    assert main(["wait", "1"]) == 3
    assert len(api.launches) == before and "500" in capsys.readouterr().err


def test_an_unclear_later_run_may_have_replaced_the_rows(api, capsys):
    api.in_place = True
    assert main(RUN) == 0 and main(["wait", "1"]) == 0
    api.drop = 1
    main(FULL)
    assert main(["fetch", "1"]) != 0
    assert "wait 2" in capsys.readouterr().err and not Path("adapted-1.jsonl").exists()


def test_the_warning_names_its_own_job(api, capsys, monkeypatch):
    api.drop = 1
    real = jobs._deliver

    def slow(client, job, first=True):
        try:
            real(client, job, first)
        finally:
            jobs.new("upload", source="other.csv", request={})  # another window, meanwhile
    monkeypatch.setattr(jobs, "_deliver", slow)
    assert main(RUN) == 3
    assert "adaption-kit wait 1" in capsys.readouterr().out


def test_an_id_in_capitals_is_the_same_job(api):
    assert main(RUN) == 0 and main(["wait", saved(1)["id"].upper()]) == 0
    assert len(jobs.all_jobs()) == 1 and main(["fetch", "1"]) == 0


def test_a_failed_later_run_is_not_recommended(api, capsys):
    api.in_place = True
    assert main(RUN) == 0 and main(["wait", "1"]) == 0
    main(FULL)
    api.run_status = "failed"
    api.polls.clear()
    main(["wait", "2"])
    capsys.readouterr()
    assert main(["fetch", "1"]) != 0
    assert "Use job 2" not in capsys.readouterr().err


def test_training_again_on_new_rows_is_not_a_repeat(api):
    api.in_place = True
    main(RUN), main(["wait", "1"])
    assert main(TRAIN) == 0 and main(TRAIN) == 2
    main(FULL), main(["wait", "3"])
    assert main(TRAIN) == 0


def test_a_line_cut_during_a_download_can_be_retried(api, capsys, monkeypatch):
    import httpx
    import adaption._response as sdk
    main(RUN), main(["wait", "1"])
    names = [n for n in dir(sdk) if hasattr(getattr(sdk, n), "stream_to_file") and "Async" not in n]

    def cut(self, path, **kw):
        Path(path).write_bytes(b"{")
        raise httpx.ReadError("cut")
    with monkeypatch.context() as patch:
        for n in names:
            patch.setattr(getattr(sdk, n), "stream_to_file", cut)
        assert main(["fetch", "1"]) == 1
    err = capsys.readouterr().err
    assert "again" in err and "bug" not in err and not list(Path(".").glob("*.part"))
    assert main(["fetch", "1"]) == 0


def test_a_cut_model_can_be_fetched_again(api):
    main(TRAIN), main(["wait", "1"])
    whole = api.model
    api.model = whole[:-20]
    assert main(["fetch", "1"]) == 1
    api.model = whole
    assert main(["fetch", "1"]) == 0 and Path("model-1/adapter.bin").exists()


def test_a_model_that_is_already_here_is_only_unpacked(api):
    main(TRAIN), main(["wait", "1"])
    assert main(["fetch", "1", "--keep-packed"]) == 0
    api.model = b""
    assert main(["fetch", "1"]) == 0 and Path("model-1/adapter.bin").exists()


def test_a_busy_lock_file_does_not_block_the_launch(api, monkeypatch):
    real, failures = Path.unlink, [1, 1]

    def unlink(self, missing_ok=False):
        if self.name == "lock" and failures:
            failures.pop()
            raise PermissionError("scanner")
        return real(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", unlink)
    assert main(RUN) == 0 and not Path(".adaption/lock").exists()


def test_an_empty_job_file_does_not_block_the_folder(api):
    assert main(RUN) == 0
    Path(".adaption/jobs/2.json").write_text("")
    assert main(["jobs"]) == 0 and main(["wait", "1"]) == 0 and main(TRAIN) == 0
