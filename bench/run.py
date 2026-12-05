"""Run reviewers over the benchmark and report recall, precision and false alarms.

  python -m bench.run --reviewers tests                 # what the test suite alone catches
  python -m bench.run --reviewers ruff                  # lint baseline
  python -m bench.run --reviewers tests,ruff,llm --model anthropic:claude-sonnet-5-5
  python -m bench.run --reviewers llm --model ollama:qwen2.5-coder:7b --only sql-like,hmac-eq

Writes bench/results/<name>/results.jsonl (every comment and score) and report.md.
"""
import argparse
import json
import tempfile
import time
from pathlib import Path

from bench.build import build
from bench.cases import CASES
from bench.score import score_case, summarize
from reviewer.core import review
from reviewer.reviewers import LLMReviewer, RuffReviewer, TestsReviewer


def run(reviewers: list, cases=CASES, min_confidence: float = 0.5, max_comments: int = 15, out_dir: Path | None = None):
    scores, rows = [], []
    uses_tests = any(r.name == "tests" or getattr(r, "include_tests", False) for r in reviewers)
    for case in cases:
        with tempfile.TemporaryDirectory() as tmp:
            built = build(case, Path(tmp))
            for r in reviewers:
                if hasattr(r, "built"):
                    r.built = built
            t = time.monotonic()
            rv = review(built.base, built.head, built.diff, reviewers, title=case.title, body=case.body,
                        min_confidence=min_confidence, max_comments=max_comments, run_tests=uses_tests)
            s = score_case(built, rv.comments)
            scores.append(s)
            rows.append({"case": case.id, "clean": case.clean, "category": s.category, "found": s.found,
                         "false_alarms": s.false_alarms, "seconds": round(time.monotonic() - t, 2),
                         "bug": None if case.clean else {"file": case.bug.file, "lines": [built.bug_lines.start, built.bug_lines.stop - 1]},
                         "comments": [c.model_dump(include={"path", "line", "category", "title", "confidence", "source"}) for c in rv.comments],
                         "tests": rv.tests_line})
    summary = summarize(scores)
    llm = next((r for r in reviewers if isinstance(r, LLMReviewer)), None)
    if llm:
        summary["tokens"] = {"input": llm.usage.input_tokens, "output": llm.usage.output_tokens}
        summary["llm_seconds"] = round(llm.usage.seconds, 1)
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        (out_dir / "report.md").write_text(report(summary, rows, "+".join(r.name for r in reviewers)))
    return summary, rows


def pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


def report(s: dict, rows: list[dict], name: str) -> str:
    lines = [f"# Benchmark: {name}", "",
             f"- Bugs found: **{s['found']} / {s['bugs']}** (recall {pct(s['recall'])})",
             f"- Comments: {s['comments']}, of which false alarms: {s['false_alarms']} (precision {pct(s['precision'])})",
             f"- Clean PRs with any comment: {s['clean_prs_with_comments']} / {s['clean_prs']}",
             f"- F1: {s['f1']:.2f}", "", "| Category | Found |", "|---|---|"]
    lines += [f"| {k} | {v['found']} / {v['of']} |" for k, v in s["by_category"].items()]
    lines += ["", "| Case | Result | False alarms |", "|---|---|---|"]
    for r in rows:
        res = "clean" if r["clean"] else ("found" if r["found"] else "missed")
        lines.append(f"| {r['case']} | {res} | {r['false_alarms']} |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reviewers", default="tests")
    ap.add_argument("--model")
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--min-confidence", type=float, default=0.5)
    ap.add_argument("--name", help="results folder name")
    a = ap.parse_args()
    revs = []
    for n in a.reviewers.split(","):
        revs.append({"tests": TestsReviewer, "ruff": RuffReviewer}.get(n, lambda: None)() if n != "llm" else LLMReviewer(a.model))
    cases = [c for c in CASES if not a.only or c.id in a.only.split(",")]
    name = a.name or (a.reviewers.replace(",", "+") + (f"__{a.model.replace(':', '_').replace('/', '_')}" if a.model else ""))
    s, _ = run(revs, cases, a.min_confidence, out_dir=Path(__file__).parent / "results" / name)
    print(json.dumps(s, indent=2))


if __name__ == "__main__":
    main()
