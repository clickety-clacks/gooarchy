#!/bin/bash
# A failed gooarchy update on a local Scottland pin must put Wayfire, Scottland and Sunlight back
# together, using the real pacman. Boots a fresh Arch cloud guest through tests/vm/run.sh, builds
# gooarchy-update from this checkout inside it and runs tests/vm/update-rollback-guest.sh there.
#
#   tests/vm/update-rollback.sh [ROLLBACK_CONTROL [HOLD_CONTROL]]
#
# The optional controls are earlier commits in this checkout's history, run against the same
# fixture afterwards so the checks are known to tell the behaviours apart: ROLLBACK_CONTROL lacks
# the Sunlight restore and must fail to restore the pair; HOLD_CONTROL lacks the Sunlight hold and
# its Arch upgrade must replace the local Sunlight.
# Runs in about 2 CPUs and a 3.5 GiB guest: set GOOARCHY_VM_MEMORY and GOOARCHY_VM_CPUS to fit
# the allocation. Results: GOOARCHY_VM_DIR/artifacts/<time>/ (update-rollback.log, evidence/).
set -euo pipefail
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "$here/run.sh"
controls=()
for revision in "$@"; do
  controls+=("$(git -C "$repo" rev-parse --verify --end-of-options "$revision^{commit}")")
done
rm -f "$run/artifacts"
trap cmd_stop EXIT
cmd_boot
copy_checkout
out=$(artifacts)
status=0
guest "cd ~/gooarchy && bash tests/vm/update-rollback-guest.sh ${controls[*]}" 2>&1 |
  tee "$out/update-rollback.log" || status=$?
guest 'tar -C ~/update-rollback -cf - evidence' | tar -C "$out" -xf - 2>/dev/null || true
log "artifacts: $out"
exit "$status"
