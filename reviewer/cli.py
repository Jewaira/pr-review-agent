"""Command line.

  # review two local checkouts (prints the review)
  python -m reviewer.cli local --base ../repo-main --head . --model anthropic:claude-sonnet-5-5

  # inside GitHub Actions on a pull_request event (see action.yml)
  python -m reviewer.cli github --model anthropic:claude-sonnet-5-5
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from reviewer import sandbox
from reviewer.core import comment_body, review
from reviewer.diff import tree_diff
from reviewer.reviewers import LLMReviewer, RuffReviewer, TestsReviewer


def make_reviewers(names: list[str], model: str | None) -> list:
    out = []
    for n in names:
        if n == "tests":
            out.append(TestsReviewer())
        elif n == "ruff":
            out.append(RuffReviewer())
        elif n == "llm":
            if not model:
                sys.exit("--model is required for the llm reviewer")
            out.append(LLMReviewer(model))
        else:
            sys.exit(f"unknown reviewer {n}")
    return out


def git(*args: str, cwd: str | Path = ".") -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="reviewer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("local", "github"):
        p = sub.add_parser(name)
        p.add_argument("--model", default=os.environ.get("REVIEW_MODEL"))
        p.add_argument("--reviewers", default="tests,ruff,llm")
        p.add_argument("--min-confidence", type=float, default=0.6)
        p.add_argument("--max-comments", type=int, default=10)
        p.add_argument("--sandbox", choices=["local", "docker"], default=os.environ.get("REVIEW_SANDBOX", "local"))
        p.add_argument("--test-timeout", type=float, default=300)
    sub.choices["local"].add_argument("--base", required=True, type=Path)
    sub.choices["local"].add_argument("--head", required=True, type=Path)
    sub.choices["github"].add_argument("--dry-run", action="store_true", help="print instead of posting")
    a = ap.parse_args(argv)

    reviewers = make_reviewers(a.reviewers.split(","), a.model)
    kw = dict(min_confidence=a.min_confidence, max_comments=a.max_comments, sandbox_mode=a.sandbox,
              test_limits=sandbox.Limits(wall_s=a.test_timeout), run_tests="tests" in a.reviewers or "llm" in a.reviewers)

    if a.cmd == "local":
        base, head = a.base.resolve(), a.head.resolve()
        r = review(base, head, tree_diff(base, head), reviewers, **kw)
        print(r.body())
        for f in r.comments:
            print(f"\n{f.path}:{f.line}\n{comment_body(f)}")
        return 0

    from reviewer.github import GitHub
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    pr = event["pull_request"]
    base_sha, head_sha = pr["base"]["sha"], pr["head"]["sha"]
    workspace = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
    diff = git("diff", f"{base_sha}...{head_sha}", cwd=workspace)
    with tempfile.TemporaryDirectory() as tmp:
        base_dir = Path(tmp) / "base"
        merge_base = git("merge-base", base_sha, head_sha, cwd=workspace).strip()
        git("worktree", "add", "--detach", str(base_dir), merge_base, cwd=workspace)
        try:
            r = review(base_dir, workspace, diff, reviewers, title=pr.get("title", ""), body=pr.get("body") or "", **kw)
        finally:
            git("worktree", "remove", "--force", str(base_dir), cwd=workspace)
    if a.dry_run:
        print(r.body())
        for f in r.comments:
            print(f"\n{f.path}:{f.line}\n{comment_body(f)}")
        return 0
    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"])
    gh.post_review(pr["number"], head_sha, r)
    print(f"posted {len(r.comments)} comment(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
