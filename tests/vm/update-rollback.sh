#!/bin/bash
# A failed gooarchy update on a local Scottland pin must put Wayfire, Scottland and Sunlight back
# together, using the real pacman. Boots a fresh Arch cloud guest through tests/vm/run.sh, builds
# gooarchy-update from this checkout inside it and runs tests/vm/update-rollback-guest.sh there.
#
#   tests/vm/update-rollback.sh [CONTROL_REVISION]
#
# CONTROL_REVISION (optional) is an earlier commit in this checkout's history whose
# gooarchy-update is run against the same fixture afterwards; its result is recorded as a control.
# Runs in about 2 CPUs and a 3.5 GiB guest: set GOOARCHY_VM_MEMORY and GOOARCHY_VM_CPUS to fit
# the allocation. Results: GOOARCHY_VM_DIR/artifacts/<time>/ (update-rollback.log, evidence/).
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "$here/run.sh"
control=${1:-}
if [[ -n $control ]]; then
  control=$(git -C "$repo" rev-parse --verify --end-of-options "$control^{commit}")
fi
rm -f "$run/artifacts"
trap cmd_stop EXIT
cmd_boot
copy_checkout
out=$(artifacts)
status=0
guest "cd ~/gooarchy && bash tests/vm/update-rollback-guest.sh $control" 2>&1 |
  tee "$out/update-rollback.log" || status=$?
guest 'tar -C ~/update-rollback -cf - evidence' | tar -C "$out" -xf - 2>/dev/null || true
log "artifacts: $out"
exit "$status"
