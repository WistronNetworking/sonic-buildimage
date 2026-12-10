#!/usr/bin/env python3
"""Fast PR verification runner for Wistron SONiC (202511) GitHub Actions."""

import argparse
import json
from pathlib import Path
import sys

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(DEFAULT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_REPO_ROOT))

from tools.wistron_verify.fast_check import (
    DEFAULT_BASE_BRANCH,
    DEFAULT_REPO,
    find_gh_bin,
    render_fast_pr_summary,
    run_fast_pr_checks,
    upsert_sticky_pr_comment,
)
from tools.wistron_verify.models import worst_status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Wistron SONiC (202511) Fast PR Check")
    parser.add_argument(
        "--mode",
        choices=("local", "upsert-comment"),
        default="local",
        help="local: run fast checks on checkout; upsert-comment: post/update sticky comment",
    )
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    parser.add_argument("--diff-base", default=f"origin/{DEFAULT_BASE_BRANCH}")
    parser.add_argument("--base-branch", default=DEFAULT_BASE_BRANCH)
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--pr-number", type=int, default=None)
    parser.add_argument("--head-sha", default="")
    parser.add_argument("--runner-source", default="local")
    parser.add_argument("--skip-l1", action="store_true")
    parser.add_argument("--summary-file", type=Path, default=None)
    parser.add_argument("--comment-out", type=Path, default=None)
    parser.add_argument("--comment-file", type=Path, default=None)
    parser.add_argument("--gh-bin", default="")
    parser.add_argument("--execute", action="store_true", help="Actually execute gh writes")
    parser.add_argument("--dry-run", action="store_true", help="Preview safely without writing GitHub (default)")
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    execute = bool(args.execute) and not bool(args.dry_run)

    if args.mode == "local":
        results, elapsed = run_fast_pr_checks(
            target_repo=args.repo_root,
            diff_base=args.diff_base,
            tool_repo=DEFAULT_REPO_ROOT,
            skip_l1=args.skip_l1,
        )
        overall = worst_status(results)
        summary_md = render_fast_pr_summary(
            results,
            elapsed_seconds=elapsed,
            pr_number=args.pr_number,
            head_sha=args.head_sha,
            runner_source=args.runner_source,
            base_branch=args.base_branch,
            sticky=False,
        )
        sticky_md = render_fast_pr_summary(
            results,
            elapsed_seconds=elapsed,
            pr_number=args.pr_number,
            head_sha=args.head_sha,
            runner_source=args.runner_source,
            base_branch=args.base_branch,
            sticky=True,
        )
        if args.summary_file:
            args.summary_file.parent.mkdir(parents=True, exist_ok=True)
            with args.summary_file.open("a", encoding="utf-8") as fh:
                fh.write(summary_md)
        if args.comment_out:
            args.comment_out.parent.mkdir(parents=True, exist_ok=True)
            args.comment_out.write_text(sticky_md, encoding="utf-8")

        if args.json:
            print(json.dumps({
                "overall": overall,
                "elapsed_seconds": elapsed,
                "results": [r.to_dict() for r in results],
            }, indent=2))
        else:
            for r in results:
                print(f"[{r.status}] {r.name}: {r.summary}")
            print(f"OVERALL: {overall} ({elapsed:.2f}s)")
        return 1 if overall == "FAIL" else 0

    # upsert-comment mode
    if args.pr_number is None or not args.comment_file or not args.comment_file.is_file():
        print("upsert-comment requires --pr-number and readable --comment-file", file=sys.stderr)
        return 2
    gh_bin = find_gh_bin(args.gh_bin)
    if not gh_bin:
        print("gh CLI not found", file=sys.stderr)
        return 1
    body = args.comment_file.read_text(encoding="utf-8")
    res = upsert_sticky_pr_comment(
        gh_bin,
        repo=args.repo,
        pr_number=args.pr_number,
        body=body,
        execute=execute,
    )
    if args.json:
        print(json.dumps(res.to_dict(), indent=2))
    else:
        print(f"[{res.status}] {res.name}: {res.summary}")
    return 0 if res.status != "FAIL" else 1


if __name__ == "__main__":
    raise SystemExit(main())
