"""compare.py - what did the rewrite do to my rows? Reads a finished download, offline.

A finished file holds the old answer and the new one in the same row. This looks for the changes that spoil
training data and that code can see: a lost label, broken JSON, a dropped number, a link that came from nowhere.
It cannot see a wrong fact written in good words.
"""
from __future__ import annotations

import json
import re
import statistics
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .client import KitError
from .convert import check_name, save_rows
from .preflight import FAIL, PASS, WARN, LintReport, _cell_text, _check_test_file, _load_rows, is_filler, split_words

OLD_ANSWERS = ("original_completion", "completion", "response", "output", "answer")
OLD_PROMPTS = ("original_prompt", "prompt", "instruction", "question")
NEW_PROMPT, NEW_ANSWER = "enhanced_prompt", "enhanced_completion"
JOIN = "translation_join_id"

_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10), strict=True))
_WORDS = dict(zip("ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(10, 20),
                  strict=True)) | _TENS
_ONES = dict(zip("one two three four five six seven eight nine".split(), range(1, 10), strict=True))
_WORD = re.compile(rf"\b({'|'.join(_TENS)})[- ]({'|'.join(_ONES)})\b|\b({'|'.join(_WORDS)})\b", re.I)
_ONE = re.compile(rf"\b({'|'.join(_ONES)})\b", re.I)
_NUMBER = re.compile(r"(?<![^\s(\[{:=\"'])-?\d+(?:[.,]\d+)*|\d+(?:[.,]\d+)*")
_COUNTS = re.compile(r"\s?[^\W\d_]|\s?[%\u00b0]")  # "2 tablets", "5 mg", "7%". Not the "1." of a list
_LINK = re.compile(r"(?:https?://|www\.)[^\s)\]>\"'|]+|[\w.+-]+@[\w-]+\.[\w.-]*\w", re.I)
_REFUSAL = re.compile(r"(i'?m sorry,? but|sorry,? (but )?i (can't|cannot)|i (can't|cannot|can not|won't) (help|assist|provide|comply)|"
                      r"i'?m (unable|not able) to (help|assist|provide|comply)|as an ai\b)", re.I)
# What the AI wrote to itself while it compared drafts: "**Response 0** ...", "Response 1 is stronger", "Step 2 - Fuse"
_NOTES = re.compile(r"\*\*Responses? \d+\b|\bResponses? \d{1,2}(?:(?:,| and|,? &) \d{1,2})* (?:is|are|offers?|provides?|lacks?|has|have|excels?)\b|"
                    r"^#+ *Step \d+\W+(?:Compare|Fuse)\W*$", re.M)
_OPTIONS = re.compile(r"\bhere (?:are|is)\b[^.\n]{0,40}\b(?:options|versions|variations|alternatives)\b", re.I)
_OPTION = re.compile(r"^\W*(?:option|version|variation) (?:\d|[A-C])\b", re.I | re.M)
_NAME = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b")  # LedgerLoop
_BLANK = re.compile(r"\[(?:[^\]\n]{0,30} )?(?:name|company|address|phone number|link|date|time)\](?!\()", re.I)
_PROOF = re.compile(r"\b(?:trusted|used|loved) by (?:over |more than )?\d[\d,.]*[kKmM]?\+?|\bjoin (?:over |more than )?\d[\d,.]*[kKmM]?\+?|"
                    r"\b[1-5]\.\d ?/ ?5\b|\b\d[\d,.]*[kKmM]?\+? (?:happy |five.star )?(?:reviews|customers)\b", re.I)
_NOT = {"not", "no", "non", "never", "isn't", "isn\u2019t", "isn", "isnt"}


