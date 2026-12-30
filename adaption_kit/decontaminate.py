"""decontaminate.py - drop training rows that overlap a benchmark test set.

If a row in your training data also appears (verbatim or near verbatim) in the
held-out test set the platform scores you against, your reported
``improvement_percent`` is inflated and will not survive a second look. This
module flags and removes any training row whose anchor text shares an n-gram with
any benchmark prompt, the standard 8-to-13-gram overlap check used by the data
quality literature.

You supply the benchmark file(s) yourself (e.g. a public GSM8K / MBPP / HumanEval
split, or your own held-out slice). Pure standard library; reads .csv, .jsonl, and
.json with utf-8-sig like the rest of the kit.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .convert import check_name, save_rows
from .preflight import _cell_text, _load_rows, shared_limit, split_words

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
_RANK = {PASS: 0, WARN: 1, FAIL: 2}

DEFAULT_N = 13
SHORTEST = 5

def ngrams(text: str, n: int = DEFAULT_N) -> set:
    toks = split_words(text)
    if len(toks) < n:
        # short texts: use the whole thing as a single shingle so exact short
        # duplicates are still caught.
        return {" ".join(toks)} if toks else set()
    return {" ".join(toks[i : i + n]) for i in range(0, len(toks) - n + 1)}


class Decontaminator:
    """Holds the benchmark n-gram set; flags any text that shares one.

    A benchmark text shorter than ``n`` words is matched at its own length, down to 5 words. Below that it
    only counts when a whole training row equals it.
    """

    def __init__(self, n: int = DEFAULT_N) -> None:
        self.n = n
        self.bench: Counter = Counter()  # phrase -> how many benchmark rows have it
        self.whole: set = set()
        self.sizes: set = set()
        self.common: set = set()

    def _phrases(self, text: str, sizes: Iterable[int]) -> set:
        words = split_words(text)
        return {" ".join(words[i : i + k]) for k in sizes for i in range(len(words) - k + 1)}

    def add_text(self, text: str) -> None:
        words = split_words(text)
        if not words:
            return
        if " ".join(words) in self.whole:  # the same question twice is not two questions
            return
        self.whole.add(" ".join(words))
        size = min(self.n, len(words))
        if size >= min(SHORTEST, self.n):  # a shorter text only counts as a whole: "hi" is in every row
            self.sizes.add(size)
            self.bench.update(self._phrases(text, [size]))

    def ignore_shared_instructions(self, training: Sequence[str]) -> int:
        """Stop counting phrases that sit in many training rows and in more than one benchmark row: that is an
        instruction, not a leaked question. Exact copies are still caught, because they are compared as a whole."""
        texts = set(training)
        seen: Counter = Counter()
        for text in texts:
            seen.update(p for p in self._phrases(text, self.sizes) if p in self.bench)
        self.common = {p for p, c in self.bench.items() if c >= 2 and seen[p] >= shared_limit(len(texts))}
        return len(self.common)

    def is_contaminated(self, text: str) -> bool:
        words = split_words(text)
        if " ".join(words) in self.whole:
            return True
        found = [(i, i + k, " ".join(words[i:i + k])) for k in self.sizes for i in range(len(words) - k + 1)]
        found = [hit for hit in found if hit[2] in self.bench]
        shared = {i for start, end, phrase in found if phrase in self.common for i in range(start, end)}
        # The end of an instruction plus the first word of the text is not a leak either.
        return any(phrase not in self.common and len(set(range(start, end)) - shared) >= min(SHORTEST, end - start)
                   for start, end, phrase in found)


@dataclass
class DecontamReport:
    path: str
    status: str = PASS
    row_count: int = 0
    benchmark_rows: int = 0
    column: str = ""
    n: int = DEFAULT_N
    contaminated: int = 0
    kept: int = 0
    out_path: str = ""
    checks: List = field(default_factory=list)

    def add(self, level: str, message: str) -> None:
        self.checks.append((level, message))
        if _RANK[level] > _RANK[self.status]:
            self.status = level

    def summary(self) -> str:
        lines = [
            "adaption-kit decontamination report",
            "=" * 60,
            "file            : " + self.path,
            "anchor column   : " + (self.column or "(unresolved)"),
            "n-gram size     : " + str(self.n),
            "training rows   : " + str(self.row_count),
            "benchmark rows  : " + str(self.benchmark_rows),
            "contaminated    : " + str(self.contaminated),
            "kept            : " + str(self.kept),
        ]
        if self.out_path:
            lines.append("cleaned file    : " + self.out_path)
        lines.append("")
        lines.append("checks:")
        for level, msg in self.checks:
            lines.append("  [" + level + "] " + msg)
        lines.append("")
        lines.append("RESULT: " + self.status)
        return "\n".join(lines)


def _resolve_column(columns: Sequence[str], requested: Optional[str],
                    fallbacks: Sequence[str]) -> Optional[str]:
    if requested:
        return requested if requested in columns else None
    for f in fallbacks:
        if f in columns:
            return f
    return None


def decontaminate(
    path: "str | Path",
    benchmarks: Sequence["str | Path"],
    column: Optional[str] = None,
    benchmark_column: Optional[str] = None,
    n: int = DEFAULT_N,
    out: Optional["str | Path"] = None,
) -> DecontamReport:
    """Remove training rows overlapping any benchmark prompt.

    Args:
        path: the training dataset (.csv/.jsonl/.json).
        benchmarks: one or more benchmark files to decontaminate against.
        column: anchor column in the training data (default: first of
            prompt/problem/question/instruction/text/input present).
        benchmark_column: anchor column in the benchmark files (same default).
        n: n-gram size (default 13).
        out: if given, write the kept rows here (.csv or .jsonl).
    """
    p = Path(path)
    report = DecontamReport(path=str(p), n=n)
    if n < 1:
        report.add(FAIL, "n-gram size must be >= 1 (got " + str(n) + ")")
        return report
    if not p.exists():
        report.add(FAIL, "file does not exist")
        return report

    if out:
        check_name(Path(out))
    if out and Path(out).resolve() in [p.resolve(), *(Path(b).resolve() for b in benchmarks)]:
        report.add(FAIL, "--out is one of the input files. Choose another name, or its rows are gone for good.")
        return report

    fmt, rows, columns = _load_rows(p)
    report.row_count = len(rows)
    anchor_candidates = ("prompt", "problem", "question", "instruction", "text", "input")
    col = _resolve_column(columns, column, anchor_candidates)
    if not col:
        report.add(FAIL, "could not resolve an anchor column; pass --column")
        return report
    report.column = col

    decon = Decontaminator(n=n)
    bench_rows = 0
    for b in benchmarks:
        bp = Path(b)
        if not bp.exists():
            report.add(FAIL, "benchmark file not found, so it was not checked: " + str(bp))
            continue
        _, brows, bcols = _load_rows(bp)
        bcol = _resolve_column(bcols, benchmark_column, anchor_candidates)
        if not bcol:
            report.add(FAIL, "no anchor column in benchmark " + str(bp) + ", so it was not checked")
            continue
        for r in brows:
            decon.add_text(_cell_text(r.get(bcol)))
        bench_rows += len(brows)
    report.benchmark_rows = bench_rows

    if not decon.whole:
        report.add(FAIL, "no benchmark text loaded; nothing to decontaminate against")
        return report

    ignored = decon.ignore_shared_instructions([_cell_text(r.get(col)) for r in rows])
    if ignored:
        report.add(WARN, f"{ignored} phrase(s) are in many training rows, so they were taken for a shared instruction and "
                   f"ignored. If this is part of a real question, it IS a leak: '{min(decon.common)}'")

    kept_rows: List[Dict[str, Any]] = []
    contaminated = 0
    for r in rows:
        if decon.is_contaminated(_cell_text(r.get(col))):
            contaminated += 1
        else:
            kept_rows.append(r)
    report.contaminated = contaminated
    report.kept = len(kept_rows)

    if contaminated == 0:
        report.add(PASS, "no other overlap found" if ignored else "no overlap found; dataset is clean against these benchmarks")
    else:
        gone = "were removed" if out else "are still in your file. Add --out FILE to write one without them"
        report.add(WARN if out else FAIL, f"{contaminated} row(s) share {n} words in a row with the benchmark and {gone}. "
                   "Training on them makes the test score too good.")
        if contaminated >= 20 and contaminated > 0.3 * len(rows):
            report.add(FAIL, "that is a big part of your file. Read some of the removed rows before you use the "
                             "cleaned file: a shared instruction or template can look like a leak.")

    if out:
        outp = Path(out)
        save_rows(outp, kept_rows, columns)
        report.out_path = str(outp)
        report.add(PASS, "wrote " + str(len(kept_rows)) + " clean row(s) -> " + str(outp))

    return report
