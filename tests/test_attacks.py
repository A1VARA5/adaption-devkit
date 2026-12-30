"""Ways the job commands were once made to pay twice, lose a run, leak a key or hide a broken file."""
from __future__ import annotations

import gzip
import io
import json
import tarfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("adaption")

from adaption_kit import client as client_module
from adaption_kit import jobs
from adaption_kit.cli import main
from fake_adaption import GOOD_KEY
from test_jobs import RUN, TRAIN, saved

pytestmark = pytest.mark.usefixtures("workdir")


def tar_bytes(*names: str, mode: str = "w") -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode=mode) as tar:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = 600
            tar.addfile(info, io.BytesIO(name[:1].encode() * 600))
    return out.getvalue()


# ---- paying twice --------------------------------------------------------
@pytest.mark.parametrize("status", [401, 402, 403, 429, 400])
def test_a_refused_lookup_does_not_mean_the_first_launch_was_refused(server, status, capsys):
    api = server(drop_launches=1)
    main(RUN)
    api.launch_status = status
    assert main(["wait", "1"]) == 3
    assert saved(1)["state"] == "unclear"
    api.launch_status = 0
    assert main(RUN) == 2 and len(api.runs) == 1


def test_a_wrong_clock_never_says_it_never_started(server, capsys, monkeypatch):
    api = server(drop_launches=1)
    main(TRAIN)
    api.list_runs, api.created = True, (datetime.now(timezone.utc) - timedelta(minutes=12)).isoformat()
    monkeypatch.setattr(jobs, "LISTING_DELAY", timedelta(0))
    assert main(["wait", "1"]) == 3
    assert next(iter(api.runs)) in capsys.readouterr().err
    assert saved(1)["state"] == "unclear" and main(TRAIN) == 2 and len(api.runs) == 1


def test_model_names_are_compared_without_case(server):
    api = server(drop_launches=1)
    main(TRAIN + ["--model", "qwen/qwen3.5-4b"])
    api.list_runs = True
    assert main(["wait", "1"]) == 0 and saved(1)["id"] in api.runs


def test_a_run_with_other_settings_is_not_taken_for_ours(server, capsys):
    api = server(launch_status=503)
    main(TRAIN + ["--iterations", "5"])
    other = "33333333-3333-4333-8333-333333333333"
    api.extra_runs = [dict(api.run(other, "succeeded"), created_at=datetime.now(timezone.utc).isoformat())]
    api.runs[other] = "training"
    assert main(["wait", "1"]) == 3 and saved(1)["state"] == "unclear"
    assert other in capsys.readouterr().err
    assert main(["wait", "1", "--id", other]) == 0 and saved(1)["id"] == other   # the person decides


def test_nothing_listed_after_a_while_can_be_started_again(server, monkeypatch):
    api = server(launch_status=503)
    main(TRAIN)
    monkeypatch.setattr(jobs, "LISTING_DELAY", timedelta(0))
    assert main(["wait", "1"]) == 1 and saved(1)["state"] == "refused"
    api.launch_status = 0
    assert main(TRAIN) == 0 and len(api.runs) == 1


@pytest.mark.parametrize("command", [RUN[:-2], TRAIN[:-2]])
def test_a_second_window_that_started_it_first_wins(server, monkeypatch, command):
    api = server()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)

    def other_window(_: str = "") -> str:
        assert main([*command, "--max-credits", "50"]) == 0
        return "y"

    monkeypatch.setattr("builtins.input", other_window)
    assert main(command) == 2 and len(api.runs) == 1


def test_two_at_the_same_moment_start_one(server):
    api = server()
    codes = []
    both = [threading.Thread(target=lambda: codes.append(main(RUN))) for _ in range(4)]
    [t.start() for t in both]
    [t.join() for t in both]
    assert sorted(codes) == [0, 2, 2, 2] and len(api.launches) == 1


def test_an_id_in_capitals_is_the_same_dataset(server):
    api = server()
    source = "aaaaaaaa-1111-4111-8111-111111111111"
    first = ["run", source, *RUN[2:]]
    assert main(first) == 0 and main([first[0], source.upper(), *first[2:]]) == 2
    assert len(api.launches) == 1


@pytest.mark.parametrize("command", [RUN, TRAIN])
def test_an_unreadable_launch_answer_warns_not_to_start_again(server, capsys, command):
    api = server()
    api.launch_body = b'{"id": "'
    assert main(command) == 3
    assert "Do NOT start it again" in capsys.readouterr().out and saved(1)["state"] == "unclear"


@pytest.mark.parametrize("extra", [["--max-rows", "0"], ["--pilot", "--max-rows", "5000"]])
def test_a_row_limit_is_a_limit(server, extra):
    api = server()
    assert main(RUN + extra) == 2 and api.launches == []


# ---- the right file, whole -----------------------------------------------
def test_the_pilot_is_not_replaced_by_the_full_run_in_silence(server, capsys):
    api = server()
    api.in_place = True
    main(RUN + ["--pilot"])
    main(["wait"])
    capsys.readouterr()
    assert main(RUN) == 0
    assert "fetch 1" in capsys.readouterr().out     # said before paying
    main(["wait"])
    assert main(["fetch", "1"]) == 1 and "job 2" in capsys.readouterr().err
    assert main(["fetch", "2"]) == 0


