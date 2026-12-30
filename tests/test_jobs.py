"""The job commands, run for real through the CLI and the real SDK against a pretend server on this machine."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("adaption")

from adaption_kit.cli import main
from fake_adaption import GOOD_KEY, SRC


pytestmark = pytest.mark.usefixtures("workdir")


def saved(n):
    return json.loads(Path(f".adaption/jobs/{n}.json").read_text(encoding="utf-8"))


RUN = ["run", SRC, "--prompt", "q", "--completion", "a", "--max-credits", "50"]
TRAIN = ["train", SRC, "--max-credits", "50"]


# ---- paying once ---------------------------------------------------------
@pytest.mark.parametrize("command", [RUN, TRAIN])
def test_a_dead_line_during_launch_sends_it_once(server, capsys, command):
    api = server(drop_launches=1)
    assert main(command) == 3
    assert len(api.launches) == 1
    assert saved(1)["state"] == "unclear"
    assert "adaption-kit wait 1" in capsys.readouterr().out


def test_wait_recovers_an_unclear_run_with_the_same_key(server):
    api = server(drop_launches=1)
    main(RUN)
    assert main(["wait", "1"]) == 0
    assert len({r["key"] for r in api.launches}) == 1 and len(api.runs) == 1


def test_an_unclear_training_run_is_looked_up_never_sent_again(server):
    # The training key stops working once the run ends, so a resend could start and bill a second one.
    api = server(drop_launches=1)
    main(TRAIN)
    api.list_runs = True
    assert main(["wait", "1"]) == 0
    assert len(api.launches) == 1
    assert saved(1)["id"] in api.runs


def test_an_unclear_training_run_that_is_not_listed_is_not_relaunched(server, capsys):
    api = server(drop_launches=1)
    main(TRAIN)
    assert main(["wait", "1"]) == 3
    assert len(api.launches) == 1
    assert "not" in capsys.readouterr().out


def test_the_same_launch_twice_is_stopped_unless_again(server, capsys):
    api = server()
    assert main(RUN) == 0
    assert main(RUN) == 2
    assert "job 1" in capsys.readouterr().err
    assert len(api.launches) == 1
    assert main(RUN + ["--again"]) == 0
    assert len(api.runs) == 2


def test_pilot_then_full_run_both_launch(server):
    api = server()
    assert main(RUN + ["--pilot"]) == 0
    assert main(RUN) == 0
    assert len(api.runs) == 2 and len({r["key"] for r in api.launches}) == 2


def test_a_refused_launch_can_be_fixed_and_sent_again(server):
    api = server(launch_status=400)
    assert main(RUN) == 1
    assert saved(1)["state"] == "refused"
    api.launch_status = 0
    assert main(RUN) == 0


def test_a_server_error_on_launch_is_unclear_not_refused(server):
    api = server(launch_status=502)
    assert main(RUN) == 3
    assert len(api.launches) == 1 and saved(1)["state"] == "unclear"


# ---- the price -----------------------------------------------------------
@pytest.mark.parametrize("command", [RUN[:-2], TRAIN[:-2]])
def test_no_one_to_ask_and_no_limit_means_no_launch(server, capsys, command, monkeypatch):
    api = server()
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert main(command) == 2
    out = capsys.readouterr()
    assert ("12" if command[0] == "run" else "30") in out.out and "--max-credits" in out.err
    assert api.launches == []


@pytest.mark.parametrize("answer,launched", [("y", 1), ("yes", 1), ("", 0), ("n", 0), ("50", 0)])
def test_a_person_is_asked(server, monkeypatch, answer, launched):
    api = server()
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _="": answer)
    main(RUN[:-2])
    assert len(api.launches) == launched


def test_over_the_limit_does_not_launch(server, capsys):
    api = server(price=51)
    assert main(RUN) == 2
    assert api.launches == [] and "51" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["nan", "inf", "-1", "lots"])
def test_a_silly_limit_is_refused(server, bad):
    api = server()
    with pytest.raises(SystemExit):
        main(RUN[:-1] + [bad])
    assert api.launches == []


@pytest.mark.parametrize("price", [None, "free", float("nan"), -5, True])
def test_an_unknown_training_price_never_passes_a_limit(server, price):
    api = server(train_price=price)
    assert main(TRAIN) == 2
    assert api.launches == []


def test_zero_credits_is_not_called_free(server, capsys):
    server(train_price=0)
    assert main(TRAIN) == 0
    assert "not proof" in capsys.readouterr().out


def test_training_shows_usable_rows_before_the_launch(server, capsys):
    server(usable=400)
    main(TRAIN)
    assert "400 of 1000" in capsys.readouterr().out


# ---- following -----------------------------------------------------------
def test_job_is_on_disk_before_the_request_leaves(server, monkeypatch):
    api = server()
    seen = []
    old = api.launch
    api.launch = lambda *a: (seen.append(saved(1)["state"]), old(*a))
    main(RUN)
    assert seen == ["sending"]


def test_run_then_wait_the_next_day_without_an_id(server, capsys):
    server()
    main(RUN)
    capsys.readouterr()
    assert main(["jobs"]) == 0
    assert "adapt" in capsys.readouterr().out
    assert main(["wait"]) == 0            # no id typed: the newest job
    assert "25" in capsys.readouterr().out
    assert saved(1)["state"] == "succeeded"


@pytest.mark.parametrize("command,why", [(RUN, "matched no rows"), (TRAIN, "no usable rows")])
def test_a_failed_job_says_why_and_exits_1(server, capsys, command, why):
    server(run_status="failed")
    main(command)
    assert main(["wait", "1"]) == 1
    assert why in capsys.readouterr().err


def test_a_cancelled_training_run_is_not_a_success(server):
    server(run_status="cancelled")
    main(TRAIN)
    assert main(["wait", "1"]) == 1


def test_waiting_too_long_keeps_the_job(server, capsys):
    server(polls_until_done=10**6)
    main(TRAIN)
    assert main(["wait", "1", "--timeout", "0.05"]) == 3
    assert "still" in capsys.readouterr().out and saved(1)["state"] == "started"


def test_a_short_outage_while_waiting_is_not_a_failure(server):
    api = server()
    main(RUN)
    api.get_errors = 4
    assert main(["wait", "1"]) == 0


def test_win_rate_is_explained(server, capsys):
    server()
    main(TRAIN)
    main(["wait", "1"])
    out = capsys.readouterr().out
    assert "72%" in out and "not accuracy" in out


def test_wait_takes_an_id_from_the_dashboard(server):
    api = server()
    api.runs["22222222-2222-4222-8222-222222222222"] = "training"
    assert main(["wait", "22222222-2222-4222-8222-222222222222"]) == 0


# ---- files ---------------------------------------------------------------
def test_upload_run_wait_fetch(server, capsys):
    api = server()
    Path("d.csv").write_bytes(b"q,a\nhi,yo\n")
    assert main(["upload", "d.csv"]) == 0
    assert api.uploaded == b"q,a\nhi,yo\n"
    assert main(["run", "1", "--prompt", "q", "--completion", "a", "--max-credits", "50"]) == 0
    assert api.launches[0]["path"].split("/")[4] == SRC        # job number stood in for the ID
    assert main(["fetch", "2"]) == 1                            # not finished yet
    assert main(["wait"]) == 0
    assert main(["fetch"]) == 0
    assert Path("adapted-2.jsonl").read_text(encoding="utf-8").count("\n") == 1
    assert main(["fetch"]) == 1                                 # never writes over a file


def test_no_secret_on_disk_or_on_screen(server, capsys):
    server(drop_launches=1)
    Path("d.csv").write_bytes(b"q,a\nhi,yo\n")
    for argv in (["upload", "d.csv"], RUN, TRAIN, ["wait", "2"], ["jobs"]):
        main(argv)
    out = capsys.readouterr()
    text = out.out + out.err + "".join(p.read_text("utf-8") for p in Path(".adaption").rglob("*") if p.is_file())
    assert GOOD_KEY not in text and "secretsignature" not in text and str(Path.home()) not in text
    assert Path(".adaption/.gitignore").read_text().strip() == "*"


def test_a_wrong_key_is_one_readable_line(server, capsys, monkeypatch):
    server()
    monkeypatch.setenv("ADAPTION_API_KEY", "nope")
    assert main(RUN) == 1
    err = capsys.readouterr().err
    assert "key" in err.lower() and "Traceback" not in err and len(err.strip().splitlines()) == 1


def test_the_key_can_come_from_a_dotenv_file(server, monkeypatch):
    api = server()
    monkeypatch.delenv("ADAPTION_API_KEY")
    Path(".env").write_text(f"OTHER=x\nexport ADAPTION_API_KEY='{GOOD_KEY}'\n", encoding="utf-8")
    assert main(RUN) == 0 and len(api.launches) == 1


def test_only_an_answer_column_is_stopped_here(server, capsys):
    api = server()
    assert main(["run", SRC, "--completion", "a", "--max-credits", "50"]) == 2
    assert "prompt" in capsys.readouterr().err and api.requests == []


def test_a_broken_job_file_is_named_not_skipped(server, capsys):
    server()
    main(RUN)
    Path(".adaption/jobs/1.json").write_text("{", encoding="utf-8")
    assert main(["jobs"]) == 1
    assert "1.json" in capsys.readouterr().err
