"""What a reviewer reports, and the rules every finding must pass before it is posted."""
from typing import Literal

from pydantic import BaseModel, Field

from reviewer.diff import FileDiff

Category = Literal["correctness", "security", "money", "validation", "resource", "privacy", "concurrency",
                   "performance", "other"]


class Finding(BaseModel):
    path: str = Field(description="File path exactly as in the diff header")
    line: int | None = Field(description="New-side line number from the annotated diff; null for a PR-wide note")
    category: Category
    title: str = Field(description="One short sentence naming the defect")
    explanation: str = Field(description="Why this is wrong and what goes wrong at runtime (inputs -> bad outcome)")
    suggestion: str | None = Field(default=None, description="A concrete fix, if obvious")
    confidence: float = Field(ge=0, le=1, description="How sure you are this is a real defect")
    source: str = Field(default="", description="Which reviewer produced it (filled in by the tool)")


def validate(findings: list[Finding], files: list[FileDiff], min_confidence: float = 0.5,
             max_comments: int = 15) -> tuple[list[Finding], list[Finding]]:
    """Keep findings that point at a line GitHub will accept; return (line comments, PR-level notes).

    - a finding on a line outside the diff is moved to the nearest changed line (within 3 lines) or dropped;
    - findings below `min_confidence` are dropped;
    - near-duplicates (same file, lines within 2, same category) are merged, keeping the most confident;
    - at most `max_comments` line comments, most confident first, so a review is never a wall of noise.
    """
    by_path = {f.path: f for f in files}
    comments, notes = [], []
    for f in findings:
        if f.confidence < min_confidence:
            continue
        fd = by_path.get(f.path)
        if f.line is None:
            notes.append(f)
            continue
        if fd is None:
            continue
        if not fd.commentable(f.line) or f.line not in fd.added:
            snapped = fd.nearest_changed(f.line)
            if snapped is None:
                if not fd.commentable(f.line):
                    continue
            else:
                f = f.model_copy(update={"line": snapped})
        comments.append(f)

    comments.sort(key=lambda f: -f.confidence)
    kept: list[Finding] = []
    for f in comments:
        dup = next((k for k in kept if k.path == f.path and abs(k.line - f.line) <= 2 and k.category == f.category), None)
        if dup is None:
            kept.append(f)
        elif f.source and f.source not in dup.source:
            kept[kept.index(dup)] = dup.model_copy(update={"source": f"{dup.source}+{f.source}"})
    return kept[:max_comments], notes
