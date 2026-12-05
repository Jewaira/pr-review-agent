"""Turn a benchmark case into two directories (base, head), the PR diff, and the bug's line span."""
import shutil
from dataclasses import dataclass
from pathlib import Path

from bench.cases import Case
from reviewer.diff import tree_diff

BASE = Path(__file__).parent / "base"


@dataclass
class Built:
    case: Case
    base: Path
    head: Path
    diff: str
    bug_lines: range | None     # new-side lines of the planted defect


def apply(case: Case, head: Path) -> None:
    for file, old, new in case.edits:
        p = head / file
        text = p.read_text(encoding="utf-8")
        n = text.count(old)
        if n != 1:
            raise ValueError(f"{case.id}: expected 1 match in {file}, found {n}: {old[:60]!r}")
        p.write_text(text.replace(old, new), encoding="utf-8")


def bug_span(case: Case, head: Path) -> range | None:
    if case.bug is None:
        return None
    text = (head / case.bug.file).read_text(encoding="utf-8")
    if text.count(case.bug.anchor) != 1:
        raise ValueError(f"{case.id}: anchor must occur once in {case.bug.file}: {case.bug.anchor!r}")
    start = text[:text.index(case.bug.anchor)].count("\n") + 1
    return range(start, start + case.bug.anchor.count("\n") + 1)


def build(case: Case, root: Path) -> Built:
    base, head = root / "base", root / "head"
    ignore = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache")
    shutil.copytree(BASE, base, ignore=ignore)
    shutil.copytree(BASE, head, ignore=ignore)
    apply(case, head)
    return Built(case, base, head, tree_diff(base, head), bug_span(case, head))
