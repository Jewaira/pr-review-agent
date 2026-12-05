"""Reviewers. Each one looks at a pull request and returns findings; `core.review` merges and filters them.

- TestsReviewer: runs the suite on the base and the PR in the sandbox and reports tests the PR broke.
- RuffReviewer: bug-finding lint rules (ruff's bugbear, security and resource rules) on the changed lines only.
- LLMReviewer: a language model reads the diff, the changed files and the test results.
"""
import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Callable, Protocol

from pydantic import BaseModel, Field

from reviewer import sandbox
from reviewer.diff import FileDiff, annotate
from reviewer.findings import Finding


@dataclass
class ReviewContext:
    base_dir: Path
    head_dir: Path
    files: list[FileDiff]
    title: str = ""
    body: str = ""
    test_limits: sandbox.Limits = field(default_factory=sandbox.Limits)
    sandbox_mode: str = "local"
    run_tests: bool = True

    @cached_property
    def tests(self) -> sandbox.TestDelta | None:
        """Run once and shared by every reviewer that wants it."""
        if not self.run_tests:
            return None
        base = sandbox.run_tests(self.base_dir, limits=self.test_limits, mode=self.sandbox_mode)
        head = sandbox.run_tests(self.head_dir, limits=self.test_limits, mode=self.sandbox_mode)
        return sandbox.compare(base, head)

    @property
    def source_files(self) -> list[FileDiff]:
        return [f for f in self.files if f.path.endswith(".py") and not f.is_deleted and not is_test(f.path)]


def is_test(path: str) -> bool:
    name = Path(path).name
    return "tests/" in path or name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py"


class Reviewer(Protocol):
    name: str

    def review(self, ctx: ReviewContext) -> list[Finding]: ...


# ---------------------------------------------------------------- tests
class TestsReviewer:
    """A test that passed on the base branch and fails on the PR is the strongest signal there is.

    It points the comment at the changed source line the traceback passes through. If the failure is an
    assertion inside the test (no frame in changed code), it points at the only changed hunk when there is
    exactly one; otherwise it becomes a PR-level note rather than a guess.
    """
    name = "tests"

    def review(self, ctx: ReviewContext) -> list[Finding]:
        delta = ctx.tests
        if delta is None:
            return []
        out = []
        if delta.head.timed_out and not delta.base.timed_out:
            out.append(Finding(path="", line=None, category="performance", confidence=0.9, source=self.name,
                               title="The test suite now times out",
                               explanation=f"Tests finished on the base branch but hit the {ctx.test_limits.wall_s:.0f}s limit on this PR."))
        src = {f.path: f for f in ctx.source_files}
        hunks = [(f.path, h) for f in ctx.source_files for h in f.hunks if any(l.kind != " " for l in h.lines)]
        for test_id, text in sorted(delta.newly_failing.items()):
            path, line = None, None
            for fpath, fline in reversed(sandbox.frames(text)):
                hit = next((p for p in src if fpath.endswith(p)), None)
                if hit and (near := src[hit].nearest_changed(fline)) is not None:
                    path, line = hit, near
                    break
            if path is None and len(hunks) == 1:
                fpath, h = hunks[0]
                changed = [l.new_no for l in h.lines if l.kind == "+"] or src[fpath].removed_near()
                path, line = fpath, (changed[0] if changed else h.new_start)
            first = text.strip().splitlines()[0][:200] if text.strip() else "failed"
            out.append(Finding(path=path or "", line=line, category="correctness", confidence=0.95, source=self.name,
                               title=f"Breaks `{test_id.split('::')[-1]}`",
                               explanation=f"This test passes on the base branch and fails with this change: {first}"))
        return out


# ---------------------------------------------------------------- ruff
RUFF_RULES = ["B", "S", "SIM115", "PLW0602", "PLW0603", "E711", "E712", "E722", "F821", "F841", "BLE", "DTZ", "ASYNC"]
RUFF_IGNORE = ["S101", "S311", "B905", "S603", "S607"]
RUFF_CATEGORY = {"S": "security", "SIM115": "resource", "DTZ": "correctness", "BLE": "correctness",
                 "E722": "correctness", "ASYNC": "concurrency"}


