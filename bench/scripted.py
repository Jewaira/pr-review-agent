"""Reviewers with known behaviour, used to check that the benchmark scores what it claims to.

They see the ground truth (or deliberately ignore it), so a correct scorer must give each a predictable score.
"""
from bench.build import Built
from reviewer.findings import Finding
from reviewer.reviewers import ReviewContext


class _Scripted:
    def __init__(self):
        self.built: Built | None = None   # set by the harness before each case

    def _f(self, path, line, title="issue"):
        return Finding(path=path, line=line, category="correctness", title=title, explanation="scripted",
                       confidence=0.9, source=self.name)


class Oracle(_Scripted):
    """Comments exactly on every planted bug and nothing else."""
    name = "oracle"

    def review(self, ctx: ReviewContext):
        b = self.built
        return [self._f(b.case.bug.file, b.bug_lines.start)] if b.case.bug else []


class Silent(_Scripted):
    """Never comments."""
    name = "silent"

    def review(self, ctx: ReviewContext):
        return []


class EveryLine(_Scripted):
    """Comments on every added line: finds every bug, buries it in noise."""
    name = "every-line"

    def review(self, ctx: ReviewContext):
        return [self._f(f.path, n, f"line {n}") for f in ctx.files for n in f.added]


class WrongPlace(_Scripted):
    """Knows each bug but points 10 lines away: must get no credit."""
    name = "wrong-place"

    def review(self, ctx: ReviewContext):
        b = self.built
        if not b.case.bug:
            return []
        return [self._f(b.case.bug.file, b.bug_lines.start + 10)]