def _numbers(text: str) -> Dict[str, str]:
    """The numbers in a text, in any script, and how each was written. 1,200 and 1200 are the same, and so are 5.0
    and 5, and 1,5 and 1.5. A single digit only counts when a word or unit follows it."""
    text = "".join(str(unicodedata.digit(c, c)) if c.isdigit() else c for c in _LINK.sub(" ", text))
    text = re.sub(r"\b(?:minus|negative)\s+(?=\d)", "-", text.replace("\u2212", "-"), flags=re.I)
    found = {}
    for match in _NUMBER.finditer(text):
        number = match[0]
        if re.fullmatch(r"-?\d{1,3}([.,]\d{2,3})*[.,]\d{3}", number) and not number.lstrip("-").startswith("0"):
            plain = re.sub(r"[.,]", "", number)
        else:
            plain = number if len(re.findall(r"[.,]", number)) > 1 else number.replace(",", ".")  # 12.5.2024 is a date
        if re.fullmatch(r"-?\d+(\.\d+)?", plain):
            whole, _, part = plain.partition(".")
            whole, part = re.sub(r"^(-?)0+(?=\d)", r"\1", whole), part.rstrip("0")
            plain = whole + ("." + part if part else "")
        alone = match.start() == 0 or text[match.start() - 1] in " \n\t([\"'"  # not the 2 of m^2 or the 00 of 8:00
        if len(plain.lstrip("-")) >= 2 or alone and _COUNTS.match(text, match.end()):
            found[plain] = number
    return found


def _lost_numbers(old: str, new: str) -> str:
    kept = set(_numbers(new)) | {str(_ONES[m[1].lower()]) for m in _ONE.finditer(new)}
    kept |= {str(_WORDS[m[3].lower()] if m[3] else _TENS[m[1].lower()] + _ONES[m[2].lower()]) for m in _WORD.finditer(new)}

    def rounded(value: str) -> bool:  # 7.0711 written as 7.07 is rounding, not a loss
        try:
            return "." in value and any(len(k) < len(value) and len(k.strip("-0.")) >= 2
                                        and abs(float(k) - float(value)) <= 0.01 * abs(float(value)) for k in kept)
        except ValueError:
            return False

    lost = [shown for value, shown in _numbers(old).items() if value not in kept and not rounded(value)]
    return "lost " + ", ".join(lost[:5]) if lost else ""


def _new_proof(old: str, new: str) -> str:
    """A "trusted by 10,000+" or a "4.9/5" with a number that is nowhere in the old row."""
    had = set(re.findall(r"\d+", old.replace(",", "")))
    return next((f"new claim: {m[0]}" for m in _PROOF.finditer(new) if not set(re.findall(r"\d+", m[0].replace(",", ""))) <= had), "")


def _words(text: str) -> List[str]:
    return [w for w in split_words(text) if w[0].isalnum()]  # without the ** of markdown


def _links(text: str) -> set:
    return {re.sub(r"^(https?://)?(www\.)?", "", link.lower()).rstrip("./,;:*`") for link in _LINK.findall(text)}


def _json(text: str) -> Any:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, (dict, list)) else None


def _json_inside(text: str) -> Any:
    """The JSON in a longer text, such as a ```json block."""
    for opening, closing in sorted(("{}", "[]"), key=lambda pair: text.find(pair[0]) % (len(text) + 1)):  # first one first
        start, end = text.find(opening), text.rfind(closing)
        value = _json(text[start:end + 1]) if 0 <= start < end else None
        if value is not None:
            return value
    return None


def _new_json(text: str) -> Any:
    value = _json(text)
    return _json_inside(text) if value is None else value


def _leaves(value: Any, path: str = "") -> Dict[str, Any]:
    """Every single value in some JSON, under a path like result.label or tags[0]."""
    if isinstance(value, dict):
        return {p: v for k, x in value.items() for p, v in _leaves(x, f"{path}.{k}" if path else str(k)).items()}
    if isinstance(value, list):
        return {p: v for i, x in enumerate(value) for p, v in _leaves(x, f"{path}[{i}]").items()}
    return {path: value}


def _lists(value: Any, path: str = "") -> Dict[str, int]:
    """How long each list in some JSON is."""
    if isinstance(value, dict):
        return {p: n for k, x in value.items() for p, n in _lists(x, f"{path}.{k}" if path else str(k)).items()}
    if isinstance(value, list):
        inner = {p: n for i, x in enumerate(value) for p, n in _lists(x, f"{path}[{i}]").items()}
        return {path: len(value), **inner}
    return {}


