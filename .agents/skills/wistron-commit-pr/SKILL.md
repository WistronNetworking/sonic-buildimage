---
name: wistron-commit-pr
description: Write or review commit messages and pull request titles and bodies for this repository using the team format ([FUNCTION][sku] title with Issue, Solution, and Validation sections). Use it when committing, amending a message, or preparing a PR.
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
Format: `[<FUNCTION>][<sku>] <Summary>`.

| Change | Title |
|---|---|
| SKU-specific platform code | `[THERMAL][es1227_36ts_p,es2227_54ts_p] <Summary>` |
| Change that applies to every SKU, such as a shared patch | `[ZTP][all] <Summary>`, `[SWSS][all] <Summary>` |
| Build fix | `[BUILD][all] <Summary>` |
| Upstream backport | `[BUILD][all] Backport <what> (sonic-net#NNNNN)` |
| New platform port | `[PLATFORM][6512_32r] <Summary>` |

- FUNCTION: one uppercase tag for the main function or component. Pick a
  name that a reviewer would search for, such as THERMAL, PSU, or ZTP.
- sku: if the change is in SKU-specific code, list every affected SKU,
  even if that is all of them. Use `all` only when the change is not tied to
  a SKU.
- List SKUs in this order: es1227_36ts_p, es1227_54ts, es1227_54ts_p2,
  es2227_54ts, es2227_54ts_p, 6512_32r, sw_to3200k.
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
    - <Command or test>: <result>
    - <SKU> on <board> (<image version>, kernel <version>): <result>
    - <SKUs> were not tested on hardware.

    Signed-off-by: Name <name@wistron.com>

- For a patch-based change, name the patch file in Solution.
- Commit with `git commit -s`. Do not type the Signed-off-by line by hand.
  Check that it appears exactly once.

## 4. Check before committing
- [ ] The title matches
      `^\[[A-Z0-9_]+\]\[(all|[a-z0-9_]+(,[a-z0-9_]+)*)\] [A-Z]`, with no
      "(#NN)" and no trailing period.
- [ ] There is no [WISTRON] tag.
- [ ] Underlines are 5, 8, and 10 dashes.
- [ ] Validation says what was not tested.
- [ ] The commit contains only one logical change.

## 5. Pull request
- Branch: `dev-202511-<topic>`. Base: 202511, unless the PR is stacked.
- Use the commit title as the PR title.
- Body: for Wistron platform and patch changes, copy Issue, Solution, and
  Validation. For build fixes, SAI updates, and upstream backports, use
  .github/pull_request_template.md.
- Show the title and body to the user. Do not push or open the PR without
  explicit approval.
