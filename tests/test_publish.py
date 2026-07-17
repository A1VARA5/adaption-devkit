"""Tests for adaption_kit.publish - the manual 501 workaround.

Only the input-validation and orchestration paths are exercised; nothing here
touches Hugging Face or Kaggle. The publish() orchestration test monkeypatches
the two upload helpers so we can assert the private/public wiring and the report
without any optional dependency or network. The direct-helper validation tests
are guarded with importorskip so they only run where the optional client is
importable (they still never reach the network - the directory check happens
before any auth or upload).
"""

from __future__ import annotations

import pytest

from adaption_kit import publish as publish_mod
from adaption_kit.publish import PublishResult, publish


# ----------------------------------------------------------------- pure paths
def test_publish_requires_a_target():
    """Neither hf_repo nor kaggle_slug -> ValueError before any work."""
    with pytest.raises(ValueError):
        publish("some_folder")


def test_publish_result_summary_reports_nothing_when_empty():
    result = PublishResult()
    text = result.summary()
    assert "nothing published" in text


def test_publish_result_summary_lists_targets_and_notes():
    result = PublishResult(
        hf_url="https://huggingface.co/datasets/me/ds",
        kaggle_ref="me/ds",
        notes=["a note"],
    )
    text = result.summary()
    assert "https://huggingface.co/datasets/me/ds" in text
    assert "me/ds" in text
    assert "note: a note" in text


# ----------------------------------------------- orchestration (helpers faked)
def test_publish_defaults_private_and_records_both_targets(monkeypatch, tmp_path):
    """publish() defaults to private: HF gets private=True, Kaggle public=False."""
    seen = {}

    def fake_hf(folder, hf_repo, private=True):
        seen["hf"] = {"folder": str(folder), "hf_repo": hf_repo, "private": private}
        return "https://huggingface.co/datasets/" + hf_repo

    def fake_kaggle(folder, kaggle_slug, public=False):
        seen["kaggle"] = {
            "folder": str(folder),
            "kaggle_slug": kaggle_slug,
            "public": public,
        }
        return kaggle_slug

    monkeypatch.setattr(publish_mod, "publish_to_hf", fake_hf)
    monkeypatch.setattr(publish_mod, "publish_to_kaggle", fake_kaggle)

    result = publish(
        tmp_path,
        hf_repo="me/serum",
        kaggle_slug="me/serum",
    )

    assert seen["hf"]["private"] is True
    assert seen["kaggle"]["public"] is False
    assert result.hf_url == "https://huggingface.co/datasets/me/serum"
    assert result.kaggle_ref == "me/serum"
    # The 501 workaround note and the Kaggle-visibility note are surfaced.
    joined = " ".join(result.notes)
    assert "501" in joined
    assert any("private" in n for n in result.notes)


def test_publish_public_flag_flips_private_and_public(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(
        publish_mod,
        "publish_to_hf",
        lambda folder, hf_repo, private=True: seen.setdefault("private", private)
        or "https://huggingface.co/datasets/" + hf_repo,
    )
    monkeypatch.setattr(
        publish_mod,
        "publish_to_kaggle",
        lambda folder, kaggle_slug, public=False: seen.setdefault("public", public)
        or kaggle_slug,
    )

    publish(tmp_path, hf_repo="me/x", kaggle_slug="me/x", private=False)

    assert seen["private"] is False
    assert seen["public"] is True


# ---------------------------------------- direct helpers: folder validation
def test_publish_to_hf_rejects_non_directory(tmp_path):
    """A path that is not a directory is a ValueError before any auth/upload."""
    pytest.importorskip("huggingface_hub")
    not_a_dir = tmp_path / "nope"
    with pytest.raises(ValueError):
        publish_mod.publish_to_hf(not_a_dir, "me/ds")


def test_publish_to_kaggle_requires_metadata(tmp_path):
    """A real folder with no dataset-metadata.json is a RuntimeError before auth."""
    pytest.importorskip("kaggle")
    folder = tmp_path / "ds"
    folder.mkdir()
    with pytest.raises(RuntimeError):
        publish_mod.publish_to_kaggle(folder, "me/ds")
