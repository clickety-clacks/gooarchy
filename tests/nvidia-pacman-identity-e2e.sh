#!/bin/bash
# Run the NVIDIA step against real pacman databases to check which installed package it identifies.
# pacman -Q NAME falls back to an installed package that provides NAME, so nvidia-open-dkms answers
# for nvidia-open. Each scenario installs synthetic packages into its own scratch pacman root and
# serves a local [extra] repository from scratch. Run it as root only in a disposable Arch container.
set -euo pipefail
for tool in pacman repo-add bsdtar; do
  command -v "$tool" >/dev/null || { echo "This journey needs $tool from a disposable Arch environment." >&2; exit 2; }
done
[[ $(id -u) == 0 ]] || { echo 'Run this journey as root in a disposable Arch container.' >&2; exit 2; }
GOOARCHY_INSTALL=$(cd "$(dirname "$0")/../install" && pwd)
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
version=620.85.02
other_version=620.76.04
supported='0x10de,0x030000,0x25a2,0'

fail() {
  echo "FAIL [$scenario]: $*" >&2
  for file in run.log reports.log sudo.log setup.log; do
    [[ -f $dir/$file ]] && { echo "--- $file" >&2; cat "$dir/$file" >&2; }
  done
  exit 1
}

# Build a minimal package: NAME VERSION [PROVIDES... | conflict:NAME...].
make_package() {
  local out=$1 name=$2 pkgver=$3 provided build
  shift 3
  build=$root/build/$name-$pkgver
  mkdir -p "$build" "$out"
  {
    printf 'pkgname = %s\npkgbase = %s\npkgver = %s\npkgdesc = Gooarchy NVIDIA identity fixture\n' "$name" "$name" "$pkgver"
    printf 'url = https://example.invalid\nbuilddate = 0\npackager = Gooarchy tests\nsize = 1024\narch = any\nlicense = custom\n'
    for provided; do
      case $provided in
        conflict:*) printf 'conflict = %s\n' "${provided#conflict:}" ;;
        *) printf 'provides = %s\n' "$provided" ;;
      esac
    done
  } >"$build/.PKGINFO"
  (cd "$build" && bsdtar -czf "$out/$name-$pkgver-any.pkg.tar.gz" .PKGINFO)
}

# The Arch packages' names and Provides, at a chosen version.
nvidia_package() {
  case $2 in
    nvidia-utils) make_package "$1" nvidia-utils "$3" ;;
    nvidia-open-dkms) make_package "$1" nvidia-open-dkms "$3" NVIDIA-MODULE nvidia-dkms nvidia-open ;;
    nvidia-open) make_package "$1" nvidia-open "$3" NVIDIA-MODULE ;;
    # A legacy-branch utilities package that stands in for nvidia-utils without a kernel module.
    nvidia-580xx-utils) make_package "$1" nvidia-580xx-utils "$3" nvidia-utils conflict:nvidia-utils ;;
  esac
}

