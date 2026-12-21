# Build SONiC Switch Images

## Description

Following are the instructions on how to build an ONIE compatible
network operating system (NOS) installer image for Wistron network switches.

## Usage

To build SONiC installer image, run the following commands:

```shell
# Enter the source directory
cd sonic-buildimage

# (Optional) Checkout a specific branch. By default, it uses master branch.
git checkout master-mrvl-prestera

# Execute make init once after cloning the repo,
# or after fetching remote repo with submodule updates
time make init

# Execute `apply_patches.sh` for platform specific modifications and issue fixing.
# Usage & options:
# Default: Apply standard patches
./apply_patches.sh
# Enable ZTP workaround patches
./apply_patches.sh -z
# Revert ZTP workaround patches
./apply_patches.sh ZTP=no
# Show help options
./apply_patches.sh -h

# Execute make configure once to configure ASIC
time make configure PLATFORM=marvell-prestera PLATFORM_ARCH=arm64

# Build SONiC image with 3 jobs in parallel.
# Note: You can set this higher, but 3 is a good number for most cases
#       and is well-tested.

time make NOJESSIE=1 NOSTRETCH=1 NOBUSTER=1 NOBULLSEYE=1 SONIC_BUILD_JOBS=8 \
     target/sonic-marvell-prestera-arm64.bin

```

## AI agent configuration

AI coding agents (Codex, Claude Code, Gemini CLI, Cursor, Antigravity) read
the project rules from these files:

| File | Purpose |
|---|---|
| `AGENTS.md` | Single source of truth: change boundary, commit and PR rules |
| `CLAUDE.md` | Imports `AGENTS.md` for Claude Code |
| `.gemini/settings.json` | Makes Gemini CLI load `AGENTS.md` |
| `.agents/skills/` | Skills: `wistron-patch`, `wistron-validation`, `wistron-commit-pr` |
| `.claude/skills` | Symlink to `.agents/skills` for Claude Code |

- Add rules to `AGENTS.md` only. Do not copy them into the other files.
- Windows: enable Developer Mode and clone with
  `git clone -c core.symlinks=true ...`. Otherwise `.claude/skills` becomes
  a plain text file.
- Codex loads `AGENTS.md` only when the project is trusted.
- After you change agent files, check that each tool loads them:
  - Gemini CLI: `/memory show` and `/skills list`
  - Claude Code: `/memory` and `/skills`
  - Codex, Cursor: start a new session and ask the agent to list the
    project rules and skills.
