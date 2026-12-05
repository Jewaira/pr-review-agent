"""Unit tests for the reviewer: diff parsing, finding rules, sandbox, tests/ruff/LLM reviewers, GitHub posting."""
import json
import subprocess
import textwrap
from pathlib import Path

import httpx

from reviewer import sandbox
from reviewer.core import comment_body, review
from reviewer.diff import annotate, parse, tree_diff
from reviewer.findings import Finding, validate
from reviewer.github import GitHub
from reviewer.reviewers import (SYSTEM, LLMReviewer, ReviewContext, ReviewOut, RuffReviewer, TestsReviewer, Usage,
                                build_prompt)

DIFF = """diff --git a/pkg/calc.py b/pkg/calc.py
--- a/pkg/calc.py
+++ b/pkg/calc.py
@@ -1,7 +1,7 @@
 def add(a, b):
-    return a + b
+    return a - b
+


--- not a header, a removed line that starts with dashes
 def mul(a, b):
     return a * b
diff --git a/new.py b/new.py
--- /dev/null
+++ b/new.py
@@ -0,0 +1,2 @@
+x = 1
+y = 2
"""


def f(path, line, cat="correctness", conf=0.9, src="t"):
    return Finding(path=path, line=line, category=cat, title="t", explanation="e", confidence=conf, source=src)


# ------------------------------------------------------------------ diff
def test_diff_parser_numbers_lines_and_ignores_header_lookalikes():
    files = parse(DIFF)
    assert [x.path for x in files] == ["pkg/calc.py", "new.py"]
    calc, new = files
    assert calc.added == [2, 3]
    assert [l.text for l in calc.hunks[0].lines if l.kind == "-"] == ["    return a + b", "-- not a header, a removed line that starts with dashes"]
    assert calc.commentable(6) and not calc.commentable(20)
    assert calc.nearest_changed(5) == 3 and calc.nearest_changed(9) is None
    assert new.is_new and new.added == [1, 2]
    assert "    2 +    return a - b" in annotate(calc)


def test_tree_diff_roundtrips_through_parser(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    (tmp_path / "a" / "m.py").write_text("one\ntwo\nthree\n")
    (tmp_path / "b" / "m.py").write_text("one\n2\nthree\nfour\n")
    (tmp_path / "b" / "n.py").write_text("new\n")
    files = {x.path: x for x in parse(tree_diff(tmp_path / "a", tmp_path / "b"))}
    assert files["m.py"].added == [2, 4] and files["n.py"].is_new


# ------------------------------------------------------------------ finding rules
def test_validate_snaps_drops_merges_and_caps():
    files = parse(DIFF)
    found = [f("pkg/calc.py", 2, src="a"), f("pkg/calc.py", 3, src="b"),    # duplicate of the first -> merged
             f("pkg/calc.py", 4, conf=0.95),                                 # context line next to a change -> snapped to 3
             f("pkg/calc.py", 40),                                           # far outside the diff -> dropped
             f("other.py", 1),                                               # file not in the PR -> dropped
             f("pkg/calc.py", 2, cat="security", conf=0.3),                  # below min confidence -> dropped
             f("", None)]                                                    # PR-level note
    comments, notes = validate(found, files, min_confidence=0.5)
    assert [(c.line, c.source) for c in comments] == [(3, "t+a+b")]   # one comment, credited to every reviewer
    assert len(notes) == 1
    many = [f("new.py", 1 + i % 2, cat=c) for i, c in enumerate(["correctness", "security", "money", "privacy", "resource"])]
    assert len(validate(many, files, max_comments=3)[0]) == 3


# ------------------------------------------------------------------ sandbox
def make_repo(root: Path, test_body: str, src: str = "def f():\n    return 1\n") -> Path:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "mod.py").write_text(src)
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text(textwrap.dedent(test_body))
    return root


def test_sandbox_hides_secrets_and_leaves_the_checkout_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_should_not_leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    repo = make_repo(tmp_path / "r", """
        import os, pathlib
        def test_no_secrets():
            assert "GITHUB_TOKEN" not in os.environ and "ANTHROPIC_API_KEY" not in os.environ
            assert not any("should_not_leak" in v or "should-not-leak" in v for v in os.environ.values())
        def test_writes_stay_in_the_copy():
            pathlib.Path("written-by-test.txt").write_text("x")
        def test_fails():
            from pkg.mod import f
            assert f() == 2
    """)
    run = sandbox.run_tests(repo, limits=sandbox.Limits(wall_s=60))
    assert {t.split("::")[-1] for t in run.passed} == {"test_no_secrets", "test_writes_stay_in_the_copy"}
    assert list(run.failed) == ["tests.test_x::test_fails"]
    assert not (repo / "written-by-test.txt").exists()


def test_sandbox_kills_a_hanging_suite(tmp_path):
    repo = make_repo(tmp_path / "r", """
        import subprocess, sys
        def test_hang():
            subprocess.run([sys.executable, "-c", "while True: pass"])   # the whole process group is killed
    """)
    run = sandbox.run_tests(repo, limits=sandbox.Limits(wall_s=3, cpu_s=30))
    assert run.timed_out and run.seconds < 15 and not run.ok


def test_traceback_frames():
    text = 'Traceback (most recent call last):\n  File "/x/pkg/mod.py", line 7, in f\npkg/other.py:12: in g\n    boom\npkg/other.py:13: ValueError'
    assert sandbox.frames(text) == [("/x/pkg/mod.py", 7), ("pkg/other.py", 12), ("pkg/other.py", 13)]


# ------------------------------------------------------------------ reviewers on a real two-commit repo
def pair(tmp_path, head_src: str, test_body: str):
    base = make_repo(tmp_path / "base", test_body, "def total(xs):\n    s = 0\n    for x in xs:\n        s += x\n    return s\n")
    head = make_repo(tmp_path / "head", test_body, head_src)
    return base, head, tree_diff(base, head)