# new_scenario NAME "INSTALLED name=version ..." "REPOSITORY name=version ..."
new_scenario() {
  scenario=$1
  dir=$root/$scenario
  mkdir -p "$dir"/{root,db,cache,repo,local,hooks}
  cat >"$dir/pacman.conf" <<CONF
[options]
RootDir = $dir/root
DBPath = $dir/db
CacheDir = $dir/cache
LogFile = $dir/pacman.log
HookDir = $dir/hooks
Architecture = auto
SigLevel = Never
LocalFileSigLevel = Never

[extra]
Server = file://$dir/repo
CONF
  local entry
  for entry in $3; do nvidia_package "$dir/repo" "${entry%%=*}" "${entry#*=}"; done
  repo-add -q "$dir/repo/extra.db.tar.gz" "$dir"/repo/*.pkg.tar.gz
  for entry in $2; do nvidia_package "$dir/local" "${entry%%=*}" "${entry#*=}"; done
  pacman --config "$dir/pacman.conf" -Sy >/dev/null
  pacman --config "$dir/pacman.conf" -U --noconfirm "$dir"/local/*.pkg.tar.gz >/dev/null
}

query() { pacman --config "$dir/pacman.conf" "$@"; }

# Run the installer's NVIDIA step on a supported GPU with no kernels, using the scenario's
# databases through the real pacman binary. sudo only records, so any package transaction shows.
run_step() {
  status=0
  (
    GOOARCHY_STATE=$dir
    GOOARCHY_INSTALL_LOG_FILE=$dir/install.log
    pacman() { command pacman --config "$dir/pacman.conf" "$@"; }
    sudo() { printf '%s\n' "$*" >>"$dir/sudo.log"; return 1; }
    source "$GOOARCHY_INSTALL/helpers/logging.sh"
    GOOARCHY_TEST_NVIDIA_DEVICES=''
    source "$GOOARCHY_INSTALL/packaging/nvidia.sh"
    GOOARCHY_TEST_NVIDIA_DEVICES=$supported
    nvidia_collect_kernels() { NV_KERNELS=(); NV_PKGBASE=(); }
    nvidia_set_early_kms_config() {
      printf 'early KMS setup for module %s\nreplacement packages: %s\n' "$1" "${NV_REPLACED_PACKAGES[*]:-}" >>"$dir/setup.log"
    }
    nvidia_install
  ) >"$dir/run.log" 2>&1 || status=$?
}

# Journey 1: the DKMS pair is current while Arch's prebuilt nvidia-open has a later pkgrel.
new_scenario dkms-provider "nvidia-utils=$version-1 nvidia-open-dkms=$version-1" \
  "nvidia-utils=$version-1 nvidia-open-dkms=$version-1 nvidia-open=$version-8"
[[ $(query -Q nvidia-open 2>/dev/null) == "nvidia-open-dkms $version-1" ]] ||
  fail 'pacman -Q nvidia-open did not fall back to the installed nvidia-open-dkms provider'
query -Si extra/nvidia-open | grep -Eq "^Version +: $version-8$" || fail 'repository nvidia-open is not at the later pkgrel'
before=$(query -Q)
run_step
[[ $status == 0 ]] || fail "installer step exited $status"
[[ ! -s $dir/reports.log ]] || fail 'installer reported a problem for a current DKMS pair'
[[ ! -s $dir/sudo.log ]] || fail 'installer started a package transaction for a current DKMS pair'
grep -Fxq "early KMS setup for module $version" "$dir/setup.log" || fail 'installer did not proceed to driver setup'
grep -Fxq 'replacement packages: ' "$dir/setup.log" || fail 'installer took the prebuilt-replacement path'
[[ $before == "$(query -Q)" ]] || fail 'installed packages changed'
echo "PASS [$scenario]: current nvidia-open-dkms $version-1 is not mistaken for prebuilt nvidia-open $version-8"

# Journey 2: exactly named installed packages that differ from the repository are still refused.
check_mismatch() {
  local expected=$1
  before=$(query -Q)
  run_step
  [[ $status == 0 ]] || fail "installer step exited $status"
  grep -Fq "left the existing NVIDIA driver unchanged because installed package versions do not match Arch's repositories: $expected" \
    "$dir/reports.log" || fail "mismatch report missing: $expected"
  [[ ! -s $dir/sudo.log ]] || fail 'installer started a package transaction despite the mismatch'
  [[ ! -s $dir/setup.log ]] || fail 'installer continued to driver setup despite the mismatch'
  [[ $before == "$(query -Q)" ]] || fail 'installed packages changed'
  echo "PASS [$scenario]: reported $expected and left the driver unchanged"
}

new_scenario exact-prebuilt "nvidia-utils=$version-1 nvidia-open=$version-1" \
  "nvidia-utils=$version-1 nvidia-open-dkms=$version-1 nvidia-open=$version-8"
check_mismatch "nvidia-open $version-1 (repository $version-8)."

new_scenario outdated-dkms-pair "nvidia-utils=$version-1 nvidia-open-dkms=$version-1" \
  "nvidia-utils=$version-2 nvidia-open-dkms=$version-2 nvidia-open=$version-2"
check_mismatch "nvidia-utils $version-1 (repository $version-2), nvidia-open-dkms $version-1 (repository $version-2), nvidia-open-dkms $version-1 (driver version $version-2)."

# A prebuilt package that matches its own repository but carries a different driver than nvidia-utils.
new_scenario prebuilt-other-driver "nvidia-utils=$version-1 nvidia-open=$other_version-8" \
  "nvidia-utils=$version-1 nvidia-open-dkms=$version-1 nvidia-open=$other_version-8"
check_mismatch "nvidia-open $other_version-8 (driver version $version-1)."

# Journey 3: Arch rebuilds prebuilt nvidia-open for each kernel, so its pkgrel drifts from nvidia-utils.
# A system that matches the repositories takes the prebuilt-to-DKMS replacement. sudo refuses, so the
# step stops at the transaction it attempted and reports that the prebuilt driver is still installed.
new_scenario prebuilt-pkgrel-drift "nvidia-utils=$version-1 nvidia-open=$version-8" \
  "nvidia-utils=$version-1 nvidia-open-dkms=$version-1 nvidia-open=$version-8"
before=$(query -Q)
run_step
[[ $status == 1 ]] || fail "installer step exited $status, expected the refused replacement transaction"
! grep -Fq 'do not match' "$dir/reports.log" || fail 'installer refused a repository-consistent prebuilt driver'
[[ $(<"$dir/sudo.log") == "pacman -S --asexplicit --needed --confirm extra/nvidia-open-dkms=$version-1" ]] ||
  fail 'installer did not attempt the confirmed nvidia-open-dkms replacement transaction'
grep -Fq 'could not replace nvidia-open with nvidia-open-dkms before pacman committed the transaction' "$dir/reports.log" ||
  fail 'replacement failure report missing'
[[ $before == "$(query -Q)" ]] || fail 'installed packages changed'
echo "PASS [$scenario]: prebuilt nvidia-open $version-8 with nvidia-utils $version-1 takes the DKMS replacement path"

# Journey 4: a differently named package that answers for nvidia-utils is foreign, not missing.
new_scenario foreign-utils-provider "nvidia-580xx-utils=580.95.05-1" \
  "nvidia-utils=$version-1 nvidia-open-dkms=$version-1 nvidia-open=$version-8"
[[ $(query -Q nvidia-utils 2>/dev/null) == 'nvidia-580xx-utils 580.95.05-1' ]] ||
  fail 'pacman -Q nvidia-utils did not fall back to the installed nvidia-580xx-utils provider'
before=$(query -Q)
run_step
[[ $status == 0 ]] || fail "installer step exited $status"
grep -Fxq "Gooarchy: left the NVIDIA driver as configured because foreign NVIDIA driver package(s) are installed: nvidia-580xx-utils 580.95.05-1." \
  "$dir/reports.log" || fail 'foreign report does not name nvidia-580xx-utils'
[[ ! -s $dir/sudo.log ]] || fail 'installer started a package transaction over the foreign provider'
[[ ! -s $dir/setup.log ]] || fail 'installer continued to driver setup over the foreign provider'
[[ $before == "$(query -Q)" ]] || fail 'installed packages changed'
echo "PASS [$scenario]: reported nvidia-580xx-utils as foreign and left the driver unchanged"

echo 'NVIDIA installed-package identity passed with real pacman'
