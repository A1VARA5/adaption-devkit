"""Checks for files that look fine and train badly."""
from adaption_kit.cli import main
from adaption_kit.preflight import FAIL, PASS, WARN, lint_dataset
from conftest import write_csv

QA = [{"q": f"How do I reset device number {n} after update {n * 7}?", "a": f"Hold button {n} for {n + 3} seconds."}
      for n in range(40)]


def rows(tmp_path, data, name="d.csv"):
    return write_csv(tmp_path / name, ["q", "a"], data)


def said(report, word):
    return [m for level, m in report.checks if level != PASS and word in m]


def test_clean_file_raises_no_new_alarm(tmp_path):
    r = lint_dataset(rows(tmp_path, QA), prompt="q", completion="a")
    assert r.status == PASS


def test_filler_answers_are_a_failure_when_common(tmp_path):
    data = [dict(x, a=["N/A", "null", "TODO", "-", "I don't know."][i % 5]) if i % 3 == 0 else x for i, x in enumerate(QA)]
    r = lint_dataset(rows(tmp_path, data), prompt="q", completion="a")
    assert r.status == FAIL and said(r, "filler")


def test_one_filler_answer_is_a_warning(tmp_path):
    r = lint_dataset(rows(tmp_path, [dict(QA[0], a="n/a")] + QA[1:]), prompt="q", completion="a")
    assert r.status == WARN and said(r, "filler")


def test_real_short_labels_are_not_filler(tmp_path):
    data = [dict(x, a=["yes", "no", "0", "none of the above applies to this device"][i % 4]) for i, x in enumerate(QA)]
    assert not said(lint_dataset(rows(tmp_path, data), prompt="q", completion="a"), "filler")


def test_same_prompt_with_different_answers_is_reported(tmp_path):
    r = lint_dataset(rows(tmp_path, QA + [dict(QA[0], a="Never press it.")]), prompt="q", completion="a")
    assert said(r, "different answers")


def test_near_copies_of_test_rows_are_found(tmp_path):
    copied = [{"q": "Please tell me: " + QA[0]["q"].upper(), "a": "x"}, {"q": "What is the capital of France?", "a": "Paris"}]
    r = lint_dataset(rows(tmp_path, QA), prompt="q", completion="a", test=rows(tmp_path, copied, "t.csv"))
    assert r.status == FAIL
    assert "1 of 2" in said(r, "test")[0]


def test_a_short_question_with_words_around_it_is_a_copy(tmp_path):
    data = [{"q": f"How do I reset model {n}?", "a": f"Hold it {n} s"} for n in range(40)]
    copied = [{"q": "Please tell me: how do I reset model 7?"}, {"q": "How do I reset model 77?"}]
    r = lint_dataset(rows(tmp_path, data), prompt="q", completion="a", test=write_csv(tmp_path / "t.csv", ["q"], copied))
    assert "1 of 2" in said(r, "test")[0]


def test_unrelated_test_file_passes(tmp_path):
    other = [{"q": "What is the capital of France and why is it famous?", "a": "Paris"}]
    r = lint_dataset(rows(tmp_path, QA), prompt="q", completion="a", test=rows(tmp_path, other, "t.csv"))
    assert r.status == PASS


def test_a_test_file_that_cannot_be_checked_is_not_a_pass(tmp_path):
    good = rows(tmp_path, QA)
    assert lint_dataset(good, prompt="q", test=tmp_path / "gone.csv").status == FAIL
    wrong = write_csv(tmp_path / "w.csv", ["question"], [{"question": "hi"}])
    assert lint_dataset(good, prompt="q", test=wrong).status == FAIL


def test_only_an_answer_column_fails_because_the_api_refuses_it(tmp_path, capsys):
    assert main(["lint", str(rows(tmp_path, QA)), "--completion", "a"]) == 1
    assert "prompt column" in capsys.readouterr().out
