# pr-review-agent

**An AI pull-request reviewer that has to earn every comment.** It runs the PR's tests in a sandbox, lints only the lines the PR wrote, and asks a language model to review the diff with the test results in hand. A comment is posted only if it points at a changed line, clears a confidence bar and isn't a duplicate. It comes with a **benchmark of 40 pull requests with planted bugs and clean changes**, so "is the reviewer any good?" is a measured number, not a feeling.

[![CI](https://github.com/Jewaira/pr-review-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Jewaira/pr-review-agent/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

## The problem

AI code review is everywhere now, and the common complaint is the same: **too many comments, too few real bugs**. A reviewer that leaves fifteen style remarks on every PR gets ignored, and then it misses the one SQL injection that mattered. Two questions decide whether a reviewer is useful:

1. **When it comments, is it right?** (precision; false alarms on correct PRs)
2. **When there is a bug, does it find it?** (recall, and *which kinds* of bugs)

Most tools can't answer either, because nobody measures them. This project builds the reviewer and the measurement together.

## How it works

```
 pull request ──► diff parser (new-side line numbers, which lines GitHub accepts comments on)
                    │
                    ├─► TestsReviewer   run the suite on base and on the PR in a sandbox
                    │                   → tests the PR broke, pointed at the changed line in the traceback
                    ├─► RuffReviewer    bug-finding lint rules (bugbear, security, resources, datetimes)
                    │                   → only on lines this PR added; old warnings aren't the author's fault
                    └─► LLMReviewer     the diff with line numbers + the changed files + the test results
                                        → structured findings: file, line, category, why, fix, confidence
                    │
                    ▼
               validate: off-diff lines snapped to the nearest change (≤3 lines) or dropped,
                         low confidence dropped, duplicates merged, at most N comments
                    │
                    ▼
               one GitHub review, event = COMMENT (never approves, never blocks)
```

| Part | File | What it does |
|---|---|---|
| Diff parser | `reviewer/diff.py` | Parses `git diff` using the hunk line counts, so a removed line like `-- comment` is never mistaken for a header. Knows which lines can take a comment. |
| Sandbox | `reviewer/sandbox.py` | Runs the tests on a throwaway copy with **no tokens or API keys in the environment**, CPU/memory/file-size limits, and a wall-clock limit that kills the whole process group. `--sandbox docker` adds **no network** and a read-only, non-root container. |
| Reviewers | `reviewer/reviewers.py` | Tests, ruff and LLM reviewers behind one interface; the test run is shared. |
| Rules for findings | `reviewer/findings.py` | What a finding must satisfy before anyone sees it. |
| GitHub | `reviewer/github.py`, `action.yml` | Posts one review with line comments. If GitHub rejects a line (the PR moved on), it re-posts with everything in the summary instead of losing it. |
| Benchmark | `bench/` | 40 PRs, a scorer, scripted reviewers that check the scorer, and a runner for any model. |

### The prompt asks for less, on purpose

The model is told to report only defects this change introduces (wrong behaviour, security, removed validation, money done with floats, leaked personal data, unclosed resources) and **not** style, naming, docs or "consider…" ideas. It must cite a line number from the annotated diff and explain the failing input. "An empty list is a good review" is in the prompt, because a reviewer that feels it must say something is the source of most noise.

## Benchmark

`bench/base/` is a small invoicing library (money in cents, discounts, invoices, SQLite storage, request handlers) with its own test suite: the kind of code where bugs cost money. `bench/cases.py` has **40 pull requests** against it:

- **30 with one planted bug**, written the way real PRs look ("Simplify pagination math", "Allow support staff access"). The description never says where the bug is.
  - correctness 13 · security 6 · money 6 · validation 3 · privacy 1 · resource 1
  - examples: an off-by-one in pagination, a discount rejected on its last valid day, tax charged before the discount, float money, SQL injection through a "search" feature, an auth check that trusts a client header, `==` on an HMAC signature, a webhook that accepts everything when its secret is missing, customer emails in logs, a file never closed
- **10 clean PRs**: refactors, renames, docs, an index, small correct features. Any comment on these is a false alarm.

A comment counts as finding the bug if it's on the right file within 3 lines of the defect.

### Does the scorer work?

Before trusting any score, the scorer is checked against reviewers whose behaviour is known (in CI):

| Scripted reviewer | Bugs found | False alarms | What it shows |
|---|---|---|---|
| Comments exactly on each bug | **30 / 30** | 0 | correct comments get full credit |
| Never comments | 0 / 30 | 0 | silence scores zero recall, not perfect precision |
| Knows each bug, points 10 lines away | **0 / 30** | — | being vaguely nearby gets no credit |
| Comments on every added line | 27 / 30 | many; all 10 clean PRs flagged | spamming can't buy a good score (3 bugs are pure deletions with no added line to spam) |

### Measured baselines (no model involved)

These are real runs, reproduced in CI by `python -m bench.run --reviewers tests,ruff`:

| Reviewer | Bugs found | Comments that were false alarms | Clean PRs flagged |
|---|---|---|---|
| The project's own test suite | **10 / 30** (33%) | 0 | 0 / 10 |
| ruff, bug-finding rules, changed lines only | **4 / 30** (13%) | 0 | 0 / 10 |
| Both | **14 / 30** (47%) | 0 | 0 / 10 |

By category, tests + ruff together find **1 of 6 security bugs** (the SQL injection, via ruff) and **0 of 1 privacy**: the auth bypasses, the timing-unsafe signature check, the default secret and the emails in logs pass every test and every lint rule. That gap is what a model reviewer is for, and the benchmark measures whether it closes it without flooding clean PRs.

What the deterministic baselines catch, case by case, is asserted in `tests/test_bench.py`, so these numbers can't silently drift.

### Run it on a model

```bash
pip install -e ".[llm]"
export ANTHROPIC_API_KEY=...        # or OPENAI_API_KEY; nothing for Ollama
python -m bench.run --reviewers llm            --model anthropic:claude-sonnet-5-5
python -m bench.run --reviewers tests,ruff,llm --model anthropic:claude-sonnet-5-5
python -m bench.run --reviewers llm            --model ollama:qwen2.5-coder:7b    # free, local
python -m bench.run --reviewers llm --model ollama:qwen2.5-coder:7b --only sql-like,hmac-eq,describe   # quick look
```

Each run writes `bench/results/<name>/results.jsonl` (every comment, where the bug was, test results) and `report.md` (recall, precision, false alarms, by category, per case), plus tokens and time for the model.

> **Model scores:** not published yet. They'll be added here once measured on real models; this README only reports numbers that were actually run.

## Example output

Real output of `python -m reviewer.cli local --reviewers tests,ruff` on two benchmark PRs:

```text
PR "Tax calculation cleanup"
billing/invoice.py:52
**correctness: Breaks `test_invoice_totals_with_discount_and_tax`**
This test passes on the base branch and fails with this change: AssertionError: assert 1000 == 900

PR "Case-insensitive customer search"   (all 9 tests still pass)
billing/store.py:31
**security: S608: Possible SQL injection vector through string-based query construction**
```

## Use it on your repository

```yaml
# .github/workflows/review.yml
name: Review
on: pull_request            # not pull_request_target: fork code must never run with your secrets
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { ref: "${{ github.event.pull_request.head.sha }}", fetch-depth: 0 }
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install -e ".[dev]"        # your project's dependencies, so its tests can run
      - uses: Jewaira/pr-review-agent@main
        with:
          model: anthropic:claude-sonnet-5-5
          reviewers: tests,ruff,llm
          max-comments: "10"
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

This repository reviews its own pull requests with the same action (`.github/workflows/review.yml`); without an API key it runs the tests and ruff reviewers only.

Locally, compare two checkouts:

```bash
python -m reviewer.cli local --base ../myrepo-main --head . --model ollama:qwen2.5-coder:7b
```

### Safety notes

- A pull request can change the tests, so running them runs the author's code. The sandbox removes credentials from the environment and limits resources; for untrusted forks use `sandbox: docker`, which also removes network access.
- The reviewer only ever posts `COMMENT` reviews. It can't approve, request changes or merge.
- The model sees the diff and the changed files, nothing else from the repository.

## Tests

21 tests (`python -m pytest`), all in CI:

- **Diff parser:** line numbers, new files, removed lines that look like headers, which lines accept comments.
- **Finding rules:** snapping to the nearest change, dropping off-diff and low-confidence findings, merging duplicates from different reviewers, the comment cap.
- **Sandbox:** API keys and tokens set in the parent are invisible to the tests; files the tests write never touch the checkout; a hanging suite (with a child process) is killed on time.
- **Reviewers:** a broken test is pointed at the changed line; nothing is said when nothing breaks; ruff ignores warnings that existed before the PR; the LLM prompt has numbered lines and the failing test, and bad model output (off-diff lines, low confidence) is filtered.
- **GitHub:** the review payload is comment-only on the right commit; a rejected line falls back to the summary.
- **End to end:** the Action's code path on a real two-commit git repository (merge base, worktree, review, worktree cleanup).
- **Benchmark:** all 40 cases apply cleanly and every bug is on a line in the diff; the four scripted reviewers get their known scores; the tests and ruff baselines catch exactly the cases listed above.

## Roadmap

- [x] Sandbox test runner, diff-aware lint, LLM reviewer with structured findings and filtering
- [x] GitHub Action posting one comment-only review
- [x] 40-PR benchmark with a validated scorer and measured deterministic baselines
- [ ] Scores for real models (a hosted one and a free local one): recall, false alarms, cost per PR
- [ ] Second benchmark project in another language (TypeScript)
- [ ] Learn from dismissed comments: lower the confidence of categories people keep ignoring
