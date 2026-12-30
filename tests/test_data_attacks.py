"""Data files that once got the wrong verdict, each next to a control that must get the other one."""
import json
import textwrap

import pytest

from adaption_kit.cli import main
from adaption_kit.decontaminate import decontaminate
from adaption_kit.preflight import FAIL, PASS, WARN, lint_dataset
from adaption_kit.verify import answers_equivalent, code_passes, extract_final_answer, verify_dataset
from conftest import write_csv, write_jsonl


def questions(n, start=0):
    topics = ["the boiler", "a red bike", "my passport", "the printer", "wet shoes", "an old laptop", "green paint"]
    verbs = ["repair", "sell", "clean", "insure", "store"]
    return [{"q": f"Where can I {verbs[i % 5]} {topics[i % 7]} near stop {i * 13} on a {i}th?", "a": f"Try desk {i}."}
            for i in range(start, start + n)]


def verdicts(tmp_path, train, test):
    """(lint says copies, rows decontaminate removed)"""
    a, b = write_jsonl(tmp_path / "tr.jsonl", train), write_jsonl(tmp_path / "te.jsonl", test)
    r = lint_dataset(a, prompt="q", test=b)
    return any("are copies" in m for _, m in r.checks), decontaminate(a, [b], column="q", benchmark_column="q").contaminated


# ---- maths ---------------------------------------------------------------
@pytest.mark.parametrize("gold,answer", [
    ("inf", "5"), ("0.0000001", "0.0000009"), ("1000000.5", "1000001"), ("5 1/2", "25.5"), ("(1, 200)", "1200"),
    ("0.5", r"0.5\%"), ("6.63e-34", "1.6e-19"), ("nan", "nan1"), ("3", "4")])
def test_wrong_maths_is_wrong(gold, answer):
    assert not answers_equivalent(gold, answer)


@pytest.mark.parametrize("gold,answer", [("1/2", "0.5"), ("1,234", "1234"), ("5 1/2", "5.5"), ("(1, 2)", "(1,2)"),
                                         ("0.1", "0.10"), ("50%", r"50\%"), ("-3", "-3.0")])
def test_right_maths_is_right(gold, answer):
    assert answers_equivalent(gold, answer)


def test_a_number_in_a_sentence_is_not_an_answer():
    assert extract_final_answer("Sorry, I could not solve problem 12") is None
    assert extract_final_answer("So the answer is 12.5.") == "12.5"
    assert extract_final_answer("We add them.\n12") == "12"


def test_some_wrong_rows_fail_without_a_clean_file(tmp_path):
    data = [{"q": "x", "solution": f"The answer is {n if n > 4 else 999}", "gold": str(n)} for n in range(100)]
    r = verify_dataset(write_jsonl(tmp_path / "m.jsonl", data), "math", completion="solution")
    assert (r.failed, r.status) == (5, FAIL)


def test_sympy_never_gets_python():
    from adaption_kit.verify import _plain_maths
    assert _plain_maths("sqrt(2)/2") and _plain_maths("x^2-1")
    for bad in ("__import__('os').system('x')", "9^9^9", "2^99999", "exec", "a.b", "x[0]", "lambda: 1"):
        assert not _plain_maths(bad), bad


# ---- code ----------------------------------------------------------------
WRONG, RIGHT = "def add(a, b):\n    return a - b", "def add(a, b):\n    return a + b"


@pytest.mark.parametrize("tests", [["assert add(2, 3) == 5"], '["assert add(2, 3) == 5"]', "['assert add(2, 3) == 5']",
                                   "def check(candidate):\n    assert candidate(2, 3) == 5"])
def test_code_is_checked_by_asserts_that_ran(tests):
    assert code_passes(RIGHT, tests, entry_point="add") and not code_passes(WRONG, tests, entry_point="add")


@pytest.mark.parametrize("tests", ["add(2, 3) == 5", "def check(candidate):\n    assert candidate(2, 3) == 5",
                                   "import unittest\nclass T(unittest.TestCase):\n    def test(self):\n        assert 0"])
def test_tests_that_check_nothing_verify_nothing(tests):
    assert not code_passes(WRONG, tests) and not code_passes(RIGHT, tests)


# ---- copies --------------------------------------------------------------
LEAK = "A train leaves Leeds at nine and drives eighty miles per hour, when does it reach a town two hundred miles away?"


@pytest.mark.parametrize("times", [1, 5, 8, 20])
def test_a_question_that_leaked_many_times_is_found(tmp_path, times):
    train = questions(52) + [{"q": f"Lead{chr(97 + i)} number {i}: {LEAK}"} for i in range(times)]
    assert verdicts(tmp_path, train, questions(10, 100) + [{"q": LEAK}]) == (True, times)


def test_chinese_near_copies_are_found(tmp_path):
    text = "如果我昨天晚上已经把钱转给了一个陌生人现在应该怎么安全地把钱拿回来"
    assert verdicts(tmp_path, [{"q": "请回答" + text}, {"q": "今天天气怎么样我想出去走走"}], [{"q": text}]) == (True, 1)


def test_another_sign_is_another_question(tmp_path):
    train = [{"q": f"What is {n} + {n + 7}?"} for n in range(10, 20)] + [{"q": f"What does x << {n} give?"} for n in range(4)]
    test = [{"q": f"What is {n} * {n + 7}?"} for n in range(10, 20)] + [{"q": f"What does x >> {n} give?"} for n in range(4)]
    assert verdicts(tmp_path, train, test) == (False, 0)


