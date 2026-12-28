---
name: wistron-commit-pr
description: Write or review commit messages and pull request titles and bodies for this repository using the team format ([FUNCTION][platform] title with Issue, Solution, and Validation sections). Use it when committing, amending a message, or preparing a PR.
---

# Wistron commit and PR

The format rules are in AGENTS.md, under "Commit messages" and "Pull
requests". This skill is the procedure for applying them.

## 1. Collect facts
- Run `git diff --cached --stat` and `git diff --cached` to see what will be
  committed.
- Find the affected SKUs from the paths, for example
  sonic-platform-wistron/<sku>/ and device/wistron/<platform>/. Check shared
  code such as common/ separately.
- Get the validation results from the `wistron-validation` skill. Do not
  invent results, hardware runs, or image versions. If you do not know
  something, ask.

## 2. Choose the title
Format: `[<FUNCTION>][<platform>] <Summary>`.

| Change | Title |
|---|---|
| SKU-specific platform code | `[THERMAL][es1227-36ts-p, es2227-54ts-p] <Summary>` |
| Change that applies to every platform, such as a shared patch | `[SWSS][ALL] <Summary>`, `[BUILD][ALL] <Summary>` |
| Change that affects only some platforms, such as an arm64-only build fix or a Prestera SAI update | list them: `[BUILD][es1227-36ts-p, es1227-54ts, es1227-54ts-p2, es2227-54ts, es2227-54ts-p] <Summary>` |
| Upstream backport | `[BUILD][ALL] Backport <what> (sonic-net#NNNNN)`, or list the platforms if it affects only some |
| New platform port | `[PLATFORM][6512-32r] <Summary>` |

- FUNCTION: one uppercase tag for the main function or component. Pick a
  name that a reviewer would search for, such as THERMAL, PSU, or ZTP.
- platform: use the platform name from the Debian package, not the
  directory name. Directory names use underscores; platform names use
  hyphens, for example es1227-54ts-p2.
- If the change applies to all seven platforms, write ALL in uppercase.
  Otherwise list every affected platform, even for build fixes. Do not mix
  ALL with platform names.
- List platforms in this order, separated by a comma and one space:
  es1227-36ts-p, es1227-54ts, es1227-54ts-p2, es2227-54ts, es2227-54ts-p,
  6512-32r, sw-to3200k.
- Write the summary in imperative mood and describe the effect, for example
  "Fix EEPROM block read overflow", not "Update eeprom.py".

## 3. Write the body

    Issue
    -----
    <What fails, on which SKU, with evidence such as log lines. Root cause.>

    Solution
    --------
    - <What changed and why.>
    - <SKUs not changed, and why.>

    Validation
    ----------
    Steps:
    - <command or test>
    Before:
    - <result without this change>
    After:
    - <result with this change>
    Hardware:
    - <SKU> on <board> (<image version>, kernel <version>): <result>
    - <SKU>: not tested, no DUT available.

    Signed-off-by: Name <name@wistron.com>

- For a patch-based change, name the patch file in Solution.
- Test a SKU-specific change on the hardware of each affected SKU. Write
  "not tested" only for SKUs with no DUT available.
- Commit with `git commit -s`. Do not type the Signed-off-by line by hand.
  Check that it appears exactly once.

## 4. Check before committing
- [ ] The title passes this check. The regex alone is not enough: it also
      accepts lowercase `[all]` as a platform and a [WISTRON] tag, so run
      all three parts. No output means the title passes.

      t="$(git log -1 --format=%s)"
      echo "$t" | grep -Eq '^\[[A-Z0-9_]+\]\[(ALL|[a-z0-9]+(-[a-z0-9]+)*(, [a-z0-9]+(-[a-z0-9]+)*)*)\] [A-Z].*[^.]$' || echo "FAIL format"
      case "$t" in "[WISTRON]"*) echo "FAIL [WISTRON]";; esac
      for p in $(echo "$t" | sed -nE 's/^\[[^]]*\]\[([^]]*)\].*/\1/p' | sed 's/, */ /g'); do
        case "$p" in
          ALL|es1227-36ts-p|es1227-54ts|es1227-54ts-p2|es2227-54ts|es2227-54ts-p|6512-32r|sw-to3200k) ;;
          *) echo "FAIL platform: $p";;
        esac
      done

- [ ] The title has no "(#NN)".
- [ ] Underlines are 5, 8, and 10 dashes.
- [ ] Validation has the steps and the before and after results, and says
      what was not tested.
- [ ] The commit contains only one logical change.

## 5. Pull request
- Branch: `dev-202511-<topic>`. Base: 202511, unless the PR is stacked.
- PR title and body:
  - One commit: use the commit title as the PR title and the commit
    message as the PR body.
  - More than one commit: write a PR title that states the purpose or
    effect of the whole PR, in the commit title format. Any body format
    is fine; .github/pull_request_template.md is recommended. Leave the
    Microsoft ADO field and the upstream backport checkboxes empty.
  - In every case, the body must match the final diff. Update it when you
    push new commits.
- Show the title and body to the user. Do not push or open the PR without
  explicit approval.
