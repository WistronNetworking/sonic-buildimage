#!/usr/bin/env bash
# Prepare an independent, disposable checkout from the current source commit.
set -euo pipefail

fail() {
    printf 'prepare.sh: %s\n' "$*" >&2
    exit 1
}

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    echo "Usage: $0 BUILD_CHECKOUT"
    echo "Create or resume a dedicated x86_64 build checkout."
    exit 0
fi
[[ $# -eq 1 && -n $1 ]] || fail "Usage: $0 BUILD_CHECKOUT"
[[ $(uname -m) == x86_64 ]] || fail "This entry point requires an x86_64 build host."

source_root=$(git -C "$(dirname -- "$0")" rev-parse --show-toplevel)
revision=$(git -C "$source_root" rev-parse HEAD)
build_root=$(realpath -m -- "$1")
base_key=sonic.x86BuildBase
prepared_ref=refs/sonic/x86-prepared
[[ $build_root != "$source_root" && $build_root != "$source_root/"* ]] ||
    fail "Choose a build checkout outside the source checkout."

if [[ ! -e $build_root ]]; then
    git clone --no-checkout -- "$source_root" "$build_root"
    git -C "$build_root" switch --detach "$revision"
    if origin=$(git -C "$source_root" remote get-url origin 2>/dev/null); then
        git -C "$build_root" remote set-url origin "$origin"
    fi
    git -C "$build_root" config --local "$base_key" "$revision"
fi

[[ -d $build_root/.git ]] || fail "The build checkout must be a standalone clone."
cd "$build_root"
[[ $(git config --local --get "$base_key" || true) == "$revision" ]] ||
    fail "This directory was not created for this source revision. Choose a new path."
exec 9>.git/sonic-x86-prepare.lock
flock -n 9 || fail "Preparation is already running in $build_root."

if git show-ref --verify --quiet "$prepared_ref" &&
   git merge-base --is-ancestor "$prepared_ref" HEAD; then
    printf 'x86 build checkout is ready at %s\n' "$build_root"
    exit 0
fi

# Recover if the final local commit completed before the prepared ref was set.
if [[ $(git rev-parse HEAD) != "$revision" ]]; then
    if [[ $(git rev-parse --verify HEAD^ 2>/dev/null || true) == "$revision" &&
          $(git log -1 --format=%s) == "Prepare Wistron x86 build checkout" ]]; then
        git update-ref "$prepared_ref" HEAD
        printf 'x86 build checkout is ready at %s\n' "$build_root"
        exit 0
    fi
    fail "The build checkout has moved from its preparation commit. Choose a new path."
fi

workflow=wistron_patches/x86-build-workflow.patch
if ! git apply --index --reverse --check "$workflow" 2>/dev/null; then
    git apply --index --whitespace=error-all "$workflow"
fi
make init
./apply_patches.sh

# Commit the SWSS recipe and all restored source references for the package cache.
git -C src/sonic-swss add -- debian/rules
if ! git -C src/sonic-swss diff --cached --quiet; then
    git -C src/sonic-swss -c user.name='SONiC Build' -c user.email=sonic-build@local \
        -c commit.gpgsign=false commit -m 'Apply SWSS build jobs patch'
fi

shopt -s globstar nullglob
for archive in wistron_patches/x86-submodules/**/*.patch; do
    path=${archive#wistron_patches/x86-submodules/}
    git add -- "${path%.patch}"
done

git diff --exit-code
git diff --cached --check
git -c user.name='SONiC Build' -c user.email=sonic-build@local \
    -c commit.gpgsign=false commit -m 'Prepare Wistron x86 build checkout'
git update-ref "$prepared_ref" HEAD
printf 'x86 build checkout is ready at %s\n' "$build_root"
