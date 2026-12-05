"""Run the reviewers on one pull request and produce what gets posted."""
import time
from dataclasses import dataclass, field
from pathlib import Path

from reviewer.diff import parse
from reviewer.findings import Finding, validate
from reviewer.reviewers import ReviewContext, Reviewer


@dataclass
class Review:
    comments: list[Finding]
    notes: list[Finding]
    raw_count: int
    seconds: dict[str, float] = field(default_factory=dict)
    tests_line: str = ""

    def body(self) -> str:
        head = "### Automated review\n"
        if self.tests_line:
            head += f"\n**Tests:** {self.tests_line}\n"
        if not self.comments and not self.notes:
            return head + "\nNo problems found in the changed lines."
        head += f"\n{len(self.comments)} comment(s) on changed lines."
        for n in self.notes:
            head += f"\n- **{n.title}**: {n.explanation}"
        return head


def comment_body(f: Finding) -> str:
    text = f"**{f.category}: {f.title}**\n\n{f.explanation}"
    if f.suggestion:
        text += f"\n\n_Suggested fix:_ {f.suggestion}"
    return text + f"\n\n<sub>{f.source} · confidence {f.confidence:.2f}</sub>"


def review(base_dir: str | Path, head_dir: str | Path, diff_text: str, reviewers: list[Reviewer],
           title: str = "", body: str = "", min_confidence: float = 0.5, max_comments: int = 15,
           **ctx_kwargs) -> Review:
    ctx = ReviewContext(base_dir=Path(base_dir), head_dir=Path(head_dir), files=parse(diff_text),
                        title=title, body=body, **ctx_kwargs)
    found, seconds = [], {}
    for r in reviewers:
        t = time.monotonic()
        found += r.review(ctx)
        seconds[r.name] = time.monotonic() - t
    comments, notes = validate(found, ctx.files, min_confidence, max_comments)
    tests_line = ""
    if ctx.run_tests and ("tests" in seconds or any(getattr(r, "include_tests", False) for r in reviewers)):
        d = ctx.tests
        if d is not None:
            tests_line = (f"{len(d.head.passed)} passed, {len(d.head.failed)} failed"
                          + (f", {len(d.newly_failing)} newly failing" if d.newly_failing else "")
                          + (" (timed out)" if d.head.timed_out else ""))
    return Review(comments=comments, notes=notes, raw_count=len(found), seconds=seconds, tests_line=tests_line)