@pytest.mark.parametrize("n,m", [(5, 5), (6, 5), (3, 20), (20, 5), (60, 60)])
def test_a_shared_instruction_is_not_a_copy(tmp_path, n, m):
    base = "Read the message below very carefully and decide if it is a scam or if it is real, then explain it. Message: "
    train = [{"q": base + r["q"]} for r in questions(n)]
    test = [{"q": base + f"grandma baked {i * 31} pies for club {i * 17} yesterday"} for i in range(m)]
    assert verdicts(tmp_path, train, test) == (False, 0)


def test_many_different_instructions(tmp_path):
    words = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa".split()
    heads = [" ".join(words[(i * k) % 16] + str(i) for k in range(1, 17)) for i in range(30)]
    train = [{"q": f"{heads[i % 30]} {r['q']}"} for i, r in enumerate(questions(300))]
    test = [{"q": f"{heads[i % 30]} grandma baked {i * 31} pies for club {i * 17}"} for i in range(300)]
    assert verdicts(tmp_path, train, test) == (False, 0)


def test_short_questions_of_one_kind_are_not_copies(tmp_path):
    train = [{"q": f"What is the capital of {c}?"} for c in ("Germany", "Spain")]
    test = [{"q": f"What is the capital of {c}?"} for c in ("France", "Italy")]
    assert verdicts(tmp_path, train, test) == (False, 0)


def test_the_benchmark_is_not_overwritten(tmp_path):
    a, b = write_jsonl(tmp_path / "a.jsonl", questions(5)), write_jsonl(tmp_path / "b.jsonl", questions(2))
    before = b.read_bytes()
    assert main(["decontaminate", str(a), "--against", str(b), "--column", "q", "--out", str(b)]) != 0
    assert b.read_bytes() == before


# ---- lint ----------------------------------------------------------------
@pytest.mark.parametrize("text", ["q,a\n" + "".join(f"Hi, how is {n}?,fine\n" for n in range(24)),
                                  'q,a\none?,yes\ntwo?,"no\n' + "".join(f"what {n}?,yes\n" for n in range(40))])
def test_a_torn_csv_is_an_error(tmp_path, capsys, text):
    p = tmp_path / "a.csv"
    p.write_text(text)
    assert main(["lint", str(p), "--prompt", "q", "--completion", "a"]) != 0


def test_quoted_commas_and_long_answers_are_fine(tmp_path):
    data = [{"q": f"Hi, how is {n}?", "a": "one\n\n* a point, or two\n* another\n" * 20 + str(n)} for n in range(5)]
    assert lint_dataset(write_csv(tmp_path / "a.csv", ["q", "a"], data), prompt="q", completion="a").status == PASS


def lint_answers(tmp_path, answers, **kw):
    data = [dict(r, a=a) for r, a in zip(questions(len(answers)), answers, strict=True)]
    return lint_dataset(write_jsonl(tmp_path / "a.jsonl", data), prompt="q", completion="a", **kw)


@pytest.mark.parametrize("answers,verdict", [
    (["positive"] * 200, WARN), (["[insert answer here]"] * 24, FAIL), (["None"] * 24, WARN), (["N/A"] * 24, FAIL),
    (["Na", "K", "Fe", "null", "NaN", "?", "None", "H", "O", "C"], PASS), (["yes", "no"] * 20, PASS),
    (["Er sagte „Viel Spaß“ und ging", "groß…", "Straße"], PASS), (["donâ€™t", "ok", "fine"], WARN)])
def test_answers(tmp_path, answers, verdict):
    assert lint_answers(tmp_path, answers).status == verdict


def test_one_column_cannot_be_both(tmp_path):
    assert lint_dataset(write_jsonl(tmp_path / "a.jsonl", questions(20)), prompt="q", completion="q").status == FAIL


def test_a_constant_prompt_fails_with_a_constant_context_too(tmp_path):
    data = [{"q": "Sum it up", "c": f"text {n % 2}"} for n in range(200)]
    assert lint_dataset(write_jsonl(tmp_path / "a.jsonl", data), prompt="q", context=["c"]).status == FAIL
    few = [{"q": f"Question {n % 21}?"} for n in range(1000)]
    assert lint_dataset(write_jsonl(tmp_path / "b.jsonl", few), prompt="q").status == FAIL


# ---- files ---------------------------------------------------------------
@pytest.mark.parametrize("argv", [["lint", "."], ["decontaminate", "a.jsonl", "--against", "b.jsonl", "--column", "q", "--out", "."],
                                  ["convert", "s.jsonl", "s.csv"], ["decontaminate", "s.jsonl", "--against", "b.jsonl", "--column", "q", "--out", "o.jsonl"],
                                  ["decontaminate", "a.jsonl", "--against", "b.jsonl", "--column", "q", "--out", "o.json"]])
def test_no_traceback_and_no_half_file(tmp_path, monkeypatch, capsys, argv):
    monkeypatch.chdir(tmp_path)
    write_jsonl(tmp_path / "a.jsonl", questions(5))
    write_jsonl(tmp_path / "b.jsonl", questions(2, 50))
    (tmp_path / "s.jsonl").write_text(json.dumps({"q": "broken \ud83d emoji"}))
    assert main(argv) != 0
    assert "Traceback" not in capsys.readouterr().err
    assert {p.name for p in tmp_path.iterdir()} == {"a.jsonl", "b.jsonl", "s.jsonl"}


@pytest.mark.parametrize("name", ["prod.env", "credentials.json", "secrets.yaml", "token.txt"])
def test_more_secret_files(tmp_path, capsys, name):
    (tmp_path / name).write_text("x")
    assert main(["publish", str(tmp_path), "--hf-repo", "a/b"]) != 0
    assert name in capsys.readouterr().err


def test_indented_code_still_counts():
    assert code_passes("```python\n" + RIGHT + "\n```", [textwrap.dedent("""
        for x in range(3):
            assert add(x, 1) == x + 1
    """)])
