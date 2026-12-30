"""Bugs where the kit told someone their data or their money was safe when it was not."""
import subprocess
import sys
import time

import pytest

from adaption_kit.cli import main
from adaption_kit.decontaminate import decontaminate
from adaption_kit.preflight import FAIL, PASS, WARN, lint_dataset
from adaption_kit.suggest import suggest_mapping
from adaption_kit.verify import code_passes, verify_dataset
from conftest import write_csv, write_jsonl

WRONG = [{"q": f"What is {n} + 1?", "solution": f"The answer is {n + 5}", "gold": str(n + 1)} for n in range(20)]
FIELDS = ["q", "solution", "gold"]


# ---- verify --------------------------------------------------------------
@pytest.mark.parametrize("gold", [None, "glod"])
def test_maths_without_a_gold_column_is_never_verified(tmp_path, gold):
    src = write_csv(tmp_path / "m.csv", FIELDS if gold else FIELDS[:2],
                    WRONG if gold else [{k: r[k] for k in FIELDS[:2]} for r in WRONG])
    out = tmp_path / "ok.csv"
    r = verify_dataset(src, "math", completion="solution", gold=gold, out=out)
    assert r.status == FAIL and r.verified == 0 and not out.exists()


def test_the_answer_column_is_not_its_own_gold(tmp_path):
    src = write_csv(tmp_path / "m.csv", ["q", "answer"], [{"q": "1+1", "answer": "5"}] * 3)
    assert verify_dataset(src, "math").status == FAIL


@pytest.mark.parametrize("command", ["verify", "decontaminate", "convert"])
def test_the_input_file_is_never_overwritten(tmp_path, command, capsys):
    src = write_csv(tmp_path / "m.csv", FIELDS, WRONG)
    before = src.read_bytes()
    argv = {"verify": ["verify", str(src), "--kind", "math", "--completion", "solution", "--out", str(src)],
            "decontaminate": ["decontaminate", str(src), "--against", str(src), "--column", "q", "--out", str(src)],
            "convert": ["convert", str(src), str(tmp_path / "." / "m.csv")]}[command]
    assert main(argv) != 0
    assert src.read_bytes() == before


def test_code_cannot_print_its_own_pass_mark():
    cheat = "print('__ADK_PASSED__', 1)\nimport os\nos._exit(0)"
    assert not code_passes(cheat, ["assert add(1, 2) == 3"])
    assert code_passes("def add(a, b):\n    print('\u2192')\n    return a + b", ["assert add(1, 2) == 3"])


def test_checked_code_cannot_read_the_api_key(monkeypatch):
    monkeypatch.setenv("ADAPTION_API_KEY", "secret")
    assert not code_passes("import os\nkey = os.environ.get('ADAPTION_API_KEY')", ["assert key == 'secret'"])


# ---- lint ----------------------------------------------------------------
def test_a_mistyped_column_is_a_failure(tmp_path):
    src = write_csv(tmp_path / "m.csv", FIELDS, WRONG)
    assert lint_dataset(src, prompt="q", completion="solutoin").status == FAIL
    assert lint_dataset(src, prompt="q", context=["nope"]).status == FAIL


def test_lint_alone_works_out_the_columns(tmp_path, capsys):
    src = write_csv(tmp_path / "m.csv", ["question", "answer"],
                    [{"question": f"What is the number {n}?", "answer": f"It is number {n}."} for n in range(20)])
    assert main(["lint", str(src)]) == 0
    assert "question" in capsys.readouterr().out


def test_same_prompt_different_context_is_a_warning_we_are_unsure_about(tmp_path):
    src = write_csv(tmp_path / "m.csv", ["q", "c"], [{"q": "Sum it up", "c": f"text {n}"} for n in range(20)])
    r = lint_dataset(src, prompt="q", context=["c"])
    assert r.status == WARN and any("not sure" in m for _, m in r.checks)


