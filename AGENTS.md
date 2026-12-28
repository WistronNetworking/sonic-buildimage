# AGENTS.md - Wistron sonic-buildimage (202511)

Rules for AI coding agents working in this repository. This file is the
single source of truth: CLAUDE.md only points here.

Explicit instructions from the user in the current conversation override this
file.

## Before you start
- Run `git status` and check the current branch. Never overwrite or discard
  changes you did not make.
- Before changing files inside a submodule, check its state with
  `git submodule status <path>`.
- Do not update submodules to the latest remote commit unless you are asked to.
- Do not run destructive commands (`git clean`, `git reset --hard`, removing
  `target/`) without approval.

## Change boundary
Check every file you plan to change against these lists first.

### Direct edits allowed
- platform/marvell-prestera/sonic-platform-wistron/
- platform/marvell-teralynx/sonic-platform-modules-wistron/
- device/wistron/
- platform/marvell-prestera/platform-wistron.mk, platform-wistron.dep
- platform/marvell-teralynx/platform-modules-wistron.mk
- Shared board-registration files:
  - platform/marvell-prestera/platform_arm64.conf
  - platform/marvell-prestera/sonic_fit.its
  - platform/marvell-prestera/one-image.mk
  - platform/marvell-teralynx/one-image.mk
- tests/test_wistron_*.py
- wistron_patches/
- README.wistron.md. Do not edit the upstream README files, such as
  README.md and README.buildsystem.md.
- Build scripts: apply_patches.sh, and Wistron-owned build helpers (new files
  with "wistron" in the name).

### Upstream first
- Before you change upstream code, with a patch or a backport, search the
  sonic-net repositories for an existing fix or a precedent for the same
  problem. Follow the upstream approach, and cherry-pick the upstream
  commit when you can.

### Upstream backports (also allowed)
- `git cherry-pick -x` of a commit already merged in a sonic-net/* repo.
  The title must reference the upstream PR, for example `(sonic-net#31516)`.
- Updating a submodule pointer to a commit that exists in the upstream repo.
- Make no other changes in a backport commit except resolving conflicts.
  Put Wistron-specific changes on top of a backport in a separate patch.

### Everything else: patch only
- Any path not listed above must be changed with a patch in wistron_patches/.
  This applies to main-repo files and submodule files.
  Examples: platform/*/rules.mk, rules/, dockers/, src/<submodule>/,
  Makefile*, slave.mk, build_*.sh, scripts/, CI files.
- Editing source files to create or verify a patch is only an intermediate
  step. Deliver the patch file and restore the source.
- Other vendors' platform directories are not exempt.
- If you are unsure whether a path is on the list, stop and ask.
- Use the `wistron-patch` skill for the workflow.

## Platforms and SKUs
- SKUs and board revisions are different products. Do not assume a change
  for one SKU is correct for another.
- When you change shared code, list the affected SKUs and say which SKUs you
  did not change, and why.
- Code that controls hardware (thermal, GPIO, I2C, CPLD, watchdog, PSU, PoE,
  power down) must handle read and write failures and recover from them.

## Hardware safety
- Writing code that powers down or reboots a board does not give you
  permission to run it.
- Do not run any of these without explicit approval and a confirmed test
  setup: sysfs writes, i2cset, CPLD or register writes, service restarts,
  reboot, power down, flashing or installing an image.

## Validation
- Validate in this order, as far as needed: targeted tests, then a
  component build, then an image build, then hardware.
- Wistron regression tests use Python unittest. pytest is not installed on
  the build hosts; do not install packages to run tests:
  `python3 -m unittest discover -s tests -p 'test_wistron_*.py' -v`
- Record the test steps, the result before the change, and the result
  after the change.
- Test a change to SKU-specific behavior on the hardware of each affected
  SKU. Write "not tested" for a SKU only when no DUT for that SKU is
  available. Hardware tests still need approval (see "Hardware safety").
- Report what you validated, what you did not validate, and every skipped
  or errored test with the reason. Mocked tests do not count as hardware
  validation.
- Use the `wistron-validation` skill to choose tests.

## Commit messages
Title:

    [<FUNCTION>][<platform>] <Imperative summary>

- <FUNCTION> is the function or component the change is about, in
  uppercase. Choose a name that fits, for example THERMAL, PSU, GPIO, SFP,
  LED, EEPROM, WATCHDOG, POE, RTC, ZTP, SWSS, PMON, KDUMP, SAI, BUILD, or
  PLATFORM. Use exactly one function tag.
- <platform> is a comma-separated list of the affected platforms. Use the
  name from the Debian package sonic-platform-<name> (for the Teralynx
  packages, sonic-platform-wistron-<name>):
  es1227-36ts-p, es1227-54ts, es1227-54ts-p2, es2227-54ts, es2227-54ts-p,
  6512-32r, sw-to3200k. Separate names with a comma and one space, and
  list them in that order.
- If the change applies to every platform, write ALL (uppercase) instead
  of the list. Otherwise list every affected platform. For example, a build
  fix that only affects arm64 builds lists the five Prestera platforms.
  Decide by whether the change applies to every platform, not by whether
  it is in SKU-specific code.
- Do not use underscores (the directory-name style), uppercase names
  (ES-1227-54TS-P2), or Chinese punctuation in <platform>. Do not mix ALL
  with platform names.
- Do not add a [WISTRON] tag.
- Put one space after the last `]`. Start with a capitalized imperative
  verb. Do not end with a period.
- Do not add "(#NN)". Squash merge adds it.

Examples:

    [THERMAL][es1227-36ts-p, es1227-54ts-p2] Separate thermal halt from poweroff
    [EEPROM][es1227-36ts-p, es2227-54ts-p] Fix EEPROM block read overflow
    [PLATFORM][6512-32r] Port platform support and HWSKU profiles from 202505
    [BUILD][ALL] Backport telemetry-watchdog lockfile (sonic-net#31516)

Body (wrap at about 72 characters):

    Issue
    -----
    Symptom, evidence such as log lines, and root cause.

    Solution
    --------
    What changed and why. List the SKUs that were not changed and why.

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

- Always commit with `git commit -s`. Include exactly one well-formed
  Signed-off-by line.
- Each heading underline must match the heading length: Issue = 5,
  Solution = 8, Validation = 10.
- Make one logical change per commit.

## Pull requests
- Branch name: `dev-202511-<topic>` in kebab-case. Base branch: 202511,
  unless the PR is stacked on another PR.
- Prefer one commit per PR.
- PR title and body:
  - One commit: use the commit title as the PR title and the commit
    message as the PR body.
  - More than one commit: write a PR title that states the purpose or
    effect of the whole PR, in the commit title format. Any body format
    is fine; .github/pull_request_template.md is recommended. Leave the
    Microsoft ADO field and the upstream backport checkboxes empty.
  - In every case, the body must match the final diff. Update it when you
    push new commits.
- For patch-based changes, name the patch files and confirm that
  apply_patches.sh was verified on a clean checkout.
- Do not push, open, or merge a PR without explicit approval.
- Use the `wistron-commit-pr` skill to write commit messages and PRs.

## Agent configuration
- This file is the single source of truth. Add new rules here, and never
  copy them into CLAUDE.md.
- Skills are in .agents/skills/. .claude/skills is a symlink to that
  directory. If it shows up as a plain file, do not replace it with a copy.
  Report it instead.
