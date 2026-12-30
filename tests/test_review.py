"""What a code review found before 0.3: each of these gave a wrong result once."""
from __future__ import annotations

import importlib
import sys
from types import SimpleNamespace

import pytest

from adaption_kit import jobs, publish, verify as v
from adaption_kit.cli import main
from adaption_kit.client import KitError
from adaption_kit.convert import save_rows
from conftest import write_jsonl

FN = "def f(x):\n    return x + 1"
BAD = "def f(x):\n    return x"


# ---- jobs ----------------------------------------------------------------
def second_run(server, monkeypatch, looks):
    pytest.importorskip("adaption")
    from test_jobs import RUN
    api = server()
    api.in_place = True
    main(RUN), main(["wait", "1"])
    main([*RUN, "--max-rows", "900"])
    looks = iter(looks)
    monkeypatch.setattr(jobs, "_look", lambda client, job: SimpleNamespace(
        status=next(looks), progress=None, error_data=None))
    return api


def test_an_old_failure_is_not_the_new_run(server, monkeypatch, workdir):
    second_run(server, monkeypatch, ["failed", "failed", "running", "succeeded"])
    assert main(["wait", "2"]) == 0


def test_running_out_of_time_does_not_make_an_old_status_true(server, monkeypatch, workdir):
    second_run(server, monkeypatch, ["failed"] * 9)
    assert main(["wait", "2", "--timeout", "0"]) == 3
    assert jobs.find("2")["state"] == "started"


def test_fetch_does_not_take_the_rows_of_the_run_before(server, monkeypatch, workdir, capsys):
    second_run(server, monkeypatch, ["succeeded"] * 9)
    assert main(["fetch", "2"]) == 1 and "wait 2" in capsys.readouterr().err
    assert not list(workdir.glob("adapted-2*"))


def test_a_second_score_on_one_dataset_comes_with_a_warning(server, monkeypatch, workdir, capsys):
    second_run(server, monkeypatch, ["running", "succeeded"])
    capsys.readouterr()
    assert main(["wait", "2"]) == 0 and "job 1" in capsys.readouterr().out


def test_a_listed_run_without_a_model_does_not_crash():
    run = SimpleNamespace(model=None, max_iterations=1, target_win_rate=0.6)
    assert jobs._same_settings(run, {"request": {"model": "a/b"}}) is False


# ---- verify --------------------------------------------------------------
@pytest.mark.parametrize("gold, pred", [("50%", "50"), ("25\\%", "25"), ("50", "50%")])
def test_percent_sign_on_either_side(gold, pred):
    assert v.answers_equivalent(gold, pred)


@pytest.mark.parametrize("gold, pred", [("0.5%", "0.5"), ("0.5", "0.5%")])
def test_half_a_percent_is_not_a_half(gold, pred):
    assert not v.answers_equivalent(gold, pred)


def test_the_last_answer_on_a_line_counts():
    assert v.extract_final_answer("The answer is 12. Wait, answer is 13") == "13"
    assert v.extract_final_answer("The answer is 12.") == "12"


def test_a_test_is_only_called_if_it_is_really_called():
    tests = "assert True or f\ndef test_f():\n    assert f(1) == 2\ndef my_test_f():\n    pass\nmy_test_f()"
    assert v.check_code(BAD, tests) is False and v.check_code(FN, tests) is True


@pytest.mark.parametrize("tests", [
    "class TestX:\n    def setup_method(self):\n        self.v = 1\n    def test_a(self):\n        assert f(self.v) == 2",
    "def setup_module():\n    global n\n    n = 1\ndef test_a():\n    assert f(n) == 2",
])
def test_tests_that_need_a_setup_are_not_called_wrong(tests):
    assert v.check_code(FN, tests) is None


def test_the_code_can_use_installed_packages(tmp_path, monkeypatch):
    home = tmp_path / "site-packages"
    home.mkdir()
    (home / "my_package_x.py").write_text("one = 1", encoding="utf-8")
    monkeypatch.setattr(sys, "path", [*sys.path, str(home)])
    assert v.check_code("import my_package_x\n" + FN, ["assert f(my_package_x.one) == 2"]) is True


# ---- files ---------------------------------------------------------------
@pytest.mark.parametrize("name", ["a.jsonl", "a.csv"])
@pytest.mark.parametrize("cell", [b"\x89PNG", {"bytes": b"\x89PNG"}])
def test_pictures_are_not_written_as_python_text(tmp_path, name, cell):
    with pytest.raises(KitError, match="binary"):
        save_rows(tmp_path / name, [{"image": cell}], ["image"])
    assert not (tmp_path / name).exists()


@pytest.mark.parametrize("command", [["verify", "--kind", "math"], ["decontaminate", "--against", "b.jsonl"], ["compare"]])
def test_a_bad_out_name_is_said_before_the_work(workdir, monkeypatch, capsys, command):
    write_jsonl(workdir / "a.jsonl", [{"prompt": "q", "completion": "1", "gold": "1", "enhanced_completion": "1"}])
    write_jsonl(workdir / "b.jsonl", [{"prompt": "q"}])
    for module in ("verify", "decontaminate", "compare"):
        monkeypatch.setattr(importlib.import_module(f"adaption_kit.{module}"), "_load_rows", lambda *a: pytest.fail("worked first"))
    assert main([command[0], "a.jsonl", *command[1:], "--out", "good.json"]) == 2
    assert ".json" in capsys.readouterr().err


# ---- Kaggle --------------------------------------------------------------
@pytest.mark.parametrize("seen, public, sent", [(False, False, 0), (None, False, 0), (True, False, 1), (False, True, 1)])
def test_private_files_do_not_go_to_a_public_kaggle_dataset(tmp_path, monkeypatch, seen, public, sent):
    (tmp_path / "dataset-metadata.json").write_text("{}", encoding="utf-8")
    uploads = []

    class Api:
        def authenticate(self):
            pass

        def dataset_list(self, **k):
            return [SimpleNamespace(ref="me/ds", is_private=seen)]

        def dataset_create_version(self, **k):
            uploads.append(k)
    monkeypatch.setitem(sys.modules, "kaggle", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "kaggle.api", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "kaggle.api.kaggle_api_extended", SimpleNamespace(KaggleApi=Api))
    if sent:
        publish.publish_to_kaggle(tmp_path, "me/ds", public=public)
    else:
        with pytest.raises(RuntimeError, match="public"):
            publish.publish_to_kaggle(tmp_path, "me/ds", public=public)
    assert len(uploads) == sent


def test_the_commands_in_the_walkthroughs_exist():
    import re
    from pathlib import Path

    from adaption_kit.cli import build_parser
    for page in (Path(__file__).parent.parent / "examples").glob("*.md"):
        for block in re.findall(r"```bash\n(.*?)```", page.read_text("utf-8"), re.S):
            for line in block.replace("\\\n", " ").splitlines():
                if line.startswith("adaption-kit "):
                    import shlex
                    build_parser().parse_args(shlex.split(line)[1:])
