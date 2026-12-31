"""preflight.py - lint a dataset before spending credits on a real run.

The headline check is anchor UNIQUENESS. Adaption always applies deduplication
keyed on the prompt, so templated prompts whose only variety lives in context
columns collapse to a handful of unique rows. This module detects that and warns
how many rows dedup will collapse, plus reports fill rates, empties, and encoding.

Pure standard library. Reads CSV and JSONL with utf-8-sig so a BOM does not
corrupt the first header or key.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .client import KitError
from .shortcuts import find_shortcuts

# Severity levels, ordered worst-last so we can take a max.
PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
_RANK = {PASS: 0, WARN: 1, FAIL: 2}

# Completions longer than this many characters are flagged. Most adaptation
# targets sit well under this; very long answers usually mean a whole document
# leaked into one cell and will dominate or get truncated downstream.
LONG_COMPLETION_CHARS = 8000

# Fraction of identical normalized anchors at or above which we treat the anchor
# as "almost entirely identical" and fail (it will fully collapse under dedup).
NEAR_CONSTANT_THRESHOLD = 0.98

class LoadError(KitError, ValueError):
    """A data file that cannot be read."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code=2)


@dataclass
class FieldStat:
    """Per-column fill statistics."""

    name: str
    present: int  # rows where the column exists and is non-empty
    total: int

    @property
    def fill_rate(self) -> float:
        if self.total == 0:
            return 0.0
        return self.present / self.total


@dataclass
class LintReport:
    """Result of :func:`lint_dataset`.

    ``status`` is the worst of all checks. ``checks`` is a list of
    ``(level, message)`` tuples in the order they were produced.
    """

    path: str
    status: str = PASS
    row_count: int = 0
    fmt: str = ""
    encoding: str = "utf-8"
    columns: List[str] = field(default_factory=list)
    anchor: str = ""  # "prompt" or "completion"
    anchor_column: str = ""
    unique_anchor_values: int = 0
    duplicate_rows: int = 0  # rows that dedup would collapse (row_count - unique)
    field_stats: List[FieldStat] = field(default_factory=list)
    empty_cells: int = 0
    # Extended diagnostics (additive; older callers can ignore these).
    near_duplicate_rows: int = 0  # extra collapse once case/whitespace normalized
    unique_anchor_values_normalized: int = 0
    empty_anchor_cells: int = 0  # anchor cells that are empty or whitespace only
    long_completion_rows: int = 0  # completions over the soft length ceiling
    max_completion_chars: int = 0
    suspicious_encoding_rows: int = 0  # rows showing mojibake or control bytes
    checks: List[Tuple[str, str]] = field(default_factory=list)

    # -- helpers ---------------------------------------------------------

    def add(self, level: str, message: str) -> None:
        self.checks.append((level, message))
        if _RANK[level] > _RANK[self.status]:
            self.status = level

    @property
    def unique_anchor_rate(self) -> float:
        if self.row_count == 0:
            return 0.0
        return self.unique_anchor_values / self.row_count

    def summary(self) -> str:
        """Human-readable, printable multi-line summary."""
        lines: List[str] = []
        lines.append("adaption-kit preflight report")
        lines.append("=" * 60)
        lines.append("file        : " + self.path)
        lines.append("format      : " + (self.fmt or "unknown"))
        lines.append("encoding    : " + self.encoding)
        lines.append("rows        : " + str(self.row_count))
        lines.append("columns     : " + (", ".join(self.columns) if self.columns else "(none)"))
        if self.anchor:
            lines.append(
                "anchor      : "
                + self.anchor
                + " -> column '"
                + self.anchor_column
                + "'"
            )
            lines.append(
                "unique anchor values: "
                + str(self.unique_anchor_values)
                + " / "
                + str(self.row_count)
                + " ("
                + _pct(self.unique_anchor_rate)
                + ")"
            )
            lines.append(
                "dedup would collapse: "
                + str(self.duplicate_rows)
                + " row(s)"
            )
            if self.near_duplicate_rows:
                lines.append(
                    "near duplicate anchors: "
                    + str(self.near_duplicate_rows)
                    + " more fold after normalizing case and whitespace"
                )
        if self.field_stats:
            lines.append("")
            lines.append("metadata fill rate:")
            for fs in self.field_stats:
                lines.append(
                    "  - "
                    + fs.name.ljust(24)
                    + str(fs.present).rjust(7)
                    + " / "
                    + str(fs.total)
                    + "  ("
                    + _pct(fs.fill_rate)
                    + ")"
                )
        lines.append("empty cells : " + str(self.empty_cells))
        if self.max_completion_chars:
            lines.append(
                "longest completion: "
                + str(self.max_completion_chars)
                + " char(s)"
                + (
                    " (" + str(self.long_completion_rows) + " over limit)"
                    if self.long_completion_rows
                    else ""
                )
            )
        if self.suspicious_encoding_rows:
            lines.append(
                "encoding flags: "
                + str(self.suspicious_encoding_rows)
                + " row(s) with mojibake/control bytes"
            )
        lines.append("")
        lines.append("checks:")
        for level, msg in self.checks:
            lines.append("  [" + level + "] " + msg)
        lines.append("")
        lines.append("RESULT: " + self.status)
        return "\n".join(lines)


