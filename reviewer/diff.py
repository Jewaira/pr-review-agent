"""Parse a unified diff (as produced by `git diff`) into files, hunks and new-side line numbers.

GitHub review comments must point at a line that is part of the diff, so the parser also answers
"can I comment on this line?" and "which changed line is nearest to this one?".
"""
import re
from dataclasses import dataclass, field

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class DiffLine:
    kind: str            # "+", "-" or " "
    text: str
    old_no: int | None   # line number in the old file (None for added lines)
    new_no: int | None   # line number in the new file (None for removed lines)


@dataclass
class Hunk:
    old_start: int
    new_start: int
    lines: list[DiffLine] = field(default_factory=list)

    @property
    def new_range(self) -> range:
        nums = [l.new_no for l in self.lines if l.new_no is not None]
        return range(min(nums), max(nums) + 1) if nums else range(self.new_start, self.new_start)


@dataclass
class FileDiff:
    path: str                    # new path ("b/..."), or old path for a deleted file
    old_path: str | None
    hunks: list[Hunk] = field(default_factory=list)
    is_new: bool = False
    is_deleted: bool = False
    is_binary: bool = False

    @property
    def added(self) -> list[int]:
        return [l.new_no for h in self.hunks for l in h.lines if l.kind == "+"]

    def commentable(self, line: int) -> bool:
        """GitHub accepts comments on any new-side line shown in a hunk (added or context)."""
        return any(line in h.new_range for h in self.hunks)

    def nearest_changed(self, line: int, within: int = 3) -> int | None:
        """The added line closest to `line`, if one is within `within` lines."""
        best = min(self.added, key=lambda n: abs(n - line), default=None)
        return best if best is not None and abs(best - line) <= within else None

    def removed_near(self) -> list[int]:
        """New-side positions where lines were only removed (so a reviewer can still point there)."""
        out = []
        for h in self.hunks:
            prev_new = h.new_start - 1
            for l in h.lines:
                if l.new_no is not None:
                    prev_new = l.new_no
                elif l.kind == "-":
                    out.append(max(prev_new, h.new_start))
        return sorted(set(out))


def _strip(p: str) -> str | None:
    p = p.split("\t")[0].strip()
    if p == "/dev/null":
        return None
    return p[2:] if p[:2] in ("a/", "b/") else p


def parse(diff_text: str) -> list[FileDiff]:
    """Parse with the hunk line counts, so content lines like "--- x" inside a hunk are not mistaken for headers."""
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    hunk: Hunk | None = None
    old_path: str | None = None
    old_no = new_no = old_left = new_left = 0
    for raw in diff_text.splitlines():
        if hunk is not None and (old_left > 0 or new_left > 0):
            tag, text = (raw[0], raw[1:]) if raw else (" ", "")   # an empty line is an empty context line
            if tag == "+":
                hunk.lines.append(DiffLine("+", text, None, new_no))
                new_no, new_left = new_no + 1, new_left - 1
            elif tag == "-":
                hunk.lines.append(DiffLine("-", text, old_no, None))
                old_no, old_left = old_no + 1, old_left - 1
            elif tag == " ":
                hunk.lines.append(DiffLine(" ", text, old_no, new_no))
                old_no, new_no, old_left, new_left = old_no + 1, new_no + 1, old_left - 1, new_left - 1
            continue                                   # "\ No newline at end of file" is skipped
        if raw.startswith("diff --git "):
            cur, hunk, old_path = None, None, None
        elif raw.startswith("--- "):
            old_path = _strip(raw[4:])
        elif raw.startswith("+++ "):
            new_path = _strip(raw[4:])
            cur = FileDiff(path=new_path or old_path or "", old_path=old_path,
                           is_new=old_path is None, is_deleted=new_path is None)
            files.append(cur)
            hunk = None
        elif raw.startswith("Binary files "):
            m = re.match(r"Binary files (.+) and (.+) differ", raw)
            if m:
                a, b = _strip(m.group(1)), _strip(m.group(2))
                files.append(FileDiff(path=b or a or "", old_path=a, is_binary=True))
        elif (m := HUNK.match(raw)) and cur is not None:
            old_no, new_no = int(m.group(1)), int(m.group(3))
            old_left = int(m.group(2)) if m.group(2) is not None else 1
            new_left = int(m.group(4)) if m.group(4) is not None else 1
            hunk = Hunk(old_start=old_no, new_start=new_no)
            cur.hunks.append(hunk)
    return files


def annotate(fd: FileDiff) -> str:
    """The diff of one file with new-side line numbers, so a model can cite exact lines."""
    out = [f"--- {fd.old_path or '/dev/null'}", f"+++ {fd.path}"]
    for h in fd.hunks:
        out.append(f"@@ new line {h.new_start} @@")
        for l in h.lines:
            num = f"{l.new_no:>5}" if l.new_no is not None else "     "
            out.append(f"{num} {l.kind}{l.text}")
    return "\n".join(out)


SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".ruff_cache"}


def _files(root):
    from pathlib import Path
    root = Path(root)
    return {p.relative_to(root).as_posix(): p for p in root.rglob("*")
            if p.is_file() and not SKIP_DIRS.intersection(p.relative_to(root).parts)}


def tree_diff(base, head, context: int = 3) -> str:
    """A git-style unified diff between two directory trees (text files only)."""
    import difflib
    a, b = _files(base), _files(head)
    out = []
    for path in sorted(set(a) | set(b)):
        try:
            old = a[path].read_text(encoding="utf-8").splitlines(keepends=True) if path in a else []
            new = b[path].read_text(encoding="utf-8").splitlines(keepends=True) if path in b else []
        except UnicodeDecodeError:
            continue
        if old == new:
            continue
        out.append(f"diff --git a/{path} b/{path}\n")
        body = difflib.unified_diff(old, new, f"a/{path}" if path in a else "/dev/null",
                                    f"b/{path}" if path in b else "/dev/null", n=context)
        for line in body:
            out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)
