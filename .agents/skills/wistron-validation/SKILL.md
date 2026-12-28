---
name: wistron-validation
description: Choose and run validation for a change in this repository, including the Wistron regression tests in tests/, quick static checks, and component or image builds, and report the results with the test scope. Use it before committing or when asked to verify a change.
---

# Wistron validation

Validate in this order and stop when you have enough evidence for the change:
quick checks, then regression tests, then a component build, then an image
build, then hardware.

## 1. Quick checks (always)
- `git diff --check`
- Shell scripts: `bash -n <script>`
- Python: `python3 -m py_compile <file>`

## 2. Wistron regression tests
The tests use Python unittest and the standard library only. Run them with
unittest, not pytest: pytest is not installed on the build hosts, and you
must not install packages to run these tests. Run them from the repository
root:

| Test | Run it when you change | Notes |
|---|---|---|
| tests/test_wistron_gpio.py | SFP GPIO code (sonic_platform/sfp.py) | Mocked sysfs |
| tests/test_wistron_thermal.py | thermal, thermal_actions, thermal_infos, chassis power_down, wistron_cpld.c | Mocked hardware. The C harness test is skipped without `cc` |
| tests/test_wistron_ztp.py | sonic-ztp patches, ztp_workaround, apply_patches.sh | Needs Bash and the pinned src/sonic-ztp submodule, or set SONIC_ZTP_SOURCE. Errors if src/sonic-ztp is missing; skipped if the pinned commit is not found |

    python3 -m unittest discover -s tests -p 'test_wistron_gpio.py' -v
    python3 -m unittest discover -s tests -p 'test_wistron_thermal.py' -v
    python3 -m unittest discover -s tests -p 'test_wistron_ztp.py' -v

- Run the ZTP tests on Linux or WSL. They use Bash, chmod, and Unix tools.
- Before running the ZTP tests, check `git submodule status src/sonic-ztp`.
  A leading `-` means it is not initialized, and the tests will error.
- A skipped test is not a pass. Report it with the reason.
- An error is not a pass either. When you run several test files together,
  report the result of each file. Do not report only the tests that passed.
- Tests load class bodies from several SKUs. When you change shared
  behavior, make sure every SKU the test covers still passes.

## 3. Builds (when needed)
Run builds only on a Linux build host that has Docker. A first build takes
hours and about 300 GB of disk space. Ask before you start one.

- Initial setup: `make init`, `./apply_patches.sh`, then
  `make configure PLATFORM=marvell-prestera PLATFORM_ARCH=arm64`
- Image: `make NOJESSIE=1 NOSTRETCH=1 NOBUSTER=1 NOBULLSEYE=1
  SONIC_BUILD_JOBS=<n> target/sonic-marvell-prestera-arm64.bin`
- Single target: `make target/<path>`. Use `make list` to show the targets.
- If a change does not take effect in an incremental build, rebuild the
  affected package or wheel. make can reuse old artifacts.

## 4. Hardware
- Run hardware steps only with explicit approval and a confirmed test setup.
  See "Hardware safety" in AGENTS.md.
- Test a SKU-specific change on the hardware of each affected SKU. Write
  "not tested" for a SKU only when no DUT for that SKU is available.
- Record the SKU, board, image version, and kernel version.

## 5. Report
- The test steps: the commands that were run.
- The result before the change and the result after the change, with
  pass, fail, or skip counts.
- Hardware: each affected SKU with its board, image version, and kernel,
  or "not tested, no DUT available".
- What was not validated, such as builds, hardware, or other SKUs, and why.
- Use this as the Validation section of the commit message, in the
  Steps / Before / After / Hardware layout from AGENTS.md.
