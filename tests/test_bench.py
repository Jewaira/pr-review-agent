"""The benchmark itself: cases are well-formed, the scorer gives known reviewers their known scores,
and the two deterministic baselines (the project's own tests, and ruff) catch exactly what we report."""
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from bench.build import BASE, build
from bench.cases import BUGGY, CASES, CLEAN
from bench.run import run
from bench.scripted import EveryLine, Oracle, Silent, WrongPlace
from reviewer.diff import parse
from reviewer.reviewers import RuffReviewer, TestsReviewer

TESTS_CATCH = {"paginate-offset", "paginate-has-next", "pages-floor", "split-extra", "to-cents-truncate",
               "tax-on-subtotal", "discount-uncapped", "overpay", "email-case", "overdue-terms"}
RUFF_CATCH = {"mutable-default", "default-today", "sql-like", "csv-leak"}
DELETION_ONLY = {"no-percent-range", "quantity-check", "overpay"}


def test_base_project_tests_pass():
    res = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=BASE, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout


def test_cases_are_well_formed():
    assert len(BUGGY) == 30 and len(CLEAN) == 10 and len({c.id for c in CASES}) == 40
    for case in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            b = build(case, Path(tmp))          # every edit applies exactly once, every anchor is unique
            files = {f.path: f for f in parse(b.diff)}
            assert files, case.id
            if case.bug:
                assert case.bug.file in files, case.id
                fd = files[case.bug.file]
                assert any(fd.commentable(n) for n in b.bug_lines), f"{case.id}: bug is not on a line in the diff"


@pytest.mark.parametrize("reviewer,found,false_alarms,noisy_clean", [
    (Oracle(), 30, 0, 0),
    (Silent(), 0, 0, 0),
    (WrongPlace(), 0, None, 0),
    (EveryLine(), 30 - len(DELETION_ONLY), None, 10),
])
def test_scorer_gives_known_reviewers_their_known_scores(reviewer, found, false_alarms, noisy_clean):
    s, _ = run([reviewer])
    assert s["found"] == found and s["clean_prs_with_comments"] == noisy_clean
    if false_alarms is not None:
        assert s["false_alarms"] == false_alarms
    if isinstance(reviewer, EveryLine):
        assert s["precision"] < 0.6        # finding bugs by flagging everything is penalised


def test_deterministic_baselines():
    """The numbers in the README: what the project's tests and ruff catch, with no false alarms."""
    s, rows = run([TestsReviewer(), RuffReviewer()])
    found = {r["case"] for r in rows if r["found"]}
    by_source = lambda src: {r["case"] for r in rows if r["found"] and any(src in c["source"] for c in r["comments"])}
    assert by_source("tests") == TESTS_CATCH
    assert by_source("ruff") == RUFF_CATCH
    assert found == TESTS_CATCH | RUFF_CATCH and s["found"] == 14
    assert s["false_alarms"] == 0 and s["clean_prs_with_comments"] == 0
    assert s["by_category"]["security"] == {"found": 1, "of": 6}
