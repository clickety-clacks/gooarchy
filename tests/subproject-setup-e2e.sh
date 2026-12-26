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
