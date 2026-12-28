---
name: wistron-patch
description: Create, update, or verify a patch in wistron_patches/ for any change outside the direct-edit paths in AGENTS.md, including main-repo files and submodules such as src/sonic-swss, src/sonic-ztp, and src/sonic-linux-kernel. Do not use it for direct-edit paths such as Wistron platform code or device/wistron.
---

# Wistron patch workflow

The change boundary is defined in AGENTS.md. Use this skill only when the
target file is not on the direct-edit list.

## 1. Locate the change
- Find the file to change and the repository it belongs to: the main repo or
  a submodule (`git submodule status <path>`).
- Search the active patches first: `grep -l '<path>' wistron_patches/*.patch
  wistron_patches/ztp_workaround/*.patch`.
  - If a patch already touches the same file for the same purpose, update
    that patch. Do not add a second patch that overlaps it.
- Check whether the fix already exists in committed source or upstream. If
  it does, no patch is needed, or use an upstream backport (see AGENTS.md).
- Search the sonic-net repositories for a precedent: an upstream PR or
  commit that fixes the same problem in a newer branch or another
  platform. Follow the upstream approach, and cherry-pick it when you can
  instead of writing a new patch.
- Do not re-enable patches from wistron_patches/attic/. Read
  wistron_patches/attic/README.md to understand why they were retired.

## 2. Choose the patch set
- Regular patch: `wistron_patches/NNNN-<component>-<short-description>.patch`.
  Use the next free four-digit number. apply_patches.sh applies regular
  patches in file-name order, so the number decides the order.
- ZTP-only workaround: put it in `wistron_patches/ztp_workaround/` and add it
  to `ZTP_PATCH_FILES` in apply_patches.sh. ZTP patches are applied only with
  `-z`, after the regular patches.

## 3. Create the patch
- Start from a clean, applied tree: the submodules are at their pinned
  commits and `./apply_patches.sh` has already run, so earlier patches are
  present.
- Edit the source, then generate the diff from the repository root. Paths
  must be relative to the root, because apply_patches.sh runs `patch -p1`
  from there:
  - Submodule file: `git -C src/<sub> diff --src-prefix=a/src/<sub>/
    --dst-prefix=b/src/<sub>/ > wistron_patches/NNNN-...patch`
  - Main-repo file: `git diff -- <path> > wistron_patches/NNNN-...patch`
- Optional: put a short description above the first `diff --git` line,
  explaining what the patch does and why. See
  0033-es1227-54ts-p2-dts.patch for an example.
- Restore the source with `git -C src/<sub> checkout -- <files>` or
  `git checkout -- <files>`, so the patch becomes the only copy of the change.

## 4. Verify
- Fresh tree: `./apply_patches.sh` (add `-z` for ZTP patches) applies every
  patch and prints `[SUCCESS] DONE` for the new patch.
- Idempotent: run `./apply_patches.sh` again. The new patch must print
  `[INFO] SKIP: ... (Already applied)`.
- ZTP only: `./apply_patches.sh ZTP=no` must revert it.
- `find . -name '*.rej' -o -name '*.orig'` must return nothing new.
- Run the related tests (see the `wistron-validation` skill). If the change
  touches the ZTP workaround, always run tests/test_wistron_ztp.py.

## 5. Report
- List the patch files and the target files each one changes.
- Say which verification steps passed and which were not run.
- Restore the working tree before you commit, so only the patch and any
  apply_patches.sh change are committed.