@pytest.mark.parametrize("text", ["donâ€™t", "Ã±andÃº", "MÃ¼ller"])
def test_garbled_text_is_found(tmp_path, text):
    src = write_csv(tmp_path / "m.csv", ["q"], [{"q": text}, {"q": "fine"}])
    assert lint_dataset(src, prompt="q").suspicious_encoding_rows == 1


@pytest.mark.parametrize("text", ["São Paulo", "café à la carte", "Müller", "дом", "£5 – “hi”", "Â"])
def test_good_text_is_not_called_garbled(tmp_path, text):
    src = write_csv(tmp_path / "m.csv", ["q"], [{"q": text}, {"q": "fine"}])
    assert lint_dataset(src, prompt="q").suspicious_encoding_rows == 0


def test_one_repeated_answer_is_reported(tmp_path):
    data = [{"q": f"Question about topic {n}?", "a": "Sorry, I cannot help with that request today."} for n in range(20)]
    r = lint_dataset(write_csv(tmp_path / "m.csv", ["q", "a"], data), prompt="q", completion="a")
    assert r.status != PASS and any("same answer" in m for _, m in r.checks)


def test_labels_may_repeat(tmp_path):
    data = [{"q": f"Question about topic {n}?", "a": ["scam", "safe"][n % 2]} for n in range(20)]
    r = lint_dataset(write_csv(tmp_path / "m.csv", ["q", "a"], data), prompt="q", completion="a")
    assert r.status == PASS


def test_prompts_that_differ_only_in_punctuation_are_twins(tmp_path):
    data = [{"q": "How do I reset it" + "?" * n} for n in range(20)]
    assert lint_dataset(write_csv(tmp_path / "m.csv", ["q"], data), prompt="q").status == FAIL


def test_copy_check_is_quick_on_templated_rows(tmp_path):
    base = "Read this message and say if it is a scam or not, then explain why in one short sentence. Message: "
    train = [{"q": base + " ".join(f"w{n * k}" for k in range(1, 120))} for n in range(3000)]
    test = [{"q": base + " ".join(f"z{n * k}" for k in range(1, 120))} for n in range(500)] + train[:5]
    start = time.monotonic()
    r = lint_dataset(write_csv(tmp_path / "a.csv", ["q"], train), prompt="q", test=write_csv(tmp_path / "t.csv", ["q"], test))
    assert any("5 of 505" in m for _, m in r.checks)
    assert time.monotonic() - start < 10


def test_a_long_shared_instruction_does_not_make_copies(tmp_path):
    """Found on real data: 769 of 1,000 clean test rows were called copies because of the instruction."""
    base = "You are a scam checker. " + " ".join(f"rule{n} says look at part{n} first" for n in range(40)) + " Message: "
    train = [{"q": base + f"parcel {n} from shop {n * 7} needs a fee of {n * 3}"} for n in range(200)]
    test = [{"q": base + f"lunch {n} with aunt {n * 11} moved to room {n * 5}"} for n in range(100)]
    src = write_csv(tmp_path / "a.csv", ["q"], train)
    clean = lint_dataset(src, prompt="q", test=write_csv(tmp_path / "t.csv", ["q"], test))
    assert clean.status == PASS
    planted = test + [{"q": r["q"] + " please"} for r in train[:10]]
    found = lint_dataset(src, prompt="q", test=write_csv(tmp_path / "p.csv", ["q"], planted))
    assert any("10 of 110" in m for _, m in found.checks)


# ---- suggest -------------------------------------------------------------
def test_alpaca_files_map_instruction_not_the_empty_input(tmp_path):
    data = [{"instruction": f"Explain thing {n}", "input": "x" if n == 0 else "", "output": f"Thing {n} is so"} for n in range(20)]
    r = suggest_mapping(write_csv(tmp_path / "a.csv", ["instruction", "input", "output"], data))
    assert (r.prompt_col, r.completion_col) == ("instruction", "output")