def _labels(answers: List[str]) -> set:
    """The set of labels, if these answers are labels: short, few, and used again and again. A few long ones are fine."""
    short = [a.lower() for a in answers if len(a) <= 40 and len(_words(a)) <= 4]
    kinds = set(short)
    return kinds if len(short) >= max(10, 0.95 * len(answers)) and len(kinds) <= max(2, len(short) / 5) else set()


class _Said:
    """Finds which label a text says, for one set of labels."""

    def __init__(self, labels: set) -> None:
        words = {label: _words(label) for label in labels}
        shared = set.intersection(*(set(w) for w in words.values()))  # "Classification: safe" is about "safe"
        own = {label: [w for w in mine if w not in shared] for label, mine in words.items()}
        self.words, self.full = (own if all(own.values()) else words), words
        self.letters = all(len(label) == 1 and label.isalpha() for label in labels)

    def all(self, text: str) -> List[Tuple[int, str, bool]]:
        """Every label in the text: where, which, and whether a "not" stands before it."""
        if self.letters:  # "a case where option B fits" says B. Its "a" is only a word
            found = re.findall(r"(?:[Oo]ption|[Aa]nswer|[Cc]hoice|[Ll]etter|[Ll]abel)\W+(?:is\W+)?([A-Z])\b", text) \
                or re.findall(r"\b([A-Z])\b(?!['\u2019])(?! [a-z])", text)
            return [(i, x.lower(), False) for i, x in enumerate(found) if x.lower() in self.words]
        spoken = _words(text)
        hits: List[Tuple[int, int, str]] = []
        for names in (self.full, self.words):  # "Classification: safe" says more than a "safe" somewhere
            hits = hits or [(i, i + len(own), label) for label, own in names.items() if own
                            for i in range(len(spoken) - len(own) + 1) if spoken[i:i + len(own)] == own]
        hits = [h for h in hits if not any(o[0] <= h[0] and h[1] <= o[1] and o[1] - o[0] > h[1] - h[0] for o in hits)]
        return [(start, label, bool(_NOT & set(spoken[max(0, start - 2):start]))) for start, _, label in sorted(hits)]