@pytest.mark.parametrize("body", [b"", b'{"a": 1}\n{"a": ', b"<!DOCTYPE html><html>busy</html>", b"\n\n"])
def test_broken_rows_are_not_saved(server, capsys, body):
    api = server()
    main(RUN)
    main(["wait"])
    api.rows = body
    assert main(["fetch"]) == 1
    assert not list(Path(".").glob("adapted-*")) and "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("body", [b"", b"a,b\n", b"a,b\n1,2\n3", b"<html>busy</html>"])
def test_broken_csv_is_not_saved(server, body):
    api = server()
    main(RUN)
    main(["wait"])
    api.rows = body
    assert main(["fetch", "--out", "o.csv"]) == 1 and not Path("o.csv").exists()


def bad_models():
    good = tar_bytes("a", "b", "c")
    packed = bytearray(gzip.compress(good, mtime=0))
    packed[-6] ^= 0xFF  # the checksum no longer fits
    return {"empty": b"", "junk": b"hello!", "cut between files": good[:1536 * 1], "no files": tar_bytes(),
            "gzip cut": gzip.compress(good[:3072]), "checksum": bytes(packed)}


@pytest.mark.parametrize("name", list(bad_models()))
def test_a_broken_model_is_an_error(server, capsys, name):
    api = server()
    main(TRAIN)
    main(["wait"])
    api.model = bad_models()[name]
    assert main(["fetch"]) == 1
    assert "Traceback" not in capsys.readouterr().err and not Path("model-1").exists()


def test_a_good_model_unpacks_also_without_a_suffix(server):
    server()
    main(TRAIN)
    main(["wait"])
    assert main(["fetch"]) == 0 and Path("model-1/adapter.bin").read_bytes() == b"weights"
    assert main(["fetch", "--out", "mine"]) == 0 and Path("mine-files/adapter.bin").exists()


@pytest.mark.parametrize("name", ["C:train.py", "../train.py", "/train.py", "..\\train.py", "x:stream"])
def test_unpacking_never_leaves_its_folder(tmp_path, name):
    Path("train.py").write_text("mine")
    Path("m.tar").write_bytes(tar_bytes("ok", name))
    try:
        jobs.unpack(Path("m.tar"), Path("m"))
    except client_module.KitError:
        pass
    assert Path("train.py").read_text() == "mine"
    assert {p.name for p in tmp_path.iterdir()} <= {"train.py", "m.tar", "m"}


# ---- the key -------------------------------------------------------------
def test_an_empty_key_line_does_not_take_the_next_secret(monkeypatch):
    monkeypatch.delenv("ADAPTION_API_KEY")
    Path(".env").write_text("ADAPTION_API_KEY=\nOTHER_SECRET=hunter2\n")
    assert client_module.api_key() is None
    Path(".env").write_text("ADAPTION_API_KEY=pt_x # my key\nOTHER_SECRET=hunter2\n")
    assert client_module.api_key() == "pt_x"


@pytest.mark.parametrize("command", [RUN, TRAIN, ["wait", "1"]])
def test_a_key_with_a_line_break_is_never_shown(server, monkeypatch, capsys, command):
    server()
    monkeypatch.setenv("ADAPTION_API_KEY", "pt_SECRET\nVALUE")
    assert main(command) != 0
    out = capsys.readouterr()
    assert "SECRET" not in out.out + out.err and "VALUE" not in out.out + out.err


def test_text_from_the_server_is_cleaned(server, capsys):
    api = server(run_status="failed")
    api.why = f"bad {GOOD_KEY} see https://x.test/f?sig=abc"
    main(TRAIN)
    main(["wait"])
    api.mcp_error = api.why
    main(TRAIN + ["--again"])
    err = capsys.readouterr().err
    assert GOOD_KEY not in err and "sig=abc" not in err and "bad" in err


# ---- plain errors --------------------------------------------------------
def test_no_input_is_not_a_traceback(server, monkeypatch, capsys):
    api = server()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _="": (_ for _ in ()).throw(EOFError()))
    assert main(RUN[:-2]) == 2 and api.launches == []


@pytest.mark.parametrize("command", [RUN, TRAIN])
def test_no_network_is_one_line(monkeypatch, capsys, command):
    monkeypatch.setenv("ADAPTION_BASE_URL", "http://127.0.0.1:9")
    assert main(command) == 1
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_a_blocked_job_folder_is_one_line(server, capsys):
    api = server()
    Path(".adaption").write_text("in the way")
    assert main(RUN) == 1 and api.launches == []
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_a_failed_score_is_not_called_late(server, capsys):
    api = server()
    api.evaluation = "failed"
    main(RUN)
    assert main(["wait"]) == 0
    assert "failed" in capsys.readouterr().out


def test_a_busy_job_file_is_tried_again(server, monkeypatch):
    server()
    real, tries = jobs.os.replace, []

    def busy(a, b):
        tries.append(a)
        if len(tries) < 3:
            raise PermissionError("in use")
        real(a, b)

    monkeypatch.setattr(jobs.os, "replace", busy)
    assert main(RUN) == 0 and json.loads(Path(".adaption/jobs/1.json").read_text())["state"] == "started"
