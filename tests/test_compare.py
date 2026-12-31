"""What a rewrite broke, each next to a change that is fine."""
import csv

import pytest

from adaption_kit.cli import main
from adaption_kit.client import KitError
from adaption_kit.compare import _numbers, compare
from adaption_kit.preflight import FAIL, PASS, WARN
from conftest import write_jsonl


def run(tmp_path, pairs, **extra):
    data = [dict({"original_prompt": f"q {i}", "original_completion": a, "enhanced_completion": b}, **extra)
            for i, (a, b) in enumerate(pairs)]
    r = compare(write_jsonl(tmp_path / "x.jsonl", data))
    return r.status, " | ".join(f"{level} {message}" for level, message in r.checks)


@pytest.mark.parametrize("old,new,status,words", [
    ("It costs $1,200.", "The price is $1200.", PASS, ""),
    ("It costs $1,200.", "The price is $1300.", WARN, "lost 1,200"),
    ("It is 7.0711 mg", "It is about 7.07 mg", PASS, ""),
    ("Rinse for 15 minutes, at 45 degrees", "Rinse for fifteen minutes, at forty-five degrees", PASS, ""),
    ("Cool it for 20 minutes", "Cool it for ten minutes", WARN, "lost 20"),
    ("Fill it to the 75% mark.", "Leave space at the top.", WARN, "lost 75"),
    ("Call 116 now", "अभी ११६ पर कॉल करें", PASS, ""),
    ("Wait 3 days", "Wait three days", PASS, ""),
    ('{"a": 1, "b": 2}', '{"b": 2, "a": 1}', PASS, ""),
    ('{"a": 1, "b": 2}', '{"a": 1}', FAIL, "fields lost: b"),
    ('{"a": 1}', '```json\n{"a": 1}\n```', WARN, "other text around"),
    ('{"a": 1}', "a is one", FAIL, "the new one is not"),
    ("See our site", "See https://made-up.example/help", WARN, "new made-up.example/help"),
    ("See www.gov.uk/tax.", "See https://www.gov.uk/tax", PASS, ""),
    ("Do this", "I'm sorry, but I can't help with that.", WARN, "refus"),
    ("Do this", "", FAIL, "no answer"),
])
def test_one_change(tmp_path, old, new, status, words):
    got = run(tmp_path, [(old, new), ("fine", "just fine")])
    assert got[0] == status and words in got[1], got


def test_labels(tmp_path):
    base = [("scam", "scam"), ("safe", "Safe.")] * 10
    assert run(tmp_path, base)[0] == PASS
    status, text = run(tmp_path, [*base, ("scam", "This looks safe to me")])
    assert status == FAIL and "1 of 21 rows lost or changed their label" in text
    status, text = run(tmp_path, [*base, ("scam", "This is a scam because of the link")])
    assert status == WARN and "inside a longer text" in text
    prefixed = [("Classification: Legitimate.", "Legitimate. It is a news site, not phishing."),
                ("Classification: Phishing.", "**Classification:** Phishing")] * 10
    assert run(tmp_path, prefixed)[0] == WARN
    status, text = run(tmp_path, [*prefixed, ("Classification: Legitimate.", "Phishing. The site only looks legitimate.")])
    assert status == FAIL and "1 of 21" in text
    ends = ("Classification: Legitimate.", "It has no signs of phishing.\n\n**Final classification:** Legitimate")
    assert run(tmp_path, [*prefixed, ends])[0] == WARN


def test_a_fixed_json_field(tmp_path):
    base = [('{"kind": "%s", "text": "a"}' % k, '{"kind": "%s", "text": "longer"}' % k) for k in ("must", "nice")] * 10
    assert run(tmp_path, base)[0] == PASS
    status, text = run(tmp_path, [*base, ('{"kind": "must", "text": "a"}', '{"kind": "Shift Rule", "text": "a"}')])
    assert status == FAIL and "kind: 'must' became 'Shift Rule'" in text


def test_translated_rows_are_compared_with_their_source(tmp_path):
    def row(language, answer, key):
        return {"original_prompt": "q", "original_completion": answer, "enhanced_prompt": "", "enhanced_completion": "",
                "target_language": language, "translation_join_id": key}

    good = [row("original", "Pay 280 rupees", "a"), row("Hindi", "२८० रुपये दें", "a")]
    assert compare(write_jsonl(tmp_path / "a.jsonl", good)).status == PASS
    bad = [*good, row("original", "Pay 500 rupees", "b"), row("Hindi", "रुपये दें", "b")]
    assert "lost 500" in str(compare(write_jsonl(tmp_path / "b.jsonl", bad)).checks)


def test_short_answers_are_not_labels(tmp_path):
    assert run(tmp_path, [(f"Town{i}", f"It is a place, number {i}") for i in range(30)])[0] == PASS


def test_numbers():
    assert _numbers("1,200 and 1.200 and 1200") == {"1200": "1200"}
    assert {"10", "2024"} <= set(_numbers("5 days, 10.0 km, 12.50, 2024-07-01"))
    assert not _numbers("https://x.test/12345") and "2.5" in _numbers("2.50") and "1.25" in _numbers("1,25")