def compare(path: "str | Path", completion: Optional[str] = None, prompt: Optional[str] = None,
            test: "Optional[str | Path]" = None, out: "Optional[str | Path]" = None) -> LintReport:
    """Compare the old and the new answer of every row. ``out`` gets the rows to read, with a ``why`` column."""
    path = Path(path)
    if out:
        check_name(Path(out))
    if out and Path(out).resolve() == path.resolve():
        raise KitError("--out is the input file. Choose another name.", code=2)
    if out and test and Path(out).resolve() == Path(test).resolve():
        raise KitError("--out is the test file. Choose another name.", code=2)
    _, rows, columns = _load_rows(path)
    if NEW_ANSWER not in columns:
        raise KitError(f"{path.name} has no '{NEW_ANSWER}' column, so it is not a finished Adaption download.", code=2)
    old = completion or next((c for c in OLD_ANSWERS if c in columns), None)
    asked = prompt or next((c for c in OLD_PROMPTS if c in columns), None)
    for name in (old, asked):
        if name and name not in columns:
            raise KitError(f"no '{name}' column. This file has: {', '.join(columns)}", code=2)
    if not old:
        raise KitError(f"which column holds the old answers? Use --completion NAME. This file has: {', '.join(columns)}",
                       code=2)

    report = LintReport(path=str(path), columns=columns, row_count=len(rows))
    pairs = [(i, _cell_text(r.get(old)), _cell_text(r.get(NEW_ANSWER)), r) for i, r in enumerate(rows)]
    if JOIN in columns:  # translated rows: the old answer is the one of the row they were made from
        source = {r.get(JOIN): _cell_text(r.get(old)) for r in rows if r.get("target_language") == "original"}
        pairs = [(i, source.get(r.get(JOIN), ""), b or a, r) for i, a, b, r in pairs
                 if r.get("target_language") != "original"]
    both = [p for p in pairs if p[1] and p[2]]
    why: Dict[int, List[str]] = {}

    def check(level: str, message: str, wrong: Callable[[str, str, Dict[str, Any]], Any], among: List[Any]) -> None:
        """Count the rows where ``wrong`` returns something, and remember it as the reason."""
        found = [(i, reason) for i, a, b, r in among if (reason := wrong(a, b, r))]
        for i, reason in found:
            why.setdefault(i, []).append(reason if isinstance(reason, str) else message)
        if found:
            first = found[0]
            detail = f": {first[1]}" if isinstance(first[1], str) else ""
            report.add(level, f"{len(found)} of {len(among)} {message}. First one: row {first[0] + 1}{detail}"[:300])

    report.add(PASS, f"compared '{old}' with '{NEW_ANSWER}' in {len(both)} of {len(pairs)} "
               + ("translated rows" if JOIN in columns else "rows"))
    check(FAIL, "rows came back with no answer", lambda a, b, r: not b, pairs)
    if not both:
        report.add(FAIL, "there is no row with an old and a new answer, so nothing was compared")
        return report

    ratio = statistics.median(len(b) / len(a) for _, a, b, _ in both)
    report.add(PASS, f"the new answer is {ratio:.1f} times as long as the old one (middle row)")

    # A translated row may say its label in the other language.
    local = [p for p in both if JOIN not in columns and _json(p[1]) is None]
    labels = _labels([a for _, a, _, _ in local])
    same = sum(a == b for _, a, b, _ in both)
    if same >= 0.5 * len(both) and not labels and JOIN not in columns:  # labels and codes should stay the same
        report.add(WARN, f"{same} of {len(both)} answers did not change at all")
    top, times = Counter(b for _, _, b, _ in both).most_common(1)[0]
    if not labels and times >= max(10, 0.5 * len(both)) and times > 2 * Counter(a for _, a, _, _ in both).most_common(1)[0][1]:
        report.add(FAIL, f"{times} of {len(both)} new answers are the same text: '{top[:60]}'")
    check(FAIL, "answers turned into filler", lambda a, b, r: is_filler(b) and not is_filler(a) and f"'{b[:20]}'", both)
    if labels:
        said = _Said(labels)
        labelled = [p for p in local if p[1].lower() in labels]

        def moved(a: str, b: str, r: Dict[str, Any]) -> str:
            if a.lower() == b.lower():
                return ""
            last = said.all(b.splitlines()[-1])
            found = last if last and len(_words(b.splitlines()[-1])) <= 4 else said.all(b)
            if not found and a.lower() in b.lower() and not _words(a):
                return ""  # a label without any letters, such as "+"
            if not found or found[0][1:] != (a.lower(), False):
                return f"'{a}' became '{b[:60]}'"
            return ""

        check(FAIL, "rows lost or changed their label", moved, labelled)
        check(WARN, "labels are now inside a longer text, so your own code may not read them",
              lambda a, b, r: not moved(a, b, r) and _words(b) != _words(a), labelled)

    structured = [p for p in both if _json(p[1]) is not None]

    def broken(a: str, b: str, r: Dict[str, Any]) -> Any:
        was, now = _json(a), _new_json(b)
        if now is None or type(was) is not type(now):
            return "the old answer was JSON and the new one is not"
        if isinstance(was, list) and len(now) < len(was):
            return f"a list of {len(was)} became {len(now)}"
        lost = set(was) - set(now) if isinstance(was, dict) else set()
        return f"JSON fields lost: {', '.join(sorted(lost))}" if lost else ""

    check(FAIL, "JSON answers are broken or lost fields", broken, structured)
    check(WARN, "JSON answers now have other text around them, so a program can't read them",
          lambda a, b, r: _json(b) is None and _json_inside(b) is not None, structured)

    values: Dict[str, List[Any]] = {}
    for _, a, _, _ in structured:
        for where, value in _leaves(_json(a)).items():
            values.setdefault(re.sub(r"\[\d+\]", "[]", where), []).append(value)
    fixed = {where for where, found in values.items() if all(isinstance(x, bool) for x in found)
             or _labels([str(x) for x in found if x not in (None, "") and not isinstance(x, float)])
             and (len({str(x) for x in found}) > 1 or isinstance(found[0], int))}  # a sentence that is always there is text

    def new_value(a: str, b: str, r: Dict[str, Any]) -> str:
        was, now = _leaves(_json(a)), _leaves(_new_json(b))
        changed = [k for k in was if re.sub(r"\[\d+\]", "[]", k) in fixed and k in now
                   and (now[k] != was[k] or type(now[k]) is not type(was[k]))]
        return f"{changed[0]}: {was[changed[0]]!r} became {str(now[changed[0]])[:60]!r}" if changed else ""

    def shorter(a: str, b: str, r: Dict[str, Any]) -> str:
        was, now = _lists(_json(a)), _lists(_new_json(b))
        less = [k for k in was if k and now.get(k, was[k]) < was[k]]
        return f"{less[0]} had {was[less[0]]} items and now {now[less[0]]}" if less else ""

    check(FAIL, "JSON answers changed a field that has fixed values", new_value, structured)
    check(WARN, "JSON answers have a shorter list inside", shorter, structured)

    def row_text(a: str, r: Dict[str, Any]) -> str:
        return " ".join([a, *(_cell_text(v) for k, v in r.items() if k != NEW_ANSWER)])

    check(WARN, "answers shrank to less than a tenth, so they may be cut off",
          lambda a, b, r: len(a) >= 200 and len(b) < 0.1 * len(a), both)
    check(WARN, "answers lost a number",
          lambda a, b, r: _lost_numbers(a, b), both)
    check(WARN, "answers have a link or email that is nowhere else in the row, so check that it is real",
          lambda a, b, r: (new := _links(b) - _links(row_text(a, r))) and "new " + ", ".join(sorted(new)[:3]), both)
    check(WARN, "answers turned into a refusal",
          lambda a, b, r: _REFUSAL.search(b[:200].replace("\u2019", "'")) and not _REFUSAL.search(
              a[:200].replace("\u2019", "'")) and "now refuses", both)

    check(FAIL, "answers have the AI's own notes about its drafts in them",
          lambda a, b, r: (m := _NOTES.search(b)) and not _NOTES.search(a) and f"notes: {m[0].strip()[:40]}", both)
    check(WARN, "answers became several versions to choose from",
          lambda a, b, r: (_OPTIONS.search(b[:400]) or len(_OPTION.findall(b)) > 1) and not _OPTION.search(a)
          and not re.search(r"option|version|variation|alternative|ideas", row_text(a, r), re.I), both)
    check(WARN, "answers grew to more than ten times the length",
          lambda a, b, r: len(a) >= 100 and len(b) > 10 * len(a) and f"{len(b) / len(a):.0f} times as long", both)
    check(WARN, "answers lost a name",
          lambda a, b, r: (gone := [n for n in _NAME.findall(a) if n.lower() not in b.lower()]) and f"lost the name {gone[0]}",
          [p for p in both if JOIN not in columns])
    check(WARN, "answers have a blank to fill in",
          lambda a, b, r: (m := _BLANK.search(b)) and not _BLANK.search(row_text(a, r)) and f"blank: {m[0]}", both)
    check(WARN, "answers have a claim that is nowhere else in the row, so check that it is true",
          lambda a, b, r: _new_proof(row_text(a, r), b), both)

    if test:
        texts = [_cell_text(r.get(NEW_PROMPT)).removesuffix("None") or _cell_text(r.get(asked or "")) for r in rows]
        _check_test_file(report, [t for t in texts if t], asked or "prompt", Path(test))
    if out:
        marked = [{"row": i + 1, "why": "; ".join(reasons), **rows[i]} for i, reasons in sorted(why.items())]
        save_rows(Path(out), marked, ["row", "why", *columns])
    report.add(PASS, f"{len(why)} of {len(rows)} rows are worth reading" + (f", saved in {out}" if out else
                                                                              ". Add --out FILE to get them"))
    return report
