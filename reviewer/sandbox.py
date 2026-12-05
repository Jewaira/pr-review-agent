"""Run a pull request's tests without giving the PR's code anything worth stealing.

A pull request can change the tests, so running them means running the author's code. The sandbox:
- works on a throwaway copy of the checkout, never the original;
- starts the process with a minimal environment: no tokens, API keys or cloud credentials;
- limits CPU time, memory, file size and wall-clock time, and kills the whole process group on timeout;
- with `mode="docker"`, also runs with no network, a read-only image and a non-root user.

The "local" mode is for trusted code and CI on your own branches; use docker mode for forks.
"""
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

SAFE_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "PYTHONHASHSEED", "VIRTUAL_ENV")


@dataclass
class Limits:
    wall_s: float = 300
    cpu_s: int = 240
    memory_mb: int = 2048
    file_mb: int = 256


@dataclass
class TestRun:
    passed: set[str] = field(default_factory=set)
    failed: dict[str, str] = field(default_factory=dict)   # test id -> failure text (traceback)
    exit_code: int | None = None
    timed_out: bool = False
    seconds: float = 0.0
    output: str = ""

    @property
    def ok(self) -> bool:
        return not self.failed and not self.timed_out and self.exit_code in (0, 5)   # 5: no tests collected


def clean_env(workdir: str) -> dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV if k in os.environ}
    env.update(HOME=workdir, TMPDIR=workdir, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=workdir, CI="true")
    return env


def _limit(limits: Limits):
    def apply():
        import resource
        os.setsid()
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_s, limits.cpu_s))
        mem = limits.memory_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        size = limits.file_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))
    return apply


def _parse_junit(path: Path) -> tuple[set[str], dict[str, str]]:
    passed, failed = set(), {}
    if not path.exists():
        return passed, failed
    for case in ET.parse(path).getroot().iter("testcase"):
        tid = f"{case.get('classname', '')}::{case.get('name', '')}"
        bad = case.find("failure")
        if bad is None:
            bad = case.find("error")
        if bad is not None:
            failed[tid] = (bad.get("message") or "") + "\n" + (bad.text or "")
        elif case.find("skipped") is None:
            passed.add(tid)
    return passed, failed


def run_tests(repo: str | Path, command: list[str] | None = None, limits: Limits | None = None,
              mode: str = "local", image: str = "python:3.12-slim") -> TestRun:
    """Copy `repo` to a temp dir and run pytest there, returning per-test results."""
    limits = limits or Limits()
    with tempfile.TemporaryDirectory(prefix="review-sandbox-") as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(repo, work, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "node_modules"))
        report = Path(tmp) / "junit.xml"
        if mode == "docker":
            cmd = ["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp",
                   "--user", "65534:65534", "--memory", f"{limits.memory_mb}m", "--cpus", "1", "--pids-limit", "256",
                   "-v", f"{work}:/repo:ro", "-v", f"{tmp}:/out", "-w", "/repo", "-e", "PYTHONDONTWRITEBYTECODE=1",
                   image, "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--junitxml=/out/junit.xml"]
            preexec, env, cwd = None, None, None
        else:
            cmd = command or [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"]
            preexec, env, cwd = _limit(limits), clean_env(str(work)), work
        start = time.monotonic()
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, preexec_fn=preexec, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=limits.wall_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            out, _ = proc.communicate()
        passed, failed = _parse_junit(report)
        return TestRun(passed=passed, failed=failed, exit_code=proc.returncode, timed_out=timed_out,
                       seconds=time.monotonic() - start, output=(out or "")[-20000:])


@dataclass
class TestDelta:
    """What the pull request did to the test suite."""
    newly_failing: dict[str, str]
    fixed: set[str]
    base: TestRun
    head: TestRun

    @property
    def broke_something(self) -> bool:
        return bool(self.newly_failing) or (self.head.timed_out and not self.base.timed_out)


def compare(base: TestRun, head: TestRun) -> TestDelta:
    newly = {t: msg for t, msg in head.failed.items() if t not in base.failed}
    fixed = {t for t in base.failed if t in head.passed}
    return TestDelta(newly_failing=newly, fixed=fixed, base=base, head=head)


FRAME = re.compile(r'^\s*(?:File "([^"]+)", line (\d+)|([\w./\\-]+\.py):(\d+): )', re.M)


def frames(traceback_text: str) -> list[tuple[str, int]]:
    """(file, line) pairs from a pytest or Python traceback, outermost first."""
    out = []
    for m in FRAME.finditer(traceback_text):
        path, line = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        out.append((path.replace("\\", "/"), int(line)))
    return out
