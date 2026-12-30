"""Tests for adaption_kit.cli - the argparse router.

The parser is exercised for every subcommand, and ``main`` is dispatched for the
offline commands (doctor, lint). The SDK-backed commands (estimate, run) are
forced down their SdkNotInstalled path by monkeypatching run._client, so no real
``adaption`` SDK and no network are needed even when the SDK happens to be
installed in the environment.
"""

from __future__ import annotations

import pytest

from conftest import write_csv

from adaption_kit import jobs
from adaption_kit import run as run_mod
from adaption_kit.cli import build_parser, main


# ------------------------------------------------------------------- build_parser
@pytest.mark.parametrize(
    "argv, expected_command",
    [
        (["doctor"], "doctor"),
        (["suggest", "data.csv"], "suggest"),
        (["lint", "data.csv"], "lint"),
        (["verify", "data.jsonl", "--kind", "math"], "verify"),
        (["decontaminate", "train.csv", "--against", "bench.csv"], "decontaminate"),
        (["convert", "in.csv", "out.jsonl"], "convert"),
        (["estimate", "ds_1"], "estimate"),
        (["run", "ds_1"], "run"),
        (["publish", "some_folder"], "publish"),
        (["card", "dataset", "--title", "T", "--license", "mit"], "card"),
        (["cover", "out.png"], "cover"),
    ],
)
def test_build_parser_accepts_each_subcommand(argv, expected_command):
    parser = build_parser()
    args = parser.parse_args(argv)
    assert args.command == expected_command
    # Every subcommand wires a dispatch function.
    assert callable(args.func)


def test_missing_subcommand_exits_2():
    """Subcommands are required; no command is an argparse error (exit 2)."""
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_missing_required_arg_exits_2():
    """verify without --kind is an argparse error (exit 2)."""
    with pytest.raises(SystemExit) as excinfo:
        main(["verify", "data.jsonl"])
    assert excinfo.value.code == 2


# --------------------------------------------------------------------- dispatch
def test_main_doctor_returns_zero(capsys):
    rc = main(["doctor"])
    assert rc == 0
    # The banner and the doctor summary are printed.
    out = capsys.readouterr().out
    assert "adaption-kit" in out


def test_main_lint_clean_csv_returns_zero(tmp_path, capsys):
    src = write_csv(
        tmp_path / "clean.csv",
        ["prompt", "completion"],
        [
            {"prompt": "Serum?", "completion": "Our SPF 50 serum absorbs in seconds."},
            {"prompt": "Mascara?", "completion": "This mascara lifts and separates every lash."},
            {"prompt": "Lipstick?", "completion": "A matte lipstick that lasts through dinner."},
        ],
    )

    rc = main(["lint", str(src), "--prompt", "prompt", "--completion", "completion"])

    assert rc == 0
    out = capsys.readouterr().out
    assert "PASS" in out


def test_main_lint_collapse_trap_returns_one(tmp_path):
    """A constant prompt collapses under dedup -> preflight FAIL -> exit 1."""
    same = "Write a product description."
    src = write_csv(
        tmp_path / "templated.csv",
        ["prompt", "product"],
        [
            {"prompt": same, "product": "serum"},
            {"prompt": same, "product": "mascara"},
            {"prompt": same, "product": "lipstick"},
        ],
    )

    rc = main(["lint", str(src), "--prompt", "prompt"])

    assert rc == 1


# ------------------------------------------------------ SDK-backed graceful fail
def test_estimate_without_sdk_exits_2(monkeypatch, capsys):
    """When the SDK client cannot be built, estimate exits 2 (not a crash)."""

    def _boom():
        raise run_mod.SdkNotInstalled("the 'adaption' SDK is not installed")

    monkeypatch.setattr(run_mod, "_client", _boom)

    rc = main(["estimate", "ds_1", "--prompt", "instruction"])

    assert rc == 2
    err = capsys.readouterr().err
    assert "adaption" in err


def test_run_without_sdk_exits_2(monkeypatch):
    def _boom():
        raise run_mod.SdkNotInstalled("the 'adaption' SDK is not installed")

    monkeypatch.setattr(jobs, "make_client", _boom)

    rc = main(["run", "ds_1", "--prompt", "instruction"])

    assert rc == 2


def test_estimate_bad_mapping_exits_2(monkeypatch):
    """A mapping ValueError (no anchor) is caught and exits 2, with a fake client
    so we never reach the real SDK."""
    from types import SimpleNamespace

    class _Datasets:
        def run(self, *a, **k):  # pragma: no cover - should never be called
            raise AssertionError("run must not be called when mapping is invalid")

    # No prompt/completion/chat -> _build_column_mapping raises ValueError.
    monkeypatch.setattr(
        run_mod, "_client", lambda: SimpleNamespace(datasets=_Datasets())
    )

    rc = main(["estimate", "ds_1"])

    assert rc == 2
