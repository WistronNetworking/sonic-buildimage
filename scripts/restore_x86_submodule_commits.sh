#!/usr/bin/env bash
# Recreate the Wistron commits on top of the published submodule revisions.
set -euo pipefail

root=$(git rev-parse --show-toplevel)
patch_dir="$root/wistron_patches/x86-submodules"
shopt -s globstar nullglob

for patch in "$patch_dir"/**/*.patch; do
    path=${patch#"$patch_dir/"}
    path=${path%.patch}
    module="$root/$path"
    read -r header expected _ < "$patch"
    if [[ "$header" != From || ! "$expected" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Invalid commit header in $patch" >&2
        exit 1
    fi

    if [[ "$(git -C "$module" rev-parse --show-toplevel)" != "$module" ]]; then
        echo "Submodule $path is not initialized. Run make init." >&2
        exit 1
    fi
    current=$(git -C "$module" rev-parse HEAD)
    if [[ "$current" == "$expected" ]]; then
        continue
    fi

    base=$(git -C "$root" rev-parse "HEAD:$path")
    if [[ "$current" != "$base" || -n "$(git -C "$module" status --porcelain --untracked-files=no)" ]]; then
        echo "Submodule $path must have a clean checkout of $base to apply its Wistron patch." >&2
        exit 1
    fi

    # Preserve the original SHA used by the package cache. The archived commits
    # have the same author and committer identity and timestamp.
    if (
        cd "$module"
        if [[ -e "$(git rev-parse --git-path rebase-apply)" ]]; then
            echo "Finish the current git am in $path before running make init." >&2
            exit 1
        fi
        if ! git -c user.name=samurai -c user.email=samurai@local \
                -c core.hooksPath=/dev/null -c apply.whitespace=nowarn \
                -c mailinfo.scissors=false -c am.keepcr=true -c am.messageid=false \
                am --committer-date-is-author-date --no-gpg-sign --no-3way "$patch"; then
            git am --abort
            exit 1
        fi
        test "$(git rev-parse HEAD)" = "$expected"
    ); then
        printf 'Restored Wistron commit %s in %s\n' "$expected" "$path"
    else
        echo "Could not recreate Wistron commit $expected in $path." >&2
        exit 1
    fi
done
