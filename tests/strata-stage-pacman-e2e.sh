#!/bin/bash
# Run the installer's Strata stage (install/packaging/strata.sh) the way install.sh runs it, with
# real makepkg and pacman against the pinned AUR recipe, and check what it leaves installed:
#   - a build that fails (a corrupt Strata release tarball) leaves the installed packages unchanged;
#   - strata-bin is installed from the pinned recipe, as a dependency, and every package the stage
#     added is a dependency that something needs; removing exactly those packages restores the
#     system as it was.
# Pass another revision's install/ directory (for example the base branch's) to run its stage on the
# same system too: both must add the same packages, at the same versions, with the same reasons.
# It installs packages and adds a build user, so run it as root only in a disposable Arch container
# with network access (AUR, GitHub releases and the Arch mirrors).
set -euo pipefail
for tool in pacman makepkg sudo git; do
  command -v "$tool" >/dev/null || { echo "This journey needs $tool from a disposable Arch environment." >&2; exit 2; }
done
[[ $(id -u) == 0 ]] || { echo 'Run this journey as root in a disposable Arch container.' >&2; exit 2; }

repo=$(cd "$(dirname "$0")/.." && pwd)
install_dirs=("$repo/install")
for dir; do install_dirs+=("$(cd "$dir" && pwd)"); done
source "$repo/install/sources.conf"
source "$repo/install/helpers/logging.sh" # package_manifest: name version explicit|dependency

builder=gooarchy-strata-e2e
id -u "$builder" >/dev/null 2>&1 || useradd -m "$builder"
printf '%s ALL=(ALL) NOPASSWD: ALL\n' "$builder" >/etc/sudoers.d/gooarchy-strata-e2e
root=$(mktemp -d)
chmod 755 "$root"
evidence=${STRATA_E2E_EVIDENCE:-$root/evidence}
mkdir -p "$evidence"
trap 'rm -rf -- "$root" /etc/sudoers.d/gooarchy-strata-e2e' EXIT

fail() {
  echo "FAIL [$scenario]: $*" >&2
  [[ -f $evidence/$scenario.log ]] && { echo "--- $scenario.log" >&2; tail -n 60 "$evidence/$scenario.log" >&2; }
  exit 1
}

# stage INSTALL_DIR NAME [VAR=VALUE...]: run INSTALL_DIR's strata.sh through the installer's own
# run_logged, as the build user, with its own state and build directories.
stage() {
  local install=$1 name=$2 home=$root/$2
  shift 2
  mkdir -p "$home"
  chown "$builder" "$home"
  sudo -u "$builder" env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/bin HOME="$home" LANG=C.UTF-8 \
    GOOARCHY_PATH="$(dirname "$install")" GOOARCHY_INSTALL="$install" \
    GOOARCHY_STATE="$home/state" GOOARCHY_BUILD="$home/build" "$@" \
    bash -eEo pipefail -c 'mkdir -p "$GOOARCHY_STATE"
      source "$GOOARCHY_INSTALL/helpers/logging.sh"
      start_install_log
      run_logged "$GOOARCHY_INSTALL/packaging/strata.sh"' >"$evidence/$name.log" 2>&1
}

package_manifest >"$evidence/baseline.txt"
echo "Baseline: $(wc -l <"$evidence/baseline.txt") packages installed."

# 1. A failed build changes nothing. makepkg uses a source file already in SRCDEST, so a corrupt
# release tarball there fails the recipe's checksum after the stage has checked out the pin.
corrupt=$root/corrupt-sources
mkdir -p "$corrupt"
echo 'not the Strata release' >"$corrupt/strata-0.20.1-x86_64-unknown-linux-gnu.tar.gz"
chown -R "$builder" "$corrupt"
for i in "${!install_dirs[@]}"; do
  scenario=failed-build-$i
  install=${install_dirs[$i]}
  if stage "$install" "$scenario" SRCDEST="$corrupt"; then
    fail "the stage from $install succeeded with a corrupt Strata release tarball"
  fi
  grep -q 'FAILED' "$evidence/$scenario.log" || fail "the stage did not fail on the tarball's checksum"
  grep -q 'packaging/strata.sh failed' "$evidence/$scenario.log" || fail "run_logged did not report the failed step"
  package_manifest >"$evidence/$scenario-after.txt"
  diff -u "$evidence/baseline.txt" "$evidence/$scenario-after.txt" >&2 ||
    fail "the failed build changed the installed packages"
  echo "Failed build $i ($install): bad checksum, installed packages unchanged."
done

# 2. Each revision's stage installs strata-bin from the pin and only what it needs.
for i in "${!install_dirs[@]}"; do
  scenario=stage-$i
  install=${install_dirs[$i]}
  stage "$install" "$scenario" || fail "the Strata stage from $install failed"
  package_manifest >"$evidence/$scenario-after.txt"
  comm -13 "$evidence/baseline.txt" "$evidence/$scenario-after.txt" >"$evidence/$scenario-added.txt"
  if comm -23 "$evidence/baseline.txt" "$evidence/$scenario-after.txt" | grep .; then
    fail "the stage removed or changed packages that were already installed"
  fi

  recipe=$root/$scenario/build/strata-bin
  [[ $(sudo -u "$builder" git -C "$recipe" rev-parse HEAD) == "$GOOARCHY_STRATA_REF" ]] || fail "the recipe is not at the pin"
  [[ $(sudo -u "$builder" git -C "$recipe" remote get-url origin) == "$GOOARCHY_STRATA_AUR" ]] || fail "the recipe is not from the AUR"
  pinned=$(sed -n 's/^pkgver=//p' "$recipe/PKGBUILD")-$(sed -n 's/^pkgrel=//p' "$recipe/PKGBUILD")
  grep -qx "strata-bin $pinned dependency" "$evidence/$scenario-added.txt" ||
    fail "strata-bin $pinned was not installed as a dependency"
  [[ $(pacman -Qqo /usr/bin/strata) == strata-bin ]] || fail "/usr/bin/strata does not belong to strata-bin"
  IFS=$'\t' read -r name source rev version _ <"$root/$scenario/state/builds.tsv"
  [[ "$name $source $rev $version" == "strata-bin $GOOARCHY_STRATA_AUR $GOOARCHY_STRATA_REF $pinned" ]] ||
    fail "the build record does not name the pinned recipe: $name $source $rev $version"
  if grep -v ' dependency$' "$evidence/$scenario-added.txt"; then
    fail "the stage installed packages explicitly"
  fi
  mapfile -t added < <(cut -d' ' -f1 "$evidence/$scenario-added.txt")
  if pacman -Qdtq | grep -Fxf <(printf '%s\n' "${added[@]}" | grep -vx strata-bin); then
    fail "the stage left packages that nothing needs"
  fi
  echo "Stage $i ($install): strata-bin $pinned from AUR ${rev:0:12}, ${#added[@]} packages added, all as dependencies."

  pacman -R --noconfirm "${added[@]}" >"$evidence/$scenario-remove.log"
  package_manifest >"$evidence/$scenario-restored.txt"
  diff -u "$evidence/baseline.txt" "$evidence/$scenario-restored.txt" >&2 ||
    fail "removing the added packages did not restore the system"
  if ((i > 0)); then
    diff -u "$evidence/stage-$i-added.txt" "$evidence/stage-0-added.txt" >&2 ||
      fail "stage $i ($install) and stage 0 added different packages, versions or reasons"
    echo "Stage $i and stage 0 added the same packages, versions and reasons ($(sha256sum <"$evidence/stage-0-added.txt" | cut -c1-16))."
  fi
done
