#!/usr/bin/env bash
# Run on a submission client with org-e2e configured. Pass the platform and
# optional evidence directory, e.g. macos /tmp/setup-results.
set -euo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
platform=${1:-linux}
evidence=$(mktemp -d "${2:-$tmp}/setup-e2e.XXXXXXXX")
evidence=$(cd -- "$evidence" && pwd)
git clone --quiet --local --no-checkout "$root" "$tmp/checkout"
cd "$tmp/checkout"
revision=$(git -C "$root" rev-parse HEAD)
git checkout --quiet --detach "$revision"
# Before the native profiles land together, select their locally fetched
# revision with GOOARCHY_REVISION. Afterward a regular checkout supplies them.
if [[ -n ${GOOARCHY_REVISION:-} ]] || git cat-file -e HEAD:tests/e2e/distro/run 2>/dev/null; then
    source_commit=$(git -C "$root" rev-parse "${GOOARCHY_REVISION:-HEAD}^{commit}")
    export GOOARCHY_REVISION=$source_commit
    (
        unset GOOARCHY_TEST_IMAGE GOOARCHY_VM_IMAGE_SHA256 GOOARCHY_VM_SSH_PORT
        tools/setup-subproject
    )
    for harness in org-e2e ask/org-e2e system-tools/org-e2e; do
        test -x "$harness/run"
        test -s "$harness/journey.sh"
    done
    test -s system-tools/org-e2e/native-input.tar
    # The System Tools build script reads the source commit from Git.
    mkdir "$tmp/system-tools"
    tar -xOf system-tools/org-e2e/native-input.tar source.tar | tar -xf - -C "$tmp/system-tools"
    if [[ ! -d "$tmp/system-tools/.git" ]]; then
        echo 'Generated System Tools source is missing its Git repository.' >&2
        exit 1
    fi
    test "$(git -C "$tmp/system-tools/system-tools" rev-parse --verify HEAD)" = "$source_commit"
    test "$(git -C "$tmp/system-tools" rev-parse --is-shallow-repository)" = true
    test -z "$(git -C "$tmp/system-tools" remote)"
    test ! -s "$tmp/system-tools/.git/objects/info/alternates"
    git -C "$tmp/system-tools" fsck --full
    echo "Staged System Tools source resolved $source_commit."
    test -z "$(git status --porcelain --untracked-files=all)"
    echo "Checkout setup prepared all three roots without VM settings and kept Git clean."

    # Configure the VM profiles at the same roots for the selected fixture.
    tools/setup-subproject . distro
    tools/setup-subproject ask
    "$root/tests/check-ask-source.sh" ask/org-e2e/native-input.tar "$source_commit"
    test -z "$(git status --porcelain --untracked-files=all)"
    mkdir "$tmp/distro"
    tar -xOf org-e2e/native-input.tar source.tar | tar -xf - -C "$tmp/distro"
    test "$(git -C "$tmp/distro" rev-parse HEAD)" = "$source_commit"
    test "$(git -C "$tmp/distro" rev-parse --is-shallow-repository)" = false
    git -C "$root" rev-list "$source_commit" | sort > "$tmp/expected-history"
    git -C "$tmp/distro" rev-list HEAD | sort > "$tmp/staged-history"
    cmp "$tmp/expected-history" "$tmp/staged-history"
    echo "Checkout setup staged all three harnesses and complete Distro history."
fi
export GOOARCHY_REVISION=$revision

# A working-tree copy would run this failure in place of the product assertions.
native=tests/install-git-preflight-test.sh
printf '#!/bin/sh\nexit 43\n' > "$native"
project=components/installer/preflight
tools/setup-subproject "$project" -- bash "$native"
harness=$project/org-e2e
mv "$harness/journey.sh" "$tmp/original"
cat > "$harness/journey.sh" <<'JOURNEY'
#!/usr/bin/env bash
set -eu
test "$(cat "$ORG_E2E_INPUTS/custom.txt")" = 'preflight fixture'
echo 'Customized preflight journey started.'
JOURNEY
cat "$tmp/original" >> "$harness/journey.sh"
cp "$harness/journey.sh" "$tmp/custom"
echo 'preflight fixture' > "$harness/inputs/custom.txt"
tools/setup-subproject "$project" -- bash "$native"
cmp "$tmp/custom" "$harness/journey.sh"

sh "$harness/run" "$platform" --out "$evidence"
logs=("$evidence"/run-*/output.log)
if [[ $platform == linux ]]; then
    logs=("$evidence"/run-*/verify.log)
fi
tr -d '\r' < "${logs[0]}" > "$tmp/run.log"
grep -aFq 'Customized preflight journey started.' "$tmp/run.log"
grep -aFq "Native source $revision" "$tmp/run.log"
grep -aFq 'Gooarchy Git preflight checks passed.' "$tmp/run.log"
