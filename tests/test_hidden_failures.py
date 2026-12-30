"""Places where something went wrong and the tool said nothing, or said the wrong thing."""
from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from adaption_kit import jobs, publish
from adaption_kit.cli import main
from adaption_kit.decontaminate import decontaminate
from adaption_kit.verify import verify_dataset
from conftest import write_jsonl
from test_jobs import RUN, TRAIN, saved


@pytest.fixture
def api(workdir, server):
    pytest.importorskip("adaption")
    return server()


def test_following_the_run_by_id_does_not_make_the_launch_never_started(api, monkeypatch):
    api.drop, api.list_runs = 1, True
    assert main(TRAIN) == 3
    run = next(iter(api.runs))
    assert main(["wait", run]) == 0
    monkeypatch.setattr(jobs, "LISTING_DELAY", jobs.timedelta(0))
    main(["wait", "1"])
    assert saved(1)["state"] != "refused" and saved(1).get("id") in (None, run)
    assert main(TRAIN) == 2 and len(api.runs) == 1


@pytest.mark.parametrize("state,said", [("failed", "failed"), ("started", "wait 1")])
def test_training_needs_a_finished_dataset(api, capsys, state, said):
    main(RUN)
    if state == "failed":
        api.run_status = "failed"
        main(["wait", "1"])
    capsys.readouterr()
    assert main(["train", "1", "--max-credits", "50"]) == 2
    assert said in capsys.readouterr().err and len(api.launches) == 1


def test_an_unclear_launch_says_why(api, capsys):
    api.launch_status = 503
    assert main(RUN) == 3
    assert "503" in capsys.readouterr().out


def test_a_full_disk_does_not_delete_the_model(api, capsys, monkeypatch):
    main(TRAIN), main(["wait", "1"])

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as patch:
        patch.setattr(jobs.tarfile.TarFile, "extractall", full)
        assert main(["fetch", "1"]) == 2
    assert Path("model-1.tar").exists() and "No space" in capsys.readouterr().err
    assert main(["fetch", "1"]) == 0


def test_a_scoring_error_does_not_hide_finished_rows(api, capsys, monkeypatch):
    class Gone(Exception):
        status_code = 404
    Gone.__module__ = "adaption"
    main(RUN)

    def quality(*a, **k):
        raise Gone("no evaluation")
    monkeypatch.setattr(jobs, "quality", quality)
    assert main(["wait", "1"]) == 0
    out = capsys.readouterr().out
    assert "404" in out and "fetch 1" in out


def test_an_old_finished_status_is_not_taken_for_the_new_run(api, monkeypatch):
    api.in_place = True
    main(RUN), main(["wait", "1"])
    main(RUN + ["--max-rows", "900"])
    looks = iter(["succeeded", "succeeded", "running", "succeeded"])
    seen = []

    def look(client, job):
        seen.append(next(looks))
        return SimpleNamespace(status=seen[-1], progress=None, error_data=None)
    monkeypatch.setattr(jobs, "_look", look)
    assert main(["wait", "2"]) == 0 and len(seen) == 4


# ---- the free checks -----------------------------------------------------
def test_decontaminate_does_not_claim_rows_are_gone(tmp_path):
    text = {"prompt": "one two three four five six seven eight nine ten eleven twelve thirteen fourteen"}
    train = write_jsonl(tmp_path / "a.jsonl", [text, {"prompt": "something else entirely, not in the test"}])
    test = write_jsonl(tmp_path / "b.jsonl", [text])
    report = decontaminate(train, [test])
    assert report.status == "FAIL" and "--out" in report.summary() and "were removed" not in report.summary()
    report = decontaminate(train, [test], out=tmp_path / "c.jsonl")
    assert report.status == "WARN" and "were removed" in report.summary()


def test_nothing_right_is_a_fail(tmp_path):
    data = write_jsonl(tmp_path / "a.jsonl", [{"solution": "The answer is 1.", "gold": "2"}] * 3)
    assert verify_dataset(data, "math", completion="solution", gold="gold", out=tmp_path / "b.jsonl").status == "FAIL"


def test_wrong_rows_without_a_clean_file_are_a_fail(tmp_path):
    rows = [{"solution": "The answer is 1.", "gold": "1"}, {"solution": "The answer is 1.", "gold": "2"}]
    data = write_jsonl(tmp_path / "a.jsonl", rows)
    assert verify_dataset(data, "math", completion="solution", gold="gold").status == "FAIL"
    assert verify_dataset(data, "math", completion="solution", gold="gold", out=tmp_path / "b.jsonl").status == "WARN"


# ---- publishing ----------------------------------------------------------
@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    (root / "dataset-metadata.json").write_text("{}")
    return root


def test_private_data_never_goes_into_a_public_repo(folder, monkeypatch):
    uploads = []
    hub = ModuleType("huggingface_hub")
    hub.HfApi = lambda token: SimpleNamespace(
        create_repo=lambda **k: None, repo_info=lambda *a, **k: SimpleNamespace(private=False),
        upload_folder=lambda **k: uploads.append(k))
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setenv("HF_TOKEN", "hf_fake")
    with pytest.raises(RuntimeError, match="public"):
        publish.publish_to_hf(folder, "me/x")
    assert not uploads


@pytest.fixture
def kaggle(monkeypatch):
    fake = SimpleNamespace(authenticate=lambda: None, dataset_list=lambda **k: [],
                           dataset_create_new=lambda **k: SimpleNamespace(status="ok", error=""))
    module = ModuleType("kaggle.api.kaggle_api_extended")
    module.KaggleApi = lambda: fake
    for name in ("kaggle", "kaggle.api"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    monkeypatch.setitem(sys.modules, "kaggle.api.kaggle_api_extended", module)
    return fake


def test_a_kaggle_error_is_an_error(folder, kaggle):
    assert publish.publish_to_kaggle(folder, "me/x") == "me/x"
    kaggle.dataset_create_new = lambda **k: SimpleNamespace(status="error", error="title already in use")
    with pytest.raises(RuntimeError, match="already in use"):
        publish.publish_to_kaggle(folder, "me/x")


def test_kaggle_being_down_is_not_a_missing_dataset(folder, kaggle):
    def down(**k):
        raise ConnectionError("down")
    kaggle.dataset_list = down
    with pytest.raises(ConnectionError):
        publish.publish_to_kaggle(folder, "me/x")


def test_a_kaggle_error_still_says_hugging_face_worked(folder, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("kaggle said no")
    monkeypatch.setattr(publish, "publish_to_hf", lambda *a, **k: "https://huggingface.co/datasets/me/x")
    monkeypatch.setattr(publish, "publish_to_kaggle", broken)
    with pytest.raises(RuntimeError, match="huggingface.co/datasets/me/x"):
        publish.publish(folder, hf_repo="me/x", kaggle_slug="me/x")
