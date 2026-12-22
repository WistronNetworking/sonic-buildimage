"""Fast PR verification for Wistron SONiC (202511) GitHub Actions."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import warnings

from .l0_checks import run_all_l0
from .models import CheckResult, worst_status

DEFAULT_REPO = "WistronNetworking/sonic-buildimage"
DEFAULT_BASE_BRANCH = "202511"
FAST_COMMENT_MARKER = "<!-- wistron-fast-verify -->"

_SCRUB_PATTERNS = (
    (re.compile(r"(DUT_PASSWORD|SSHPASS|PASSWORD|TOKEN|API_KEY)\s*=\s*['\"]?[^\s'\";]+['\"]?", re.IGNORECASE), r"\1=<REDACTED>"),
    (re.compile(r'("PASSWORD"\s*:\s*")[^"]+(")', re.IGNORECASE), r"\1<REDACTED>\2"),
    (re.compile(r"(Authorization:\s*Bearer\s+)[^\s]+", re.IGNORECASE), r"\1<REDACTED>"),
    (re.compile(r"\b(ghp_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,})\b"), "<REDACTED_GH_TOKEN>"),
)

def scrub_secrets(text: str) -> str:
    """Redact credentials and tokens from arbitrary log or report text."""
    cleaned = text
    for pattern, repl in _SCRUB_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def find_gh_bin(explicit: str = "") -> str | None:
    """Locate the GitHub CLI binary."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    which_gh = shutil.which("gh")
    if which_gh:
        candidates.append(which_gh)
    local_gh = Path.home() / ".local/bin/gh"
    if local_gh.is_file():
        candidates.append(str(local_gh))
    for cand in candidates:
        p = Path(cand)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


_EXEMPT_SECRET_SCAN_FILES = frozenset({
    "tools/wistron_verify/fast_check.py",
    "tests/test_wistron_verify.py",
})