def test_unchanged_rows_are_said(tmp_path):
    status, text = run(tmp_path, [("same", "same")] * 4)
    assert status == WARN and "4 of 4 answers did not change" in text


def test_other_columns_and_out(tmp_path, capsys):
    p = write_jsonl(tmp_path / "x.jsonl", [{"mine": "pay 50 now", "enhanced_completion": "pay now"},
                                          {"mine": "ok", "enhanced_completion": "okay"}])
    with pytest.raises(KitError, match="--completion"):
        compare(p)
    assert main(["compare", str(p), "--completion", "mine", "--out", str(tmp_path / "bad.csv")]) == 0
    rows = list(csv.DictReader((tmp_path / "bad.csv").open(encoding="utf-8-sig")))
    assert [(r["row"], r["why"]) for r in rows] == [("1", "lost 50")]
    assert main(["compare", str(p), "--completion", "mine", "--out", str(p)]) == 2


def test_the_new_prompts_are_checked_against_the_test(tmp_path):
    q = "where can I repair an old red bike near the station on a rainy sunday?"
    a = write_jsonl(tmp_path / "a.jsonl", [{"prompt": "bike?", "completion": "x", "enhanced_prompt": "Tell me " + q,
                                           "enhanced_completion": "y"}])
    t = write_jsonl(tmp_path / "t.jsonl", [{"prompt": q}])
    assert compare(a).status == PASS and compare(a, test=t).status == FAIL


def test_not_a_download(tmp_path, capsys):
    assert main(["compare", str(write_jsonl(tmp_path / "a.jsonl", [{"prompt": "a", "completion": "b"}]))]) == 2
    assert "enhanced_completion" in capsys.readouterr().err


POST = "Your invoices, done before lunch. LedgerLoop sorts every payment overnight, so you open the app to a clean page."
NOTES = "### Step 1 — Compare\n\n- **Response 0** is one short line.\n- **Responses 1 and 2** are full pages.\n\n### Step 2 — Fuse\n\n"


# The first real paid run gave rows like these, and compare said PASS to all of them.
@pytest.mark.parametrize("old,new,status,words", [
    (POST, NOTES + POST, FAIL, "notes"),
    (POST, "**Response 1** is stronger than **Response 2**, so I start there.\n\n" + POST, FAIL, "notes"),
    ("Do it in two steps.", "### Step 1: Compare the prices\nLook at both.\n\n### Step 2: Pay", PASS, ""),
    ("The server sent an error.", "Response 404 means the page is gone. Response 500 means the server broke.", PASS, ""),
    (POST, "Here are three options, depending on your tone.\n\n### Option 1: Warm\nLedgerLoop", WARN, "several versions"),
    (POST, "### Option 1: Warm\nLedgerLoop a\n\n### Option 2: Short\nLedgerLoop b", WARN, "several versions"),
    ("Pay by card or cash.", "You have two options for paying: card or cash.", PASS, ""),
    ("Option 1: walk. Option 2: bus.", "Option 1: walk there.\nOption 2: take the bus.", PASS, ""),
    (POST, POST.replace("LedgerLoop", "Our app"), WARN, "lost the name LedgerLoop"),
    (POST, POST.replace("LedgerLoop", "Ledgerloop"), PASS, ""),
    ("Your refill is ready.", "Hi [Patient Name], your refill is ready.", WARN, "[Patient Name]"),
    ("Hi [Name], it is ready.", "Hello [Name], it is ready now.", PASS, ""),
    ("Read the guide.", "Read [the guide](guide.md) and use items[0].", PASS, ""),
    ("Invoices made easy.", "Invoices made easy. Trusted by 10,000+ creatives.", WARN, "Trusted by 10,000+"),
    ("Invoices made easy.", "Invoices made easy. Rated 4.9/5.", WARN, "4.9/5"),
    ("Trusted by 10,000 people.", "Trusted by 10,000+ people.", PASS, ""),
    ("The town is small.", "The town is small. About 10,000 people live there.", PASS, ""),
])
def test_what_the_first_paid_run_did(tmp_path, old, new, status, words):
    got = run(tmp_path, [(old, new), ("fine", "just fine")])
    assert got[0] == status and words in got[1], got


def test_options_are_fine_when_the_prompt_asks_for_them(tmp_path):
    new = "Here are three options.\n\nOption 1: a\n\nOption 2: b"
    assert run(tmp_path, [(POST.replace("LedgerLoop", "It"), new)] * 2, original_prompt="Give me three options")[0] == PASS


def test_answers_that_grew_a_lot(tmp_path):
    old, new = "One plain sentence about bread that proofs all night in the shop. " * 2, "More words about bread. "
    status, text = run(tmp_path, [(old, new * 70)] * 3)
    assert status == WARN and "times as long" in text and "3 of 3 rows are worth reading" in text
    assert run(tmp_path, [(old, new * 15)] * 3)[0] == PASS
    assert run(tmp_path, [("42", "First add 40 and 2. " * 20 + "42")] * 3)[0] == PASS  # reasoning before a short answer
