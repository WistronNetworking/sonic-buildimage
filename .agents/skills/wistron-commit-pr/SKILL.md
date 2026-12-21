---
name: wistron-commit-pr
description: Write or review commit messages and pull request titles and bodies for this repository using the Wistron format ([WISTRON][scope] title with Issue, Solution, and Validation sections). Use it when committing, amending a message, or preparing a PR.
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
| Change | Title |
|---|---|
| SKU-specific platform code | `[WISTRON][es1227_36ts_p,es2227_54ts_p] <Summary>` |
| Wistron change to a component, usually a patch | `[WISTRON][ZTP] <Summary>`, `[WISTRON][SWSS] <Summary>` |
| Not Wistron-specific build fix | `[BUILD] <Summary>` |
| Upstream backport | `[BUILD] Backport <what> (sonic-net#NNNNN)` |

- List SKUs in this order: es1227_36ts_p, es1227_54ts, es1227_54ts_p2,
  es2227_54ts, es2227_54ts_p.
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
- [ ] The title matches `^\[[A-Z0-9_]+\](\[[^]]+\])* [A-Z]`, with no "(#NN)"
      and no trailing period.
- [ ] Scope uses lowercase SKU names with underscores and commas only.
- [ ] Underlines are 5, 8, and 10 dashes.
- [ ] Validation says what was not tested.
- [ ] The commit contains only one logical change.

## 5. Pull request
- Branch: `dev-202511-<topic>`. Base: 202511, unless the PR is stacked.
- Use the commit title as the PR title.
- Body: for Wistron changes, copy Issue, Solution, and Validation. For
  [BUILD], [SAI], and backports, use .github/pull_request_template.md.
- Show the title and body to the user. Do not push or open the PR without
  explicit approval.