_TOKEN_SECRET_RULES = (
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github-pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("api-sk-token", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("private-key-header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
)

_QUOTED_CRED_RE = re.compile(
    r"""(?:^|[\s,{])(["']?)(DUT_PASSWORD|SSHPASS|GH_TOKEN|GITHUB_TOKEN|API_KEY|SECRET_KEY|PASSWORD)\1\s*[:=]\s*(["'])([^\r\n'"]{6,})\3""",
    re.IGNORECASE,
)

_UNQUOTED_ENV_CRED_RE = re.compile(
    r"""^\s*(?:export\s+)?(DUT_PASSWORD|SSHPASS|GH_TOKEN|GITHUB_TOKEN|API_KEY|SECRET_KEY|PASSWORD)\s*[:=]\s*([^\s'"`,;#()\[\]{}]+)\s*(?:#.*)?$""",
)

_SAFE_CRED_VALUES = frozenset({
    "dummy",
    "example",
    "placeholder",
    "changeme",
    "fake",
    "test",
    "testing",
    "none",
    "null",
    "true",
    "false",
    "empty",
    "redacted",
    "secret",
    "password",
    "dut_password",
    "gh_token",
    "github_token",
    "sshpass",
})


def _git_ref_exists(repo_root: Path, ref: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", ref],
        text=True,
        capture_output=True,
    )
    return proc.returncode == 0


def list_pr_changed_files(repo_root: Path, diff_base: str = "origin/202511") -> list[str]:
    """List repo-relative changed files (excluding deletions) against diff_base plus working tree."""
    paths: set[str] = set()
    if _git_ref_exists(repo_root, diff_base):
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--name-only", "--diff-filter=ACMR", f"{diff_base}...HEAD"],
            text=True,
            capture_output=True,
        )
        paths.update(ln.strip() for ln in proc.stdout.splitlines() if ln.strip())

    for extra_args in (
        ["diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        ["diff", "--name-only", "--diff-filter=ACMR"],
    ):
        p = subprocess.run(["git", "-C", str(repo_root)] + extra_args, text=True, capture_output=True)
        paths.update(ln.strip() for ln in p.stdout.splitlines() if ln.strip())

    return sorted(paths)


def check_changed_files_syntax(repo_root: Path, diff_base: str = "origin/202511") -> CheckResult:
    """Validate syntax of added/modified .py, .sh, and .json files in the PR diff."""
    changed = list_pr_changed_files(repo_root, diff_base=diff_base)
    checked = 0
    errors: list[str] = []

    for rel in changed:
        path = repo_root / rel
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in (".patch", ".j2", ".jinja"):
            continue
        if suffix == ".py":
            checked += 1
            try:
                src = path.read_text(encoding="utf-8", errors="replace")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    compile(src, rel, "exec")
            except SyntaxError as exc:
                errors.append(f"{rel}:{exc.lineno}: {exc.msg}")
        elif suffix == ".sh":
            checked += 1
            proc = subprocess.run(["bash", "-n", str(path)], text=True, capture_output=True)
            if proc.returncode != 0:
                msg = (proc.stderr or proc.stdout).strip().splitlines()
                errors.append(f"{rel}: {msg[0] if msg else f'bash -n rc={proc.returncode}'}")
        elif suffix == ".json":
            checked += 1
            try:
                json.loads(path.read_text(encoding="utf-8", errors="replace"))
            except ValueError as exc:
                errors.append(f"{rel}: JSON parse error: {exc}")

    if errors:
        return CheckResult(
            "diff-syntax",
            "FAIL",
            f"Found {len(errors)} syntax error(s) across {checked} changed code/config file(s)",
            {"errors": errors[:20], "checked_count": checked},
        )
    return CheckResult(
        "diff-syntax",
        "PASS",
        f"Validated syntax of {checked} changed .py/.sh/.json file(s) (0 errors)",
        {"checked_count": checked, "changed_count": len(changed)},
    )


def _is_safe_credential_value(val: str) -> bool:
    lowered = val.strip().lower()
    if len(lowered) < 6:
        return True
    if val.startswith(("$", "%")) or "{{" in val or "}}" in val:
        return True
    if lowered.startswith("<") and lowered.endswith(">"):
        return True
    if any(lowered.startswith(prefix) for prefix in ("your_", "dummy", "example", "placeholder", "fake", "test_", "mock")):
        return True
    if lowered in _SAFE_CRED_VALUES or set(lowered) <= {"x", "*"}:
        return True
    return False


def check_diff_secrets(repo_root: Path, diff_base: str = "origin/202511") -> CheckResult:
    """Scan added PR diff lines for accidental hardcoded credentials or tokens without leaking values."""
    if not _git_ref_exists(repo_root, diff_base):
        return CheckResult("diff-secrets", "SKIP", f"Base ref {diff_base} not present for diff secret scan")

    proc = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--no-color", "-U0", f"{diff_base}...HEAD"],
        text=True,
        capture_output=True,
        errors="replace",
    )
    if proc.returncode != 0:
        return CheckResult("diff-secrets", "WARN", f"git diff failed (rc={proc.returncode})")

    findings: list[str] = []
    cur_file = ""
    cur_line = 0
    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")

    for raw_line in proc.stdout.splitlines():
        if raw_line.startswith("+++ b/"):
            cur_file = raw_line[6:].strip()
            continue
        if raw_line.startswith("+++ "):
            cur_file = ""
            continue
        hunk = hunk_re.match(raw_line)
        if hunk:
            cur_line = int(hunk.group(1))
            continue
        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            line_text = raw_line[1:]
            if cur_file and cur_file not in _EXEMPT_SECRET_SCAN_FILES:
                matched_rule = None
                for rule_name, pat in _TOKEN_SECRET_RULES:
                    if pat.search(line_text):
                        matched_rule = rule_name
                        break
                if matched_rule is None:
                    q_cred = _QUOTED_CRED_RE.search(line_text)
                    if q_cred and not _is_safe_credential_value(q_cred.group(4)):
                        matched_rule = f"hardcoded-{q_cred.group(2).lower()}"
                    else:
                        u_cred = _UNQUOTED_ENV_CRED_RE.match(line_text)
                        if u_cred and not _is_safe_credential_value(u_cred.group(2)):
                            matched_rule = f"hardcoded-{u_cred.group(1).lower()}"
                if matched_rule:
                    findings.append(f"{cur_file}:{cur_line} ({matched_rule})")
            cur_line += 1

    if findings:
        return CheckResult(
            "diff-secrets",
            "FAIL",
            f"Detected {len(findings)} potential secret/credential addition(s) in PR diff",
            {"findings": findings[:20]},
        )
    return CheckResult("diff-secrets", "PASS", "No accidental secrets or tokens found in added diff lines")


def check_commit_hygiene(repo_root: Path, diff_base: str = "origin/202511") -> CheckResult:
    """Check PR commit Signed-off-by footers and unintended submodule pointer updates (advisory WARN)."""
    if not _git_ref_exists(repo_root, diff_base):
        return CheckResult("commit-hygiene", "SKIP", f"Base ref {diff_base} not present")

    warnings: list[str] = []
    log_proc = subprocess.run(
        ["git", "-C", str(repo_root), "log", "--no-merges", f"{diff_base}..HEAD", "--format=%H\x1f%s\x1f%B\x1e"],
        text=True,
        capture_output=True,
        errors="replace",
    )
    commit_count = 0
    missing_dco: list[str] = []
    for rec in log_proc.stdout.split("\x1e"):
        rec = rec.strip()
        if not rec:
            continue
        parts = rec.split("\x1f", 2)
        if len(parts) < 3:
            continue
        commit_count += 1
        sha, _subj, body = parts
        if not re.search(r"(?m)^Signed-off-by:\s+.+<.+>$", body):
            missing_dco.append(sha[:9])

    if missing_dco:
        warnings.append(f"Missing Signed-off-by in commit(s): {', '.join(missing_dco[:10])}")

    raw_proc = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--raw", f"{diff_base}...HEAD"],
        text=True,
        capture_output=True,
        errors="replace",
    )
    submodules = []
    for line in raw_proc.stdout.splitlines():
        cols = line.split()
        if len(cols) >= 6 and ("160000" in cols[0] or "160000" in cols[1]):
            submodules.append(cols[-1])
    if submodules:
        warnings.append(f"Submodule pointer change(s): {', '.join(submodules[:10])}")

    if warnings:
        return CheckResult(
            "commit-hygiene",
            "WARN",
            "; ".join(warnings),
            {"commits_checked": commit_count, "warnings": warnings},
        )
    return CheckResult(
        "commit-hygiene",
        "PASS",
        f"Checked {commit_count} commit(s): Signed-off-by present and 0 submodule pointer edits",
        {"commits_checked": commit_count},
    )


