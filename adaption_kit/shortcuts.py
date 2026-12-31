"""Find what gives a label away without being the reason for it.

Two traps, both only for data where the answer is a label (scam or safe, refund or no refund):
a group that has one answer (every Turkish row is a scam), and a mark that only one answer has
(every scam ends with "--"). A model learns these first, and the test score doesn't show it when the
test file has the same trap.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Sequence, Tuple

MAX_LABELS = 20
MAX_LABEL_CHARS = 60
MAX_GROUPS = 50
MIN_ROWS = 30  # fewer than this can be one-sided by luck
_TOKENS = re.compile(r"\w+|[^\w\s]+")


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _label(value: Any) -> str:
    return " ".join(_text(value).split()).casefold()


def _marks(text: str) -> set:
    """What a prompt contains, and how it starts and ends. Spaces count, because people don't see them."""
    tokens = _TOKENS.findall(text)
    if not tokens:
        return set()
    found = {("contain", t) for t in tokens}
    found |= {("start with", tokens[0]), ("end with", tokens[-1])}
    if text != text.rstrip():
        found.add(("end with", "an empty space or line"))
    if text != text.lstrip():
        found.add(("start with", "an empty space or line"))
    return found


def _is_labels(labels: Sequence[str]) -> bool:
    counts = Counter(labels)
    return 2 <= len(counts) <= MAX_LABELS and all(len(a) <= MAX_LABEL_CHARS for a in counts)


def _one_sided(column: str, groups: Sequence[str], labels: Sequence[str]) -> List[Tuple[int, str]]:
    sizes, total = Counter(groups), Counter(labels)
    if not 2 <= len(sizes) <= MAX_GROUPS:
        return []
    pairs = Counter(zip(groups, labels, strict=True))
    found = []
    for group, size in sizes.items():
        rest = len(labels) - size
        if size < MIN_ROWS or rest < MIN_ROWS:
            continue
        answer, times = max(((a, pairs[group, a]) for a in total), key=lambda x: x[1])
        if times >= 0.95 * size and total[answer] - times <= 0.7 * rest:
            found.append((size, f"{column} '{group[:40]}' ({times} of {size} are '{answer}')"))
    return found


def _giveaway(prompts: Sequence[str], labels: Sequence[str]) -> List[str]:
    total = Counter(labels)
    seen: Dict[Tuple[str, str], Counter] = defaultdict(Counter)
    for text, label in zip(prompts, labels, strict=True):
        for mark in _marks(text):
            seen[mark][label] += 1
    out = []
    for answer, size in total.items():
        rest = len(labels) - size
        if size < MIN_ROWS or rest < MIN_ROWS:
            continue
        # In at least 80% of one answer and at most 1% of the others. Real words are rarely that tidy.
        hits = [(c[answer], how != "contain", how, what) for (how, what), c in seen.items()
                if c[answer] >= 0.8 * size and sum(c.values()) - c[answer] <= 0.01 * rest]
        if hits:
            times, _, how, what = max(hits)
            out.append(
                f"something gives the answer away: {times} of {size} '{answer}' prompts {how} '{what[:40]}', and almost no others do. If that is not "
                "the real reason for the answer, take it out, or the test score will be too good."
            )
    return out


def find_shortcuts(rows: Sequence[Dict[str, Any]], prompt: str, completion: str) -> List[str]:
    """Warnings for label data. Empty when the answers are written text and not labels."""
    kept = [r for r in rows if _label(r.get(completion)) and _text(r.get(prompt)).strip()]
    labels = [_label(r.get(completion)) for r in kept]
    if not _is_labels(labels):
        return []
    columns = dict.fromkeys(c for r in kept for c in r if c not in (prompt, completion))
    groups = [g for c in columns for g in _one_sided(c, [_text(r.get(c)).strip() or "(empty)" for r in kept], labels)]
    groups.sort(key=lambda g: -g[0])
    found = _giveaway([_text(r.get(prompt)) for r in kept], labels)
    if groups:
        more = f" and {len(groups) - 4} more" if len(groups) > 4 else ""
        found.append(
            "some groups have almost only one answer: " + ", ".join(text for _, text in groups[:4]) + more
            + ". The model can learn the group and not the reason. Add rows with the other answer, or score each group "
            "on its own. Ignore this for a column that is only another name for the answer."
        )
    return found