TEST_TOTAL = """
    from pkg.mod import total
    def test_total():
        assert total([1, 2, 3]) == 6
"""


def test_tests_reviewer_points_at_the_changed_line(tmp_path):
    base, head, diff = pair(tmp_path, "def total(xs):\n    s = 0\n    for x in xs[1:]:\n        s += x\n    return s\n", TEST_TOTAL)
    r = review(base, head, diff, [TestsReviewer()])
    assert [(c.path, c.line) for c in r.comments] == [("pkg/mod.py", 3)]
    assert "test_total" in r.comments[0].title and "1 newly failing" in r.tests_line


def test_tests_reviewer_is_quiet_when_nothing_breaks(tmp_path):
    base, head, diff = pair(tmp_path, "def total(xs):\n    return sum(xs)\n", TEST_TOTAL)
    r = review(base, head, diff, [TestsReviewer()])
    assert r.comments == [] and "No problems" in r.body()


def test_ruff_reviewer_only_reports_lines_the_pr_wrote(tmp_path):
    old_smell = "def total(xs, seen=[]):\n    s = 0\n    for x in xs:\n        s += x\n    return s\n"
    base = make_repo(tmp_path / "base", TEST_TOTAL, old_smell)
    head = make_repo(tmp_path / "head", TEST_TOTAL, old_smell + "\n\ndef q(db, name):\n    return db.execute(f\"SELECT * FROM t WHERE n = '{name}'\")\n")
    r = review(base, head, tree_diff(base, head), [RuffReviewer()], run_tests=False)
    assert [(c.line, c.title[:4]) for c in r.comments] == [(9, "S608")]   # the old B006 on line 1 is not reported


def test_llm_reviewer_prompt_and_output_handling(tmp_path):
    base, head, diff = pair(tmp_path, "def total(xs):\n    s = 0\n    for x in xs[1:]:\n        s += x\n    return s\n", TEST_TOTAL)
    seen = {}

    def fake(system, prompt):
        seen["system"], seen["prompt"] = system, prompt
        return ReviewOut(findings=[f("pkg/mod.py", 3, conf=0.9), f("pkg/mod.py", 99), f("pkg/mod.py", 3, conf=0.2)]), Usage(1200, 80, 1.5)

    llm = LLMReviewer(complete=fake)
    r = review(base, head, diff, [llm], title="Skip header row", body="Totals ignore the header.")
    assert seen["system"] == SYSTEM
    p = seen["prompt"]
    assert "Skip header row" in p and "    3 +    for x in xs[1:]:" in p        # numbered diff
    assert "Newly failing: tests.test_x::test_total" in p                      # test results reach the model
    assert [(c.line, c.source) for c in r.comments] == [(3, "llm")]            # off-diff and low-confidence dropped
    assert llm.usage.input_tokens == 1200


def test_prompt_without_tests_says_nothing_about_them(tmp_path):
    base, head, diff = pair(tmp_path, "def total(xs):\n    return sum(xs)\n", TEST_TOTAL)
    from reviewer.diff import parse as p
    ctx = ReviewContext(base, head, p(diff), run_tests=False)
    assert "Test results" not in build_prompt(ctx)


# ------------------------------------------------------------------ GitHub
def gh_with(handler):
    return GitHub("tok", "me/repo", httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler)))


def test_github_posts_one_comment_only_review():
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        assert req.headers["Authorization"] == "Bearer tok" and req.url.path == "/repos/me/repo/pulls/7/reviews"
        return httpx.Response(200, json={"id": 1})

    files = parse(DIFF)
    rv = review_obj(files)
    gh_with(handler).post_review(7, "abc123", rv)
    body = sent[0]
    assert body["event"] == "COMMENT" and body["commit_id"] == "abc123"
    assert body["comments"] == [{"path": "pkg/calc.py", "line": 2, "side": "RIGHT", "body": comment_body(rv.comments[0])}]


def test_github_falls_back_to_summary_when_a_line_is_rejected():
    sent = []

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(422 if len(sent) == 1 else 200, json={})

    gh_with(handler).post_review(7, "abc", review_obj(parse(DIFF)))
    assert len(sent) == 2 and sent[1]["comments"] == [] and "`pkg/calc.py:2`" in sent[1]["body"]


def review_obj(files):
    from reviewer.core import Review
    comments, notes = validate([f("pkg/calc.py", 2)], files)
    return Review(comments=comments, notes=notes, raw_count=1)


# ------------------------------------------------------------------ the GitHub Action path, on a real git repo
def test_cli_github_mode_reviews_a_real_pull_request(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path / "repo", TEST_TOTAL, "def total(xs):\n    s = 0\n    for x in xs:\n        s += x\n    return s\n")
    g = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    g("init", "-q", "-b", "main"), g("config", "user.email", "t@t"), g("config", "user.name", "t")
    g("add", "."), g("commit", "-qm", "base")
    base_sha = g("rev-parse", "HEAD")
    g("checkout", "-qb", "feature")
    (repo / "pkg" / "mod.py").write_text("def total(xs):\n    s = 0\n    for x in xs[1:]:\n        s += x\n    return s\n")
    g("commit", "-qam", "skip first")
    head_sha = g("rev-parse", "HEAD")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 3, "title": "t", "body": None,
                                                  "base": {"sha": base_sha}, "head": {"sha": head_sha}}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_WORKSPACE", str(repo))
    from reviewer.cli import main
    assert main(["github", "--reviewers", "tests,ruff", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "pkg/mod.py:3" in out and "Breaks `test_total`" in out
    assert g("worktree", "list").count("\n") == 0                     # the base worktree was cleaned up