def run_fast_l1_suites(target_repo: Path, tool_repo: Path) -> list[CheckResult]:
    """Run L1 stdlib unit tests against target_repo without triggering recursion."""
    if os.environ.get("WISTRON_VERIFY_IN_L1") == "1":
        return [CheckResult("l1:skipped", "SKIP", "Skipped nested L1 inside running unittest")]

    results: list[CheckResult] = []
    base_env = {
        **os.environ,
        "WISTRON_VERIFY_IN_L1": "1",
        "WISTRON_VERIFY_TARGET_REPO": str(target_repo),
    }

    verify_test = tool_repo / "tests/test_wistron_verify.py"
    if verify_test.is_file():
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v", str(verify_test)],
            cwd=tool_repo,
            env=base_env,
            text=True,
            capture_output=True,
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        tail = combined.splitlines()[-1] if combined else f"rc={proc.returncode}"
        results.append(
            CheckResult(
                "l1:test_wistron_verify.py",
                "PASS" if proc.returncode == 0 else "FAIL",
                tail,
                {"output": combined if proc.returncode != 0 else tail},
            )
        )
    else:
        results.append(CheckResult("l1:test_wistron_verify.py", "SKIP", "test_wistron_verify.py not present"))

    for name in ("test_wistron_thermal.py", "test_wistron_gpio.py"):
        test_file = target_repo / "tests" / name
        if not test_file.is_file():
            results.append(CheckResult(f"l1:{name}", "SKIP", f"{name} not present in target PR tree"))
            continue
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v", str(test_file)],
            cwd=target_repo,
            env=base_env,
            text=True,
            capture_output=True,
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        tail = combined.splitlines()[-1] if combined else f"rc={proc.returncode}"
        results.append(
            CheckResult(
                f"l1:{name}",
                "PASS" if proc.returncode == 0 else "FAIL",
                tail,
                {"output": combined if proc.returncode != 0 else tail},
            )
        )

    ztp_test = target_repo / "tests/test_wistron_ztp.py"
    ztp_profile = target_repo / "src/sonic-ztp/src/usr/lib/ztp/ztp-profile.sh"
    if ztp_test.is_file() and ztp_profile.is_file():
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v", str(ztp_test)],
            cwd=target_repo,
            env=base_env,
            text=True,
            capture_output=True,
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        tail = combined.splitlines()[-1] if combined else f"rc={proc.returncode}"
        results.append(
            CheckResult(
                "l1:test_wistron_ztp.py",
                "PASS" if proc.returncode == 0 else "FAIL",
                tail,
                {"output": combined if proc.returncode != 0 else tail},
            )
        )
    else:
        results.append(
            CheckResult(
                "l1:test_wistron_ztp.py",
                "SKIP",
                "Skipped: src/sonic-ztp submodule is not initialized in checkout",
            )
        )

    return results


