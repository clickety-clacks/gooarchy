#!/usr/bin/env bash
# Exercise the contributor build on a Linux submission client with org-e2e.
set -euo pipefail

root=$(cd -- "$(dirname -- "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
git clone -q --local --no-checkout "$root" "$tmp/checkout"
cd "$tmp/checkout"
git checkout -q --detach "$(git -C "$root" rev-parse HEAD)"

component=components/preflight-check
entry=$component/tests/e2e/run
mkdir -p "$(dirname "$entry")"
cat > "$entry" <<'NATIVE'
#!/usr/bin/env bash
set -eu
bash tests/install-git-preflight-test.sh
echo 'Declared component ran its installer preflight assertions.'
NATIVE
chmod +x "$entry"
git add "$entry"
git -c user.name='Test contributor' -c user.email='test@example.invalid' \
    commit -qm 'Declare the preflight component journey'
revision=$(git rev-parse HEAD)
printf '#!/bin/sh\nexit 43\n' > "$entry"

unset GOOARCHY_REVISION GOOARCHY_TEST_IMAGE GOOARCHY_VM_IMAGE_SHA256 GOOARCHY_VM_SSH_PORT
make check
harness=$component/org-e2e
test -x "$harness/run"
test -s "$harness/native-input.tar"

# Run the generated adapter against its packaged inputs in an empty workspace.
work=$tmp/work
mkdir "$work"
cp -R "$harness/." "$work/"
(cd "$work" && ORG_E2E_WORK=$work ORG_E2E_INPUTS=$work/inputs bash journey.sh) | tee "$tmp/result"
grep -Fxq "Native source $revision" "$tmp/result"
grep -Fxq 'Declared component ran its installer preflight assertions.' "$tmp/result"
