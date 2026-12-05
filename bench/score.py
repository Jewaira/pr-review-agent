"""Score review comments against the planted bugs.

A comment is a hit if it is on the bug's file within TOLERANCE lines of the defect. Each bug can be hit once;
extra comments on a buggy PR and every comment on a clean PR are false alarms. PR-level notes (no line) are
neither, because they don't tell the author where to look.
"""
from collections import defaultdict
from dataclasses import dataclass

from bench.build import Built
from reviewer.findings import Finding

TOLERANCE = 3


@dataclass
class CaseScore:
    case_id: str
    clean: bool
    category: str | None
    found: bool
    false_alarms: int
    comments: int


def score_case(built: Built, comments: list[Finding]) -> CaseScore:
    bug, span = built.case.bug, built.bug_lines
    found, fa = False, 0
    for c in comments:
        hit = (bug is not None and not found and c.path == bug.file and c.line is not None
               and span.start - TOLERANCE <= c.line <= span.stop - 1 + TOLERANCE)
        if hit:
            found = True
        else:
            fa += 1
    return CaseScore(built.case.id, built.case.clean, bug.category if bug else None, found, fa, len(comments))


def summarize(scores: list[CaseScore]) -> dict:
    buggy = [s for s in scores if not s.clean]
    clean = [s for s in scores if s.clean]
    tp = sum(s.found for s in buggy)
    fa = sum(s.false_alarms for s in scores)
    comments = sum(s.comments for s in scores)
    by_cat = defaultdict(lambda: [0, 0])
    for s in buggy:
        by_cat[s.category][0] += s.found
        by_cat[s.category][1] += 1
    recall = tp / len(buggy) if buggy else 0.0
    precision = tp / comments if comments else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0
    return {
        "bugs": len(buggy), "found": tp, "recall": recall,
        "comments": comments, "false_alarms": fa, "precision": precision, "f1": f1,
        "clean_prs": len(clean), "clean_prs_with_comments": sum(s.comments > 0 for s in clean),
        "by_category": {k: {"found": v[0], "of": v[1]} for k, v in sorted(by_cat.items())},
    }
