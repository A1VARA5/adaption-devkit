"""verify.py - prove rows are CORRECT before you pay to adapt them.

For checkable domains, looking right is not good enough. This command keeps a row
only if it actually checks out, locally and for free, before any credits are spent:

  - math: the final answer the worked solution reaches must be equivalent to a gold
    answer (normalized string, then numeric, then symbolic via sympy if installed).
  - code: the solution must run and pass the unit tests shipped with it. Each
    candidate runs in a fresh, short-lived subprocess with a hard timeout, which
    contains crashes and hangs -- but it is NOT a security sandbox. The row's code
    runs with your full user privileges, so only verify code from datasets you
    trust. The CLI prints a warning before it runs.

Adapting unverified rows is the most common way beginners burn credits on multiple
tries: you pay to polish data that was wrong to begin with. Filter first, then run.

The symbolic math tier needs sympy (``pip install adaption-devkit[verify]`` or
``pip install sympy``). Without it, math falls back to string + numeric checks and
the report says so. Code verification is pure standard library.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import uuid
import textwrap
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional

from .convert import check_name, save_rows
from .preflight import _cell_text, _load_rows

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
_RANK = {PASS: 0, WARN: 1, FAIL: 2}

# Run child python processes with no console window on Windows, so verifying a
# whole dataset does not flash a terminal window per row.
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_CODE_TIMEOUT = 8  # seconds per candidate

_HAVE_SYMPY = importlib.util.find_spec("sympy") is not None  # optional symbolic tier


# --------------------------------------------------------------------------- math
def extract_boxed(text: str) -> Optional[str]:
    """Content of the LAST \\boxed{...}, handling nested braces."""
    idx = text.rfind(r"\boxed")
    if idx == -1:
        return None
    i = text.find("{", idx)
    if i == -1:
        return None
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[i + 1 : j].strip()
    return None


def extract_final_answer(solution: str) -> Optional[str]:
    """The answer a solution ends on, or None if it does not say one clearly."""
    b = extract_boxed(solution)
    if b is not None:
        return b
    end = [ln for ln in solution.splitlines() if ln.strip()][-1:]
    if end and "####" in end[0]:  # only at the very end. "#### Step 1" is a heading
        return end[0].rsplit("####", 1)[1].strip() or None
    plain = re.sub(r"\*\*|__|\$\$|\\[()\[\]]", "", solution)
    lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
    if not lines:
        return None
    said = []
    for i in range(len(lines) - 1, -1, -1):
        found = [] if "hope" in lines[i].lower() else re.split(r"\banswer(?:\s+is\b\s*:?|\s*:)\s*", lines[i], flags=re.I)[1:]
        if found and not found[-1]:
            found[-1] = lines[i + 1] if i + 1 < len(lines) else ""
        for text in reversed(found):  # the last one counts: "the answer is 12. Wait, the answer is 13"
            said.append(re.split(r"[.!]\s+(?=[A-Z])|,?\s+(?:because|since|as)\b", text)[0].rstrip(" .!").strip("$ "))
    if said:
        return next((x for x in said if re.search(r"\d", x)), said[0]) or None
    last = lines[-1].rstrip(" .")
    m = re.search(r"(?:equals|=)\s*\$?((?:[^\$.=]|\.(?=\d))+?)\$?$", last, re.I)
    if m:
        return m.group(1).strip()
    # A number somewhere in a sentence is not an answer: "Sorry, I could not solve problem 12".
    return last if re.fullmatch(r"\$?-?\d[\d,]*(\.\d+)?(/\d+)?%?\$?", last) or _drop_unit(last) else None


# "12 cm" is 12. "5x", "5t" and "12 million" are not 5 and 12.
_UNIT = re.compile(r"\s*(-?(?:\d[\d,]*\.?\d*|\.\d+)(?:\s*/\s*\d+)?)(\s*)([A-Za-z\u00b0]+(?:/[A-Za-z]+)?(?:\^?[23])?)\s*\.?\s*")
_NUMBER_WORDS = ("(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)?-?(?:one|two|three|four|five|six|seven|eight|nine)?|"
                 "ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen")
_NOT_UNITS = {"hundred", "thousand", "million", "billion", "trillion", "dozen", "sqrt", "frac", "and"}
_SHORT_UNITS = {"cm", "mm", "km", "kg", "mg", "ml", "cl", "dl", "ft", "in", "oz", "lb", "hz", "kb", "mb", "gb", "ms", "kw",
                "\u00b0c", "\u00b0f", "\u00b0"}


def _is_unit(space: str, word: str) -> bool:
    word = re.sub(r"\^?[23]$", "", word.lower())
    if "/" in word or len(word) > 2:  # words, such as apples
        return word not in _NOT_UNITS
    return word in _SHORT_UNITS or bool(space) and word in ("m", "g", "l", "s", "h")  # 5m may be 5 times m


def _drop_unit(text: str) -> Optional[str]:
    text = re.sub(r"\\(?:text|mathrm|textbf)\s*\{([^{}]*)\}", r" \1", text)
    m = _UNIT.fullmatch(text)
    return m[1] if m and _is_unit(m[2], m[3]) else None


def _unclear(answer: Optional[str]) -> bool:
    """No answer, or a number with a story after it: "12 or maybe 13". That is neither right nor wrong."""
    return answer is None or bool(re.match(r"\W*\d", answer)) and len(re.findall(r"[^\W\d_]{2,}", answer)) >= 2


_REPL = [
    (r"\left", ""), (r"\right", ""), (r"\,", ""), (r"\!", ""), (r"\;", ""),
    (r"\dfrac", r"\frac"), (r"\tfrac", r"\frac"), (r"\cdot", "*"), (r"\times", "*"),
    (r"^\circ", ""), (r"\%", "%"), (r"\$", ""), ("$", ""),
]


def _normalize(s: str) -> str:
    if s is None:
        return ""
    s = s.strip().replace("\u2212", "-").replace("{,}", "")
    s = re.sub(r"\\([dt]?frac)\s*(\d)\s*(\d)(?!\d)", r"\\\1{\2}{\3}", s)  # \frac12
    for a, b in _REPL:
        s = s.replace(a, b)
    s = re.sub(r"^\s*[A-Za-z]\s*=(?!=)", "", s)  # x = 5
    s = s.strip().rstrip(".")
    s = re.sub(r"^(-?)(\d+)\s+(\d+)\s*/\s*(\d+)$",  # 5 1/2 is five and a half, not 51/2
               lambda m: f"{m[1]}{int(m[2]) * int(m[4]) + int(m[3])}/{m[4]}" if int(m[4]) else m[0], s)
    if not re.search(r"[(\[{].*,", s):  # in (1, 200) the comma separates two numbers
        s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    s = re.sub(r"\s+", "", s)
    while len(s) >= 2 and s[0] + s[-1] in ("()", "{}") and not re.search(r"[)}].*[({]|,", s[1:-1]):
        s = s[1:-1]
    return s


def _to_sympy_str(s: str) -> str:
    s = s.replace(r"\frac", "frac").strip()
    for _ in range(6):
        new = re.sub(r"frac\{([^{}]*)\}\{([^{}]*)\}", r"((\1)/(\2))", s)
        if new == s:
            break
        s = new
    s = re.sub(r"\\sqrt\{([^{}]*)\}", r"sqrt(\1)", s)
    s = re.sub(r"\\sqrt", "sqrt", s)
    s = s.replace("{", "(").replace("}", ")")
    s = s.replace("^", "**").replace("\\pi", "pi").replace("\\", "")
    return s


def _try_float(s: str) -> Optional[float]:
    s = re.sub(r"^(-?)\\frac\{(-?[\d.]+)\}\{(-?[\d.]+)\}$", r"\1\2/\3", s.strip())
    try:
        return float(s)
    except Exception:
        pass
    m = re.fullmatch(r"\(?\s*(-?\d+\.?\d*)\s*/\s*(-?\d+\.?\d*)\s*\)?", s)
    if m:
        try:
            return float(m.group(1)) / float(m.group(2))
        except Exception:
            return None
    return None


def _plain_maths(text: str) -> bool:
    """sympy runs its input as Python, so only plain maths may reach it, and no towers like 9^9^9."""
    text = _to_sympy_str(text)
    names = re.findall(r"[A-Za-z_]+", text)
    return (len(text) <= 100 and re.fullmatch(r"[A-Za-z0-9+\-*/(). ]*", text) is not None
            and all(n in ("sqrt", "pi") or len(n) == 1 for n in names) and not re.search(r"\.[A-Za-z_]", text)
            and text.count("**") <= 3 and not re.search(r"\*\*\(?-?\d{3}|\*\*[^+\-*/]*\*\*|\*\*\(*[^)]*\*\*", text))


class _Sympy:
    """sympy in its own process, because some short sums never end and a thread cannot be stopped."""

    CODE = ("import json, sys\nsys.path[:] = json.loads(sys.argv[1])\nfrom sympy import simplify, sympify\n"
            "print('ready', flush=True)\n"
            "for line in sys.stdin:\n"
            "    try:\n        a, b = map(sympify, json.loads(line))\n        same = a == b or simplify(a - b) == 0\n"
            "    except Exception:\n        same = False\n"
            "    print(int(bool(same)), flush=True)\n")

    def __init__(self) -> None:
        self.child: Optional[subprocess.Popen] = None

    def _line(self, timeout: float) -> str:
        """One line from the child, or nothing if it takes too long. Then the child is stopped."""
        child, got = self.child, []
        assert child is not None and child.stdout is not None
        reader = threading.Thread(target=lambda: got.append(child.stdout.readline()), daemon=True)  # type: ignore[union-attr]
        reader.start()
        reader.join(timeout)
        if not got or not got[0]:
            child.kill()
            child.wait()
            self.child = None
            return ""
        return got[0].strip()

    def equal(self, a: str, b: str, timeout: float) -> bool:
        if self.child is None:
            self.child = subprocess.Popen(
                [sys.executable, "-c", self.CODE, json.dumps(sys.path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, creationflags=_NO_WINDOW)
            if self._line(60) != "ready":
                return False
        try:
            self.child.stdin.write(json.dumps([_to_sympy_str(a), _to_sympy_str(b)]) + "\n")  # type: ignore[union-attr]
            self.child.stdin.flush()  # type: ignore[union-attr]
        except OSError:
            self.child = None
            return False
        return self._line(timeout) == "1"


_SYMPY = _Sympy()


def answers_equivalent(gold: Optional[str], pred: Optional[str], timeout: float = 3.0) -> bool:
    if gold is None or pred is None:
        return False
    gold, pred = (re.sub(r"\s*percent\b", "%", text, flags=re.I) for text in (gold, pred))
    if re.match(r"\s*[$\u20ac\u00a3]", gold) is None or re.match(r"\s*[$\u20ac\u00a3]", pred) is None:
        gold, pred = (re.sub(r"^\s*[$\u20ac\u00a3]", "", text) for text in (gold, pred))  # only one says the currency
    pred = re.sub(rf"\s*\((?:{_NUMBER_WORDS})\)$", "", pred, flags=re.I)  # 12 (twelve)
    bare = [_drop_unit(text) for text in (gold, pred)]
    if all(bare):
        units = [re.sub(r"[\s\d.,/-]+", "", text, count=1).lower() for text in (gold, pred)]
        if units[0] == units[1]:
            gold, pred = bare[0] or gold, bare[1] or pred
    elif bare[0] and _try_float(_normalize(pred)) is not None or bare[1] and _try_float(_normalize(gold)) is not None:
        gold, pred = bare[0] or gold, bare[1] or pred  # one of them leaves the unit out
    plain = [re.sub(r"\s*\\?%\s*$", "", text) for text in (gold, pred)]
    if gold.rstrip().endswith("%") == pred.rstrip().endswith("%") or (_try_float(_normalize(plain[0])) or 0) > 1:
        gold, pred = plain  # 50% for 50 is a style, 0.5% for 0.5 is wrong
    named = [m[1] for text in (gold, pred) if (m := re.match(r"\s*([A-Za-z])\s*=(?!=)", text))]
    if len(set(named)) == 2:  # x = 5 is not y = 5
        return False
    ng, npd = _normalize(gold), _normalize(pred)
    if not ng or not npd:
        return False
    if ng == npd:
        return True
    if re.fullmatch(r"[-+]?\d+", ng) and re.fullmatch(r"[-+]?\d+", npd):
        return int(ng) == int(npd)  # not as floats: those can't tell very large numbers apart
    fg, fp = _try_float(ng), _try_float(npd)
    if fg is not None and fp is not None:
        # Whole-number answers must match exactly; the relative tolerance below
        # would otherwise accept off-by-one errors once |answer| >= ~1e6.
        if float(fg).is_integer() and float(fp).is_integer():
            return fg == fp
        return math.isfinite(fg) and math.isfinite(fp) and math.isclose(fg, fp, rel_tol=1e-9, abs_tol=0.0)
    if not _HAVE_SYMPY or not (_plain_maths(ng) and _plain_maths(npd)):
        return False
    return _SYMPY.equal(ng, npd, timeout)


# --------------------------------------------------------------------------- code
def _code_blocks(output: str) -> List[str]:
    """The Python blocks in a text, or the ones without a name if none say Python."""
    blocks = re.findall(r"^[ \t]*```[ \t]*([\w+-]*)[^\n]*\n(.*?)(?:^[ \t]*```|\Z)", output, re.S | re.M)
    python = [code.strip() for name, code in blocks if name.lower() in ("python", "python3", "py")]
    return python or [code.strip() for name, code in blocks if not name]


def extract_code(output: str) -> str:
    return "\n\n".join(_code_blocks(output)) or output.strip()


def _coerce_tests(tests: Any) -> List[str]:
    if isinstance(tests, str):
        text = tests.strip()
        for read in (json.loads, ast.literal_eval):  # JSON, or the way Python prints a list
            try:
                value = read(text)
            except (ValueError, SyntaxError, MemoryError, RecursionError):
                continue
            if isinstance(value, list):
                tests = value
                break
        else:
            return [text] if text else []
    return [str(t) for t in tests] if isinstance(tests, list) else []


class _Count(ast.NodeTransformer):
    """Put a counter where a check has just passed, so we know that checks really ran."""

    def __init__(self, name: str) -> None:
        self.tick = f"{name}.append(1)"

    def _then_tick(self, node: Any) -> Any:
        return [node, ast.parse(self.tick).body[0]]

    def visit_Assert(self, node: ast.Assert) -> Any:
        return self._then_tick(node)

    def visit_Expr(self, node: ast.Expr) -> Any:
        return ast.Pass() if ast.unparse(node).startswith("unittest.main(") else self.generic_visit(node)

    def visit_If(self, node: ast.If) -> Any:
        if "__name__" in ast.unparse(node.test):  # unittest.main() would end the program
            return ast.Pass()
        self.generic_visit(node)
        return self._then_tick(node) if isinstance(node.body[-1], ast.Raise) else node

    def visit_With(self, node: ast.With) -> Any:
        self.generic_visit(node)
        names = [ast.unparse(item.context_expr) for item in node.items]
        return self._then_tick(node) if any("raises(" in n or "assertRaises" in n for n in names) else node

    def visit_Try(self, node: ast.Try) -> Any:
        self.generic_visit(node)
        # try: f() / assert False / except ValueError: pass. Getting to the except is the check.
        if any(isinstance(n, ast.Assert) and isinstance(n.test, ast.Constant) and not n.test.value for n in node.body):
            for handler in node.handlers:
                caught = ast.unparse(handler.type) if handler.type else "Exception"
                if not re.search(r"\b(Exception|BaseException|AssertionError)\b", caught):
                    handler.body = self._then_tick(ast.Pass()) + handler.body
        return node


def _ready(test: str, mark: str, entry_point: str) -> Optional[str]:
    """The test as code that counts its own checks and calls its own test functions. None if it is not Python."""
    if entry_point.isidentifier() and "def check(" in test and not re.search(r"^check\(", test, re.M):
        test += f"\ncheck({entry_point})"
    try:
        tree = ast.parse(test)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    calls = []

    def call(func: Any, name: str, given: int = 0) -> None:
        if len(func.args.args) > given or func.decorator_list:  # it needs pytest to run
            calls.append(f"{mark}_not_run = 1")
        else:
            calls.append(f"__import__('asyncio').run({name}())" if isinstance(func, ast.AsyncFunctionDef) else f"{name}()")

    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}

    def prepared(body: Any) -> bool:
        """pytest runs these before each test. We don't, so a test that fails without them proves nothing."""
        return any(isinstance(n, functions) and (n.name.lower().startswith("setup") or any(
            "autouse" in ast.unparse(d) for d in n.decorator_list)) for n in body)

    by_pytest = prepared(tree.body)
    for node in tree.body:
        if isinstance(node, functions) and node.name.startswith("test") and node.name not in called:
            if by_pytest:
                calls.append(f"{mark}_not_run = 1")
            else:
                call(node, node.name)
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test") and not node.bases:
            if by_pytest or prepared(node.body):
                calls.append(f"{mark}_not_run = 1")
                continue
            for method in node.body:
                if isinstance(method, functions) and method.name.startswith("test"):
                    call(method, f"{node.name}().{method.name}", given=1)
        if isinstance(node, ast.ClassDef) and any("TestCase" in ast.unparse(base) for base in node.bases):
            calls.append("import io as _io, unittest as _u\n"
                         f"_r = _u.TextTestRunner(stream=_io.StringIO()).run(_u.defaultTestLoader.loadTestsFromTestCase({node.name}))\n"
                         "assert _r.wasSuccessful()")
            if "self.assert" in test:
                calls.append(f"{mark}.extend([1] * (_r.testsRun - len(_r.skipped)))")
    body = ast.unparse(ast.fix_missing_locations(_Count(mark).visit(tree)))
    return "\n".join([body, *calls])