def run_fast_pr_checks(
    target_repo: Path,
    diff_base: str = "origin/202511",
    tool_repo: Path | None = None,
    skip_l1: bool = False,
) -> tuple[list[CheckResult], float]:
    """Execute instant L0 + Diff hygiene/secrets + L1 mock suite with zero rebuilds."""
    t0 = time.monotonic()
    resolved_target = target_repo.expanduser().resolve()
    resolved_tool = (tool_repo or Path(__file__).resolve().parents[2]).expanduser().resolve()

    results: list[CheckResult] = []
    results.extend(run_all_l0(resolved_target, diff_base=diff_base, strict=False))
    results.append(check_changed_files_syntax(resolved_target, diff_base=diff_base))
    results.append(check_diff_secrets(resolved_target, diff_base=diff_base))
    results.append(check_commit_hygiene(resolved_target, diff_base=diff_base))
    if skip_l1:
        results.append(CheckResult("l1:skipped", "SKIP", "Skipped L1 via --skip-l1"))
    else:
        results.extend(run_fast_l1_suites(resolved_target, resolved_tool))

    elapsed = round(time.monotonic() - t0, 2)
    return results, elapsed


def render_fast_pr_summary(
    results: list[CheckResult],
    elapsed_seconds: float,
    pr_number: int | None = None,
    head_sha: str = "",
    runner_source: str = "local",
    base_branch: str = DEFAULT_BASE_BRANCH,
    sticky: bool = False,
) -> str:
    """Render concise Markdown report for GitHub Step Summary or Sticky PR Comment."""
    overall = worst_status(results)
    short_sha = head_sha[:9] if head_sha else "HEAD"
    icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌", "SKIP": "⏭️"}.get(overall, "❓")
    risk_item = next((r for r in results if r.name == "risk-classification"), None)
    risk_tier = (
        (risk_item.details.get("tier") or risk_item.details.get("risk_tier") or "UNKNOWN")
        if risk_item
        else "UNKNOWN"
    )

    lines: list[str] = []
    if sticky:
        lines.append(FAST_COMMENT_MARKER)
    title_pr = f"PR #{pr_number} " if pr_number else ""
    lines.extend([
        f"## {icon} Wistron Fast PR Check — {title_pr}`{overall}`",
        "",
        f"- **HEAD SHA**: `{short_sha}` (base `{base_branch}`)",
        f"- **Runner**: `{runner_source}` | **Duration**: `{elapsed_seconds:.2f}s` | **Risk Tier**: `{risk_tier}`",
        "- **Scope**: Instant static checks + PR diff syntax/secrets + 5-SKU Fake-Sysfs & unit tests (**no Docker rebuild, no hardware flash**)",
        "",
        "| Check | Status | Summary |",
        "|---|---|---|",
    ])
    for r in results:
        summary_clean = scrub_secrets(r.summary).replace("\n", " ").replace("|", "\\|")
        if len(summary_clean) > 160:
            summary_clean = summary_clean[:157] + "..."
        lines.append(f"| `{r.name}` | **{r.status}** | {summary_clean} |")

    issues = [r for r in results if r.status in ("FAIL", "WARN")]
    if issues:
        lines.extend(["", "<details>", "<summary>WARN / FAIL Details</summary>", ""])
        for r in issues:
            lines.append(f"### `{r.name}` ({r.status})")
            lines.append(f"- {scrub_secrets(r.summary)}")
            detail_items = []
            for key in ("errors", "warnings", "findings"):
                vals = r.details.get(key)
                if isinstance(vals, list):
                    detail_items.extend(str(v) for v in vals[:10])
            if detail_items:
                lines.append("```text")
                lines.extend(scrub_secrets(item) for item in detail_items[:15])
                lines.append("```")
            elif r.status == "FAIL" and r.details.get("output"):
                lines.append("```text")
                lines.append(scrub_secrets(str(r.details["output"]))[-1500:])
                lines.append("```")
            lines.append("")
        lines.append("</details>")

    lines.extend([
        "",
        "> ℹ️ **Note**: This workflow runs fast static checks and mock unit tests only; full SONiC image builds and hardware validation run separately.",
    ])
    return scrub_secrets("\n".join(lines) + "\n")


