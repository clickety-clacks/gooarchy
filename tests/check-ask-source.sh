#!/usr/bin/env bash
# Compare the generated Ask bundle with the selected commit in this checkout.
set -euo pipefail

bundle=${1:?expected a generated native-input.tar}
revision=$(git rev-parse --verify "${2:?expected a source revision}^{commit}")
source_dir=$(mktemp -d)
trap 'rm -rf -- "$source_dir"' EXIT
tar -xOf "$bundle" source.tar | tar -xf - -C "$source_dir"

# The native Cargo build looks up its revision from inside system-tools.
tools_dir=$source_dir/system-tools
if [[ ! -d "$source_dir/.git" ]]; then
    echo 'Generated Ask source is missing its Git repository.' >&2
    exit 1
fi
test "$(git -C "$tools_dir" rev-parse --verify HEAD)" = "$revision"
test "$(git -C "$tools_dir" rev-parse --is-shallow-repository)" = true
test -z "$(git -C "$tools_dir" remote)"
test ! -s "$source_dir/.git/objects/info/alternates"
git -C "$tools_dir" fsck --full

calculator=tests/ask-calculator-e2e.py
if git cat-file -e "$revision:$calculator" 2>/dev/null; then
    git show "$revision:$calculator" | cmp - "$source_dir/$calculator"
    echo 'Calculator journey matches the selected commit.'
else
    test ! -e "$source_dir/$calculator"
    echo 'Selected commit has no calculator journey.'
fi
echo "Staged system-tools checkout resolved $revision."