class RuffReviewer:
    """Deterministic, cheap and precise for the patterns it knows; blind to logic errors."""
    name = "ruff"

    def __init__(self, rules: list[str] | None = None):
        self.rules = rules or RUFF_RULES

    def review(self, ctx: ReviewContext) -> list[Finding]:
        paths = [f.path for f in ctx.source_files if (ctx.head_dir / f.path).exists()]
        if not paths:
            return []
        cmd = [sys.executable, "-m", "ruff", "check", "--no-cache", "--isolated", "--output-format", "json",
               "--select", ",".join(self.rules), "--ignore", ",".join(RUFF_IGNORE), *paths]
        res = subprocess.run(cmd, cwd=ctx.head_dir, capture_output=True, text=True, timeout=120)
        by_path = {f.path: f for f in ctx.source_files}
        out = []
        for item in json.loads(res.stdout or "[]"):
            rel = Path(item["filename"]).resolve().relative_to(Path(ctx.head_dir).resolve()).as_posix()
            line = item["location"]["row"]
            if rel not in by_path or line not in by_path[rel].added:
                continue  # only lines this PR wrote; old warnings are not this author's problem
            code = item["code"] or ""
            cat = next((c for p, c in RUFF_CATEGORY.items() if code.startswith(p)), "correctness")
            out.append(Finding(path=rel, line=line, category=cat, confidence=0.8, source=self.name,
                               title=f"{code}: {item['message']}",
                               explanation=f"ruff rule {code} ({item.get('url') or 'see ruff docs'}).",
                               suggestion=(item.get("fix") or {}).get("message")))
        return out


# ---------------------------------------------------------------- LLM
SYSTEM = """You are a senior engineer reviewing a pull request. Report only real defects that this change introduces:
- wrong behaviour (off-by-one, wrong comparison, inverted condition, wrong rounding, wrong units, edge cases that now break),
- security problems (injection, broken or bypassable authorization, secrets in code, unsafe comparison of secrets, trusting client input),
- removed or weakened validation, money calculated with floats or truncated, data that can be lost or leaked (including personal data in logs),
- resources that are never closed, mutable default arguments, defaults evaluated once at import, swallowed errors that hide failures.

Do NOT report style, naming, formatting, missing docs or tests, or "consider" ideas. Do not report code the PR did not change.
A correct refactor gets no findings: an empty list is a good review.

For each defect give the file path as it appears in the diff and the NEW-side line number shown at the left of the
annotated diff (the added line where the defect is; for a deleted check, the changed line next to where it was).
Explain what goes wrong with a concrete input. Set confidence honestly: 0.9+ only when you can name the failing input."""


class ReviewOut(BaseModel):
    findings: list[Finding] = Field(default_factory=list)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


def numbered(text: str, limit: int) -> str:
    lines = text.splitlines()
    body = "\n".join(f"{i:>5}  {l}" for i, l in enumerate(lines, 1))
    return body if len(body) <= limit else body[:limit] + "\n... (truncated)"


def build_prompt(ctx: ReviewContext, file_chars: int = 12000, include_tests: bool = True) -> str:
    parts = [f"# Pull request: {ctx.title or '(no title)'}", ctx.body or "(no description)", "", "## Diff (new-side line numbers on the left)"]
    for f in ctx.files:
        if not f.is_binary:
            parts.append(annotate(f))
    parts.append("\n## Changed files after the PR")
    for f in ctx.source_files:
        p = ctx.head_dir / f.path
        if p.exists():
            parts.append(f"### {f.path}\n{numbered(p.read_text(encoding='utf-8', errors='replace'), file_chars)}")
    if include_tests and ctx.tests is not None:
        d = ctx.tests
        parts.append(f"\n## Test results\nbase: {len(d.base.passed)} passed, {len(d.base.failed)} failed; "
                     f"this PR: {len(d.head.passed)} passed, {len(d.head.failed)} failed"
                     + ("; TIMED OUT" if d.head.timed_out else ""))
        for tid, text in list(d.newly_failing.items())[:5]:
            parts.append(f"Newly failing: {tid}\n{text.strip()[-1500:]}")
        if not d.newly_failing:
            parts.append("No test that passed before fails now. (The suite may simply not cover the change.)")
    return "\n\n".join(parts)


class LLMReviewer:
    name = "llm"

    def __init__(self, model: str | None = None, complete: Callable[[str, str], tuple[ReviewOut, Usage]] | None = None,
                 include_tests: bool = True):
        self.model = model
        self.include_tests = include_tests
        self._complete = complete
        self.usage = Usage()

    def _default_complete(self, system: str, prompt: str) -> tuple[ReviewOut, Usage]:
        from langchain.chat_models import init_chat_model
        llm = init_chat_model(self.model, temperature=0).with_structured_output(ReviewOut, include_raw=True)
        t = time.monotonic()
        res = llm.invoke([("system", system), ("human", prompt)])
        meta = getattr(res["raw"], "usage_metadata", None) or {}
        parsed = res["parsed"] or ReviewOut()
        return parsed, Usage(meta.get("input_tokens", 0), meta.get("output_tokens", 0), time.monotonic() - t)

    def review(self, ctx: ReviewContext) -> list[Finding]:
        prompt = build_prompt(ctx, include_tests=self.include_tests)
        out, usage = (self._complete or self._default_complete)(SYSTEM, prompt)
        self.usage = Usage(self.usage.input_tokens + usage.input_tokens,
                           self.usage.output_tokens + usage.output_tokens, self.usage.seconds + usage.seconds)
        return [f.model_copy(update={"source": self.name}) for f in out.findings]