def find_sticky_comment_id(
    gh_bin: str,
    repo: str,
    pr_number: int,
    marker: str = FAST_COMMENT_MARKER,
) -> int | None:
    """Return existing comment ID containing `marker`, or None."""
    jq_expr = f'.[] | select((.body // "") | contains("{marker}")) | .id'
    proc = subprocess.run(
        [
            gh_bin,
            "api",
            "--paginate",
            f"repos/{repo}/issues/{pr_number}/comments",
            "--jq",
            jq_expr,
        ],
        text=True,
        capture_output=True,
        timeout=30,
    )
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.isdigit():
            return int(line)
    return None


def upsert_sticky_pr_comment(
    gh_bin: str,
    repo: str,
    pr_number: int,
    body: str,
    marker: str = FAST_COMMENT_MARKER,
    execute: bool = False,
) -> CheckResult:
    """Create or update in-place the single sticky Fast PR Check comment on GitHub."""
    safe_body = scrub_secrets(body)
    if not execute:
        return CheckResult(
            "gh-sticky-comment",
            "PASS",
            f"DRY-RUN: would upsert sticky comment on PR #{pr_number} ({len(safe_body)} bytes)",
        )

    existing_id = find_sticky_comment_id(gh_bin, repo, pr_number, marker=marker)
    payload = json.dumps({"body": safe_body})
    if existing_id is not None:
        cmd = [
            gh_bin,
            "api",
            "--method",
            "PATCH",
            f"repos/{repo}/issues/comments/{existing_id}",
            "--input",
            "-",
        ]
        action = f"Updated sticky comment {existing_id}"
    else:
        cmd = [
            gh_bin,
            "api",
            "--method",
            "POST",
            f"repos/{repo}/issues/{pr_number}/comments",
            "--input",
            "-",
        ]
        action = "Created sticky comment"

    proc = subprocess.run(cmd, input=payload, text=True, capture_output=True, timeout=30)
    if proc.returncode != 0:
        return CheckResult(
            "gh-sticky-comment",
            "FAIL",
            f"{action} failed (rc={proc.returncode}): {scrub_secrets((proc.stderr or proc.stdout).strip())[:240]}",
        )
    return CheckResult("gh-sticky-comment", "PASS", f"{action} on PR #{pr_number}")