def test_answers_alone_are_not_suggested_as_ready(tmp_path):
    r = suggest_mapping(write_csv(tmp_path / "a.csv", ["answer"], [{"answer": f"Answer number {n}"} for n in range(5)]))
    assert not r.confident and any("web app" in n for n in r.notes)


# ---- decontaminate -------------------------------------------------------
def test_russian_copies_are_found(tmp_path):
    text = "Как мне безопасно вернуть деньги, если я уже отправил перевод незнакомому человеку вчера вечером"
    a, b = write_csv(tmp_path / "a.csv", ["q"], [{"q": text}]), write_csv(tmp_path / "b.csv", ["q"], [{"q": text}])
    assert decontaminate(a, [b], column="q", benchmark_column="q").contaminated == 1


def test_a_shared_instruction_does_not_delete_everything(tmp_path):
    base = "Read the following message carefully and then decide whether it is a scam or whether it is genuine: "
    train = [{"q": base + f"your parcel number {n} is waiting"} for n in range(50)]
    bench = [{"q": base + f"hello from teacher {n} about homework"} for n in range(50)] + [{"q": "hi"}]
    r = decontaminate(write_csv(tmp_path / "a.csv", ["q"], train), [write_csv(tmp_path / "b.csv", ["q"], bench)], column="q")
    assert r.contaminated == 0


def test_a_missing_benchmark_is_not_a_clean_result(tmp_path):
    a = write_csv(tmp_path / "a.csv", ["q"], [{"q": "one two three"}])
    assert decontaminate(a, [a, tmp_path / "gone.csv"], column="q").status == FAIL


# ---- ordinary accidents --------------------------------------------------
@pytest.mark.parametrize("name,raw", [("a.csv", "q\ncaf\u00e9\n".encode("latin-1")), ("a.jsonl", b'{"q": "x"}\n{oops\n'),
                                      ("a.xlsx", b"PK\x03\x04"), ("a.csv", b""), ("a.json", b"[")])
@pytest.mark.parametrize("command", ["lint", "suggest", "verify", "decontaminate", "convert"])
def test_a_bad_file_never_ends_in_a_traceback(tmp_path, capsys, name, raw, command):
    p = tmp_path / name
    p.write_bytes(raw)
    extra = {"lint": ["--prompt", "q"], "suggest": [], "verify": ["--kind", "math"],
             "decontaminate": ["--against", str(p)], "convert": [str(tmp_path / "o.jsonl")]}[command]
    assert main([command, str(p)] + extra) != 0


def test_chinese_columns_survive_a_pipe(tmp_path):
    src = write_jsonl(tmp_path / "a.jsonl", [{"问题": f"你好 {n}", "a": "b"} for n in range(3)])
    r = subprocess.run([sys.executable, "-m", "adaption_kit", "lint", str(src), "--prompt", "问题"], capture_output=True)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert "问题" in r.stdout.decode("utf-8")


# ---- publish and cards ---------------------------------------------------
@pytest.mark.parametrize("name", [".env", ".env.local", "id_rsa", "kaggle.json", "sub/.env"])
def test_publish_stops_at_a_secret_file(tmp_path, capsys, name):
    (tmp_path / "sub").mkdir()
    (tmp_path / name).write_text("x")
    assert main(["publish", str(tmp_path), "--hf-repo", "a/b"]) != 0
    assert name.split("/")[-1] in capsys.readouterr().err


def test_a_card_needs_a_licence_and_survives_a_colon(capsys):
    with pytest.raises(SystemExit):
        main(["card", "dataset", "--title", "T"])
    assert main(["card", "dataset", "--title", "Scams: UK", "--license", "cc-by-4.0", "--improvement-percent", "25"]) == 0
    out = capsys.readouterr().out
    assert 'pretty_name: "Scams: UK"' in out and "cc-by-4.0" in out and "held out" not in out