def _pct(x: float) -> str:
    return str(round(x * 100, 1)) + "%"


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _detect_encoding(path: Path) -> str:
    """Report whether the file carries a UTF-8 BOM. We always *read* with
    utf-8-sig regardless, so this is informational only."""
    raw = path.read_bytes()[:3]
    if raw[:3] == b"\xef\xbb\xbf":
        return "utf-8-sig (BOM)"
    return "utf-8"


def _load_rows(path: Path) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    """Return ``(format, rows, columns)``.

    Supports .csv, .jsonl/.ndjson, and .json (array of objects). Always opens
    with ``encoding="utf-8-sig"`` so a byte order mark is stripped safely.
    """
    suffix = path.suffix.lower()
    try:
        if suffix == ".csv":
            return _load_csv(path)
        if suffix in (".jsonl", ".ndjson"):
            return _load_jsonl(path)
        if suffix == ".json":
            return _load_json(path)
        if suffix == ".parquet":
            from .convert import _read_parquet

            rows, columns = _read_parquet(path)
            return "parquet", rows, columns
    except UnicodeDecodeError as exc:
        raise LoadError(f"{path.name} is not UTF-8 text. Save it again as UTF-8.") from exc
    except json.JSONDecodeError as exc:
        raise LoadError(f"{path.name} is not valid JSON: {exc}") from exc
    except csv.Error as exc:
        raise LoadError(f"could not parse {path.name}: {exc}") from exc
    except LoadError:
        raise
    except (RuntimeError, OSError) as exc:
        raise LoadError(f"could not read {path.name}: {exc}") from exc
    raise LoadError(f"cannot read '{suffix}' files. Use .csv, .jsonl, .json or .parquet.")


def _load_csv(path: Path) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    csv.field_size_limit(2**31 - 1)  # the default refuses a cell over 131,072 characters
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, strict=True)  # strict: a quote that is never closed is an error
        try:
            columns = list(reader.fieldnames or [])
            rows = [dict(r) for r in reader]
        except csv.Error as exc:
            raise LoadError(f"{path.name} has a quote mark that is wrong or never closed, near line {reader.line_num} "
                            f"or before it ({exc}). Text with quotes in it needs them doubled.") from exc
    twice = [c for c in columns if columns.count(c) > 1 and c]
    if twice:
        raise LoadError(f"{path.name} has two columns called '{twice[0]}'. One would hide the other, so rename it.")
    if len(columns) > 1 and not columns[-1].strip() and any((r.get(columns[-1]) or "").strip() for r in rows):
        raise LoadError(f"the last column of {path.name} has text in it but no name. Give it one, or put text with a "
                        'comma in "quotes".')
    extra = [r.pop(None) for r in rows if None in r]
    torn = sum(any(cell.strip() for cell in cells) for cells in extra)  # a comma at the end of a line is harmless
    if torn:
        raise LoadError(f"{torn} of {len(rows)} rows in {path.name} have more cells than the header. Text with a comma "
                        'in it needs "quotes" around it, or the answer lands in the wrong column.')
    return "csv", rows, columns