def check_code(output: str, tests: Any, entry_point: str = "") -> Optional[bool]:
    """True: it runs, no test failed and at least one check ran. False: it is wrong. None: nothing was checked.

    ``entry_point`` names the function to hand to a HumanEval style ``check(candidate)``.
    It is not a sandbox, and code that sets out to cheat can still win.
    """
    every = _run_tests(extract_code(output), tests, entry_point)
    first = _code_blocks(output)[:1]
    if every is False and first and first[0] != extract_code(output):  # the later blocks may only show how to use it
        return _run_tests(first[0], tests, entry_point)
    return every


def _run_tests(code: str, tests: Any, entry_point: str) -> Optional[bool]:
    mark = "passed_" + uuid.uuid4().hex  # so the code under test cannot print its own pass
    parts = [_ready(t.strip(), mark, entry_point) for t in _coerce_tests(tests) if t.strip()]
    if len(code) < 5:
        return False
    if not parts:
        return None
    ready = [p for p in parts if p is not None]
    harness = f"{code}\n\n_ok_{mark} = 0\n{mark}_not_run = 0\n{mark} = []\n"
    for test in ready:
        harness += "try:\n" + textwrap.indent(test, "    ") + f"\n    _ok_{mark} += 1\nexcept Exception:\n    pass\n"
    harness += f"print('{mark}', _ok_{mark}, len({mark}), {mark}_not_run, flush=True)\n"
    # Only what Python needs to start. The dataset's code must not see API keys.
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR")}
    env["PYTHONUTF8"] = "1"
    # Without APPDATA or HOME it can't find packages from "pip install --user", so say where they are.
    given = os.environ.get("PYTHONPATH", "").split(os.pathsep)
    packages = [p for p in sys.path if p and (p in given or os.path.basename(p) in ("site-packages", "dist-packages"))]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        fp = os.path.join(d, "cand.py")
        with open(fp, "w", encoding="utf-8", errors="replace") as f:
            f.write(harness)
        try:
            r = subprocess.run(
                # Not as the main program, so a "if __name__ == '__main__'" part that waits for input stays off.
                [sys.executable, "-c", "import runpy, sys; sys.path += [p for p in sys.argv[2:] if p not in "
                 "sys.path]; runpy.run_path(sys.argv[1], run_name='solution')", fp, *packages],
                capture_output=True, encoding="utf-8", errors="replace", env=env,
                timeout=_CODE_TIMEOUT, cwd=d, creationflags=_NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            return False
    matches = re.findall(mark + r" (\d+) (\d+) (\d)", r.stdout or "")
    if r.returncode or not matches or int(matches[-1][0]) != len(ready):
        return False
    # A test that could not run here proves nothing, so the row is not proven either.
    return True if int(matches[-1][1]) and matches[-1][2] == "0" and len(ready) == len(parts) else None


def code_passes(output: str, tests: Any, entry_point: str = "") -> bool:
    return check_code(output, tests, entry_point) is True


# --------------------------------------------------------------------------- report
@dataclass
class VerifyReport:
    path: str
    kind: str
    status: str = PASS
    row_count: int = 0
    verified: int = 0
    failed: int = 0
    unverifiable: int = 0  # missing gold/tests
    out_path: str = ""
    sympy_available: bool = _HAVE_SYMPY
    checks: List = field(default_factory=list)

    def add(self, level: str, message: str) -> None:
        self.checks.append((level, message))
        if _RANK[level] > _RANK[self.status]:
            self.status = level

    @property
    def verify_rate(self) -> float:
        base = self.verified + self.failed
        return self.verified / base if base else 0.0

    def summary(self) -> str:
        lines = [
            "adaption-kit verification report",
            "=" * 60,
            "file          : " + self.path,
            "domain        : " + self.kind,
            "rows          : " + str(self.row_count),
            "verified      : " + str(self.verified),
            "failed check  : " + str(self.failed),
            "unverifiable  : " + str(self.unverifiable) + " (nothing clear to check)",
            "verify rate   : " + str(round(self.verify_rate * 100, 1)) + "%",
        ]
        if self.kind == "math" and not self.sympy_available:
            lines.append("note          : sympy not installed; symbolic check skipped "
                         "(pip install sympy). Some correct rows may read as failed.")
        if self.out_path:
            lines.append("verified file : " + self.out_path)
        lines.append("")
        lines.append("checks:")
        for level, msg in self.checks:
            lines.append("  [" + level + "] " + msg)
        lines.append("")
        lines.append("RESULT: " + self.status)
        return "\n".join(lines)


def _pick(columns, requested, fallbacks):
    if requested:
        return requested if requested in columns else None
    for f in fallbacks:
        if f in columns:
            return f
    return None


def verify_dataset(
    path: "str | Path",
    kind: str,
    completion: Optional[str] = None,
    gold: Optional[str] = None,
    tests: Optional[str] = None,
    out: Optional["str | Path"] = None,
) -> VerifyReport:
    """Verify each row and (optionally) write only the rows that pass.

    Args:
        path: dataset (.csv/.jsonl/.json).
        kind: "math" or "code".
        completion: the worked-solution / code column.
        gold: (math) the column with the right answers. Without one the check fails.
        tests: (code) the column holding the unit tests (list or JSON string).
        out: if given, write only verified rows here.
    """
    p = Path(path)
    report = VerifyReport(path=str(p), kind=kind)
    if not p.exists():
        report.add(FAIL, "file does not exist")
        return report
    if kind not in ("math", "code"):
        report.add(FAIL, "kind must be 'math' or 'code'")
        return report

    if out:
        check_name(Path(out))
    if out and Path(out).resolve() == p.resolve():
        report.add(FAIL, "--out is the input file. Choose another name, or the dropped rows are gone for good.")
        return report

    fmt, rows, columns = _load_rows(p)
    report.row_count = len(rows)

    comp = _pick(columns, completion, ("completion", "worked_solution", "solution", "output", "answer"))
    if not comp:
        report.add(FAIL, "could not resolve a completion column; pass --completion")
        return report

    kept: List[dict] = []
    if kind == "math":
        gcol = _pick([c for c in columns if c != comp], gold, ("gold", "expected_answer", "answer", "final_answer"))
        if not gcol:
            report.add(FAIL, "no column with the right answers, so nothing was checked. Pass --gold with a "
                             "column that is not the solution itself.")
            return report
        for r in rows:
            sol = _cell_text(r.get(comp))
            gold_val = _cell_text(r.get(gcol))
            pred = extract_final_answer(sol)
            if gold_val and answers_equivalent(gold_val, pred):
                report.verified += 1
                kept.append(r)
            elif not gold_val or _unclear(pred):
                report.unverifiable += 1
            else:
                report.failed += 1
    else:  # code
        tcol = _pick(columns, tests, ("tests", "unit_tests", "test_list", "test"))
        if not tcol:
            report.add(FAIL, "could not resolve a tests column; pass --tests")
            return report
        for r in rows:
            sol = _cell_text(r.get(comp))
            t = r.get(tcol)
            if not t:
                report.unverifiable += 1
                continue
            right = check_code(sol, t, entry_point=_cell_text(r.get("entry_point")))
            if right:
                report.verified += 1
                kept.append(r)
            elif right is None:
                report.unverifiable += 1
            else:
                report.failed += 1

    base = report.verified + report.failed
    if base == 0:
        report.add(FAIL, "no rows could be checked: no right answers, no tests that check something, or no clear final answer")
    elif not report.failed:
        report.add(PASS, "every row that could be checked is right")
    else:
        report.add(WARN if out and report.verified else FAIL,
                   f"{report.failed} row(s) are wrong. " + (f"The {report.verified} right ones are in the new file." if out
                                                           else "Add --out FILE to write one with only the right rows."))
    if report.unverifiable:
        report.add(WARN, str(report.unverifiable) + " row(s) could not be checked: no right answer or test, or no "
                   "clear final answer. They are not verified, and not wrong either. --out leaves them out.")

    if out:
        outp = Path(out)
        save_rows(outp, kept, columns)
        report.out_path = str(outp)
        report.add(PASS, "wrote " + str(len(kept)) + " verified row(s) -> " + str(outp))

    return report
