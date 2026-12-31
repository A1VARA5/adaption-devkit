"""The pages must not tell people to do things that don't work."""
import re
import shlex
from pathlib import Path

from adaption_kit.cli import build_parser, main
from adaption_kit.preflight import _load_rows
from conftest import write_csv

REPO = Path(__file__).parent.parent
PAGES = [p for p in REPO.rglob("*.md") if not {".venv", "node_modules"} & set(p.parts)]


def test_every_command_in_the_docs_exists():
    found = 0
    for page in PAGES:
        for block in re.findall(r"```bash\n(.*?)```", page.read_text("utf-8"), re.S):
            for line in block.replace("\\\n", " ").splitlines():
                if line.startswith("adaption-kit "):
                    build_parser().parse_args(shlex.split(line, comments=True)[1:])
                    found += 1
    assert found > 20


def test_every_link_between_the_docs_works():
    for page in PAGES:
        for link in re.findall(r"\]\((?!https?:|#|mailto:)([^)#\s]+)", page.read_text("utf-8")):
            assert (page.parent / link).exists(), f"{page.name} links to {link}"


def test_the_examples_do_what_their_page_says(tmp_path, capsys):
    files = REPO / "examples"
    assert main(["lint", str(files / "sample.csv")]) == 0
    rows = [dict(r, prompt="Write a marketing text.") for r in _load_rows(files / "sample.csv")[1]]
    same = write_csv(tmp_path / "same.csv", list(rows[0]), rows)
    assert main(["lint", str(same)]) == 1
    capsys.readouterr()
    main(["verify", str(files / "maths.jsonl"), "--kind", "math", "--completion", "answer", "--gold", "right"])
    assert "verified      : 3" in capsys.readouterr().out
    main(["verify", str(files / "code.jsonl"), "--kind", "code", "--completion", "solution", "--tests", "tests"])
    assert "verified      : 1" in capsys.readouterr().out