def _load_jsonl(path: Path) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    rows: List[Dict[str, Any]] = []
    columns: List[str] = []
    seen = set()
    with path.open("r", encoding="utf-8-sig") as fh:
        for number, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise LoadError(f"{path.name}, line {number} is not valid JSON: {exc.msg}") from exc
            if not isinstance(obj, dict):
                obj = {"value": obj}
            rows.append(obj)
            for k in obj:
                if k not in seen:
                    seen.add(k)
                    columns.append(k)
    return "jsonl", rows, columns


def _load_json(path: Path) -> Tuple[str, List[Dict[str, Any]], List[str]]:
    with path.open("r", encoding="utf-8-sig") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        # Allow a top-level wrapper like {"data": [...]} or {"rows": [...]}.
        for key in ("data", "rows", "records", "examples"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list):
        raise LoadError("JSON root must be a list of objects (or wrap one).")
    rows: List[Dict[str, Any]] = []
    columns: List[str] = []
    seen = set()
    for obj in data:
        if not isinstance(obj, dict):
            obj = {"value": obj}
        rows.append(obj)
        for k in obj:
            if k not in seen:
                seen.add(k)
                columns.append(k)
    return "json", rows, columns


def _cell_text(value: Any) -> str:
    """Normalize a cell to a string for emptiness/uniqueness checks."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, dict)):
        try:
            return json.dumps(value, sort_keys=True, ensure_ascii=False).strip()
        except (TypeError, ValueError):
            return str(value).strip()
    return str(value).strip()


def _normalize_anchor(text: str) -> str:
    """Fold case, spaces and closing punctuation, so 'Hi there' and 'hi  there?!' count as one.
    Only the end is trimmed: '1+1' and '1-1' are different questions."""
    return " ".join(text.split()).casefold().rstrip(" .!?\u2026") or text


def _looks_mojibake(text: str) -> bool:
    """True for UTF-8 text that was read as Windows-1252 (don\u00e2\u20ac\u2122t), lost
    characters, or control bytes. A run of special characters that turns into valid UTF-8 when written
    back as Windows-1252 was garbled; real accented text does not do that."""
    if "\ufffd" in text or any(ord(c) < 32 and c not in "\t\n\r" for c in text):
        return True
    for run in re.findall(r"[^\x00-\x7f]{2,}", text):
        try:
            raw = b"".join(c.encode("latin-1" if 0x80 <= ord(c) <= 0x9F else "cp1252") for c in run)
            text_was = raw.decode("utf-8")
            # Two ordinary characters can also fit by chance (a German sharp s before a closing quote), and then
            # they turn into a rare script. Real garbling turns back into accents, punctuation, Greek, Cyrillic...
            if not any("\u0180" <= c <= "\u036f" or "\u0500" <= c <= "\u07ff" for c in text_was):
                return True
        except UnicodeError:
            continue
    return False


# ---------------------------------------------------------------------------
# Lint
# ---------------------------------------------------------------------------


def lint_dataset(
    path: "str | Path",
    prompt: Optional[str] = None,
    completion: Optional[str] = None,
    context: Optional[Sequence[str]] = None,
    test: "Optional[str | Path]" = None,
) -> LintReport:
    """Lint a dataset for an Adaption ``datasets.adapt``.

    Args:
        path: CSV, JSONL, or JSON file.
        prompt: name of the prompt/instruction column (anchor candidate).
        completion: name of the completion column (anchor candidate).
        context: context column name(s); metadata, never an anchor.
        test: your test file, with the same prompt column, to look for copies.

    At least one of ``prompt`` or ``completion`` must be supplied and must exist
    in the data, because a run needs an anchor. The anchor's uniqueness drives
    the headline dedup-collapse warning.
    """
    p = Path(path)
    report = LintReport(path=str(p))

    if not p.exists():
        report.add(FAIL, "file does not exist")
        return report

    report.encoding = _detect_encoding(p)

    try:
        fmt, rows, columns = _load_rows(p)
    except ValueError as exc:
        report.add(FAIL, str(exc))
        return report
    except (json.JSONDecodeError, csv.Error, UnicodeDecodeError) as exc:
        report.add(FAIL, "could not parse file: " + str(exc))
        return report

    report.fmt = fmt
    report.columns = columns
    report.row_count = len(rows)

    if report.row_count == 0:
        report.add(FAIL, "no rows found")
        return report
    report.add(PASS, "loaded " + str(report.row_count) + " row(s)")

    missing = [c for c in [prompt, completion, *(context or [])] if c and c not in columns]
    if missing:
        report.add(
            FAIL,
            "column(s) not in this file: " + ", ".join(repr(c) for c in missing)
            + ". It has: " + ", ".join(columns),
        )

    # --- anchor resolution --------------------------------------------------
    if not prompt and not completion:
        report.add(
            FAIL,
            "no anchor specified. A run needs at least a 'prompt' or a "
            "'completion' column. Pass prompt=... or completion=...",
        )
        return report

    anchor_kind = ""
    anchor_col = ""
    if prompt:
        if prompt in columns:
            anchor_kind, anchor_col = "prompt", prompt
        else:
            pass  # reported above
    if not anchor_col and completion:
        if completion in columns:
            anchor_kind, anchor_col = "completion", completion
        else:
            pass  # reported above

    if not anchor_col:
        # Both requested anchors missing.
        if (prompt and prompt not in columns) or (
            completion and completion not in columns
        ):
            return report
        report.add(FAIL, "could not resolve an anchor column")
        return report

    report.anchor = anchor_kind
    report.anchor_column = anchor_col
    if anchor_kind == "completion":
        report.add(
            FAIL,
            "no prompt column. Adaption's API refuses an answer column alone. "
            "Map a prompt column, or start this one in the web app, which can "
            "write prompts for bare answers.",
        )

    # --- uniqueness on the anchor (headline check) -------------------------
    anchor_values = [_cell_text(r.get(anchor_col)) for r in rows]
    non_empty_anchor = [v for v in anchor_values if v]
    empty_anchor = report.row_count - len(non_empty_anchor)
    unique_vals = len(set(non_empty_anchor))
    report.unique_anchor_values = unique_vals
    report.empty_anchor_cells = empty_anchor
    # Rows dedup would remove: duplicates among non-empty plus empty anchors.
    report.duplicate_rows = report.row_count - unique_vals

    # Near duplicate estimate: how many more rows collapse once we normalize case
    # and whitespace, beyond the exact-duplicate count already reported above.
    normalized_anchor = [_normalize_anchor(v) for v in non_empty_anchor]
    unique_norm = len(set(normalized_anchor))
    report.unique_anchor_values_normalized = unique_norm
    report.near_duplicate_rows = max(0, unique_vals - unique_norm)

    if empty_anchor:
        report.add(
            FAIL,
            str(empty_anchor)
            + " row(s) have an empty or whitespace only "
            + anchor_kind
            + " anchor. These cannot be adapted. Fix: drop these rows or fill "
            "the "
            + anchor_kind
            + " column before the run.",
        )

    rate = report.unique_anchor_rate
    collapsed = report.duplicate_rows
    with_context = len({tuple(_cell_text(r.get(c)) for c in [anchor_col, *context]) for r in rows}) if context else 0
    if context and report.row_count >= 10 and with_context <= 0.1 * report.row_count:
        report.add(FAIL, f"only {with_context} different rows in {report.row_count}, counting prompt and context together.")
    elif with_context > unique_vals and rate < 0.95:
        report.add(
            WARN,
            f"{report.row_count - unique_vals} prompt(s) repeat with different context. We are not sure Adaption "
            "keeps them: its docs say both 'exact duplicate rows' and 'duplicate prompts' are removed. "
            "Run a small pilot and count the rows that come back.",
        )
    elif unique_vals <= 1 and report.row_count > 1:
        report.add(
            FAIL,
            "anchor is constant across all rows. Deduplication "
            " will collapse this to a single row. If the real "
            "variety lives in context columns, this is the classic templated prompt "
            "trap - move variety into the prompt.",
        )
    elif unique_norm <= 1 and report.row_count > 1:
        # Distinct raw values but they fold to one after case/whitespace
        # normalization. Dedup keys on the raw prompt, but this is still a sign
        # the variety is cosmetic and the run will barely learn anything.
        report.add(
            FAIL,
            "anchor values differ only by case, spaces or closing punctuation; after normalizing "
            "they collapse to a single distinct "
            + anchor_kind
            + ". Fix: introduce real semantic variety, not just formatting.",
        )
    elif (
        report.row_count >= 10
        and (unique_norm / report.row_count) <= (1.0 - NEAR_CONSTANT_THRESHOLD)
    ):
        # Not literally constant, but almost: a handful of distinct anchors
        # repeated across the whole file. This collapses to those few rows under
        # dedup, so a full run buys almost nothing.
        report.add(
            FAIL,
            "anchor is almost entirely identical: only "
            + str(unique_norm)
            + " distinct value(s) (normalized) across "
            + str(report.row_count)
            + " rows. Dedup will collapse this to roughly "
            + str(unique_norm)
            + " row(s). Fix: add real variety to the "
            + anchor_kind
            + " column.",
        )
    elif rate < 0.5:
        report.add(
            FAIL if rate <= 0.1 and report.row_count >= 10 else WARN,
            "only "
            + _pct(rate)
            + " of anchors are unique ("
            + str(unique_vals)
            + " unique / "
            + str(report.row_count)
            + "). Dedup (keyed on the prompt) will collapse about "
            + str(collapsed)
            + " row(s). Templated prompts whose variety is only in context "
            "columns collapse here - check before paying for a full run.",
        )
    elif rate < 0.95:
        report.add(
            WARN,
            _pct(rate)
            + " of anchors are unique; dedup will drop roughly "
            + str(collapsed)
            + " near duplicate row(s).",
        )
    else:
        report.add(
            PASS,
            _pct(rate) + " of anchors are unique; dedup impact is minimal",
        )

    # --- near duplicate anchors (case/whitespace) --------------------------
    # Beyond exact duplicates: anchors that are the same once you fold case and
    # collapse whitespace. Dedup keys on the raw prompt so these survive, but
    # they add little and often indicate sloppy templating.
    if report.near_duplicate_rows > 0 and unique_norm > 1:
        report.add(
            WARN,
            str(report.near_duplicate_rows)
            + " additional anchor(s) are near duplicates (identical after "
            "normalizing case and whitespace): "
            + str(unique_vals)
            + " exact unique fold to "
            + str(unique_norm)
            + " normalized unique. Fix: dedupe these yourself so the run learns "
            "from genuinely distinct examples.",
        )

    # --- fill rates + empties ----------------------------------------------
    tracked: List[str] = [anchor_col]
    if context:
        tracked.extend([c for c in context if c not in tracked])
    # Also surface any other columns at a glance.
    for c in columns:
        if c not in tracked:
            tracked.append(c)

    total_empty = 0
    for col in tracked:
        present = 0
        for r in rows:
            if _cell_text(r.get(col)):
                present += 1
        fs = FieldStat(name=col, present=present, total=report.row_count)
        report.field_stats.append(fs)
        total_empty += report.row_count - present
    report.empty_cells = total_empty

    # Validate context columns exist and warn on poor fill.
    if context:
        for c in context:
            if c not in columns:
                continue
            fs = next((f for f in report.field_stats if f.name == c), None)
            if fs and fs.fill_rate < 0.5:
                report.add(
                    WARN,
                    "context column '"
                    + c
                    + "' is only "
                    + _pct(fs.fill_rate)
                    + " filled",
                )

    if completion and completion in columns and anchor_kind != "completion":
        fs = next((f for f in report.field_stats if f.name == completion), None)
        if fs and fs.fill_rate < 1.0:
            report.add(
                WARN,
                "completion column '"
                + completion
                + "' is "
                + _pct(fs.fill_rate)
                + " filled; empty completions will be generated by the platform",
            )

    # --- very long completions ---------------------------------------------
    # Resolve the column that holds the target text: an explicit completion
    # column, or the anchor itself when the anchor is a completion.
    completion_col = ""
    if completion and completion in columns:
        completion_col = completion
    elif anchor_kind == "completion":
        completion_col = anchor_col
    if completion_col:
        long_rows = 0
        longest = 0
        for r in rows:
            length = len(_cell_text(r.get(completion_col)))
            if length > longest:
                longest = length
            if length > LONG_COMPLETION_CHARS:
                long_rows += 1
        report.long_completion_rows = long_rows
        report.max_completion_chars = longest
        if long_rows:
            report.add(
                WARN,
                str(long_rows)
                + " completion(s) exceed "
                + str(LONG_COMPLETION_CHARS)
                + " characters (longest "
                + str(longest)
                + "). Very long answers can dominate training or be truncated. "
                "Fix: split or summarize them so each target is a focused answer.",
            )

    # --- mixed or suspicious encodings -------------------------------------
    # We read every file utf-8-sig, so a BOM is handled. This catches content
    # that was decoded with the wrong codec upstream (mojibake) or carries raw
    # control bytes - both survive a clean utf-8 read and poison the corpus.
    suspicious = 0
    for r in rows:
        flagged = False
        for value in r.values():
            text = _cell_text(value)
            if text and _looks_mojibake(text):
                flagged = True
                break
        if flagged:
            suspicious += 1
    report.suspicious_encoding_rows = suspicious
    if suspicious:
        report.add(
            WARN,
            str(suspicious)
            + " row(s) contain replacement chars, mojibake (e.g. 'Ã©' for 'e' "
            "with accent), or control bytes. This usually means the source was "
            "decoded with the wrong codec before it reached this file. Fix: "
            "export the source again as clean UTF-8 and lint it again.",
        )

    if completion_col:
        _check_answers(report, rows, anchor_col, completion_col)
        if anchor_col != completion_col:
            for message in find_shortcuts(rows, anchor_col, completion_col):
                report.add(WARN, message)
    if test is not None:
        _check_test_file(report, [v for v in anchor_values if v], anchor_col, Path(test))

    return report


# Answers that stand for "nothing here". Real labels such as yes, no, 0 and none are left alone.
_FILLER = {"n/a", "todo", "tbd", "--", "...", "placeholder", "lorem ipsum", "i don't know", "i dont know"}
# These can also be the right answer: Na is sodium, null is a value in code.
_MAYBE_FILLER = {"na", "nan", "null", "none", "-", "?"}
_FILL_IN = re.compile(r"[\[<{(]+\s*(insert|your|add|enter|fill)\b[^\]>})]*[\]>})]+")


def is_filler(answer: str) -> bool:
    answer = " ".join(answer.lower().split())
    return answer in _FILLER or answer.rstrip(".!") in _FILLER or bool(_FILL_IN.fullmatch(answer))


def _check_answers(report: LintReport, rows: Sequence[Dict[str, Any]], prompt: str, completion: str) -> None:
    answers = [" ".join(_cell_text(r.get(completion)).lower().split()) for r in rows]
    if prompt == completion:
        report.add(FAIL, f"'{prompt}' is mapped as the prompt and as the answer.")
        return
    filler = sum(map(is_filler, answers))
    maybe = sum(a in _MAYBE_FILLER for a in answers)
    if len(rows) >= 20 and maybe >= 0.3 * len(rows):
        report.add(WARN, f"{maybe} of {len(rows)} answers are 'na', 'none', 'null' or a dash. Is that a real answer here?")
    if filler:
        report.add(
            FAIL if filler >= 0.05 * len(rows) else WARN,
            f"{filler} of {len(rows)} answers are filler such as 'N/A' or 'TODO'. "
            "The model will learn to say that. Drop these rows.",
        )
    common, times = Counter(answers).most_common(1)[0]
    if len(rows) >= 10 and times >= (0.3 if len(common.split()) >= 5 else 0.95) * len(rows):
        report.add(WARN, f"{times} of {len(rows)} rows have the same answer: '{common[:80]}'")
    seen: Dict[str, set] = {}
    for r, answer in zip(rows, answers, strict=True):
        seen.setdefault(_normalize_anchor(_cell_text(r.get(prompt))), set()).add(answer)
    clash = sum(len(a) > 1 for q, a in seen.items() if q)
    if clash:
        report.add(WARN, f"{clash} prompt(s) appear with different answers. Keep the right one yourself.")


# One word, or one sign that changes the meaning of maths or code. Scripts written without spaces go letter by letter.
_WORDS = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]"
                    r"|[^\W\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]+|[-+*/<>=^%&|~\u00d7\u00f7]")


def split_words(text: str) -> List[str]:
    return _WORDS.findall(text.lower())


def shared_limit(texts: int) -> int:
    """How many rows must hold a phrase before it counts as a shared instruction. Fewer in a small file."""
    return min(6, max(2, texts // 4))


def _pieces(text: str) -> set:
    """Overlapping three word pieces, or the whole text if it is shorter."""
    words = split_words(text)
    return {" ".join(words[i:i + 3]) for i in range(max(1, len(words) - 2))} if words else set()


def _check_test_file(report: LintReport, prompts: Sequence[str], column: str, path: Path) -> None:
    """Fail when test prompts are copies, or near copies, of training prompts."""
    try:
        _, rows, columns = _load_rows(path)
    except (OSError, ValueError, csv.Error) as exc:
        report.add(FAIL, f"could not read the test file, so it was not checked: {exc}")
        return
    if column not in columns:
        report.add(FAIL, f"the test file has no '{column}' column, so it was not checked")
        return
    tests = [t for t in (_cell_text(r.get(column)) for r in rows) if t]
    if not tests:
        report.add(FAIL, f"the test file has no text in '{column}', so it was not checked")
        return
    parts = [_pieces(t) for t in tests]
    where: Dict[str, List[int]] = {}
    for i, mine in enumerate(parts):
        for piece in mine:
            where.setdefault(piece, []).append(i)
    texts = set(prompts)
    seen = Counter(piece for text in texts for piece in _pieces(text) if piece in where)
    # A piece found in many prompts of BOTH files belongs to a shared instruction and says nothing about copying.
    # Many times in training but once in the test is the opposite: a test question that leaked many times.
    in_test, in_training = shared_limit(len(tests)), shared_limit(len(texts))
    shared_words = {p for p, found in where.items() if len(found) >= in_test and seen[p] >= in_training}
    own = [mine - shared_words for mine in parts]
    whole: Dict[str, List[int]] = {}
    for i, text in enumerate(tests):
        whole.setdefault(_normalize_anchor(text), []).append(i)
    copies = set()
    for text in texts:
        copies.update(whole.get(_normalize_anchor(text), ()))
        full = _pieces(text)
        theirs = full - shared_words
        for i in {i for piece in theirs for i in where.get(piece, ())} - copies:
            both, small, large = len(theirs & own[i]), *sorted((len(theirs), len(own[i])))
            inside = min(len(full), len(parts[i])) >= 3 and (parts[i] <= full or full <= parts[i])
            # A copy shares 70% of the pieces of the longer text, or holds the shorter one, or nearly all of it.
            if both and (both >= 0.7 * large or (both >= 5 and both >= 0.9 * small) or inside):
                copies.add(i)
    copied, example = len(copies), tests[min(copies)] if copies else ""
    if copied:
        report.add(
            FAIL,
            f"{copied} of {len(tests)} test prompts are copies or near copies of training prompts, so the test "
            f"score will be too good. Remove them from training. First one: '{example[:80]}'",
        )
    else:
        report.add(PASS, f"no copies among {len(tests)} test prompts (new wording, or a short text with a word or number changed, can slip through)")
