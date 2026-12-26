#!/bin/bash
# Exercise the installer's transactions with disposable preset files and synthetic Arch tools.
set -euo pipefail
GOOARCHY_INSTALL=$(cd "$(dirname "$0")/../install" && pwd)
root=$(mktemp -d)
trap 'rm -rf -- "$root"' EXIT
export TMPDIR=$root
GOOARCHY_STATE=$root
GOOARCHY_INSTALL_LOG_FILE=$root/install.log
source "$GOOARCHY_INSTALL/helpers/logging.sh"
# Load the normal step with its empty PCI fixture before supplying the transaction's kernels.
GOOARCHY_TEST_NVIDIA_DEVICES=''
source "$GOOARCHY_INSTALL/packaging/nvidia.sh"
NV_DRIVER_MODULE_VERSION=1
NV_KERNELS=(alpha beta)
NV_PKGBASE=([alpha]=test-alpha [beta]=test-beta)
nvidia_preset_files() { printf '%s\n' "$work"/*.preset; }
nvidia_kernel_is_covered() { [[ $coverage == covered ]]; }
nvidia_preset_has_all_modules() { return 1; }

# Valid synthetic images have a text payload and contain no modules at extraction.
lsinitcpio() { grep -q '^valid:' "${!#}"; }
sudo() {
  if [[ $1 == mv && ${!#} == "${failed_restore:-}" ]]; then return 1; fi
  "$@"
}

fail() {
  echo "$*" >&2
  cat "$work/run.log" >&2
  exit 1
}

# A hook changes both presets and leaves a shared image, UKI, and retired output unreadable.
package_hook() {
  rm -- "$work/shared.img" "$work/extra.efi" "$work/retired.img"
  sed -i -e 's/(boot retired)/(boot)/' -e '/^retired_image=/d' "$work/test-alpha.preset"
  printf 'boot_uki="%s/shared.img"\n' "$work" >>"$work/test-beta.preset"
}

mkinitcpio() (
  [[ $1 == -p ]] || exit 2
  source "$2"
  [[ ${#PRESETS[@]} == 1 ]] || exit 2
  printf '%s\n' "${PRESETS[0]}" >>"$work/entries"
  case ${PRESETS[0]} in
    rescue)
      rm -- "$rescue_image"
      echo 'valid: rebuilt' >"$rescue_image"
      echo 'valid: new UKI' >"$rescue_uki"
      ;;
    default)
      # Observe the first write before damaging the second image and failing the build.
      grep -Fxq 'valid: rebuilt' "$rescue_image" && grep -Fxq 'valid: new UKI' "$rescue_uki" || exit 2
      echo 'truncated' >"$default_image"
      echo 'second build failed after first write'
      exit 23
      ;;
    *) exit 2 ;;
  esac
)

work=$root/hook
mkdir "$work"
coverage=covered
cat >"$work/test-alpha.preset" <<PRESET
PRESETS=(boot retired)
boot_image="$work/shared.img"
boot_uki="$work/extra.efi"
retired_image="$work/retired.img"
PRESET
cat >"$work/test-beta.preset" <<PRESET
PRESETS=(boot)
boot_image="$work/beta.img"
PRESET
for file in shared.img extra.efi retired.img beta.img; do
  echo "valid: $file" >"$work/$file"
done
status=0
( nvidia_run_pacman_transaction package_hook ) >"$work/run.log" 2>&1 || status=$?
[[ $status == 1 ]] || fail "expected invalid hook outputs to fail the transaction (status $status)"
for file in shared.img extra.efi retired.img beta.img; do
  cmp -s <(echo "valid: $file") "$work/$file" || fail "rollback did not restore $file"
done

# Compare the three diagnostic lists, including ownership, multiplicity and discovery order.
prefix='Gooarchy found invalid post-transaction image'
detail='absent or unlistable'
shared="$prefix $work/shared.img: $detail"
extra="$prefix $work/extra.efi: $detail"
retired="$prefix $work/retired.img: $detail"
sed -nE \
  -e 's/^.*image-generation error for (test-[^ ]+) kernel [^:]+: (.*)\. Any captured.*$/\1 \2/p' \
  -e 's/^.*image that could not be matched to an installed kernel: (.*)\. Any captured.*$/unknown \1/p' \
  "$work/run.log" >"$work/actual"
diff -u <(printf '%s\n' "test-alpha $shared; $extra" "test-beta $shared" "unknown $retired") \
  "$work/actual" || fail 'post-hook diagnostic lists differ'

# A package hook can leave a directory where an image should be.
work=$root/directory
mkdir "$work"
cat >"$work/test-alpha.preset" <<PRESET
PRESETS=(boot)
boot_image="$work/boot.img"
PRESET
echo 'prior boot bytes' >"$work/boot.img"
directory_hook() {
  rm -- "$work/boot.img"
  mkdir "$work/boot.img"
  echo 'hook output' >"$work/boot.img/marker"
}
status=0
( nvidia_run_pacman_transaction directory_hook ) >"$work/run.log" 2>&1 || status=$?
[[ $status == 1 ]] || fail "expected directory collision to fail the transaction (status $status)"
grep -Fq 'could not restore every pre-transaction image' "$work/run.log" || fail 'directory collision did not report restore failure'
copies=("$work"/.gooarchy-nvidia-preserve.*/boot.img)
[[ ${#copies[@]} == 1 ]] && cmp -s <(echo 'prior boot bytes') "${copies[0]}" || fail 'directory collision lost the backup bytes'
cmp -s <(echo 'hook output') "$work/boot.img/marker" || fail 'restore changed the directory contents'
[[ ! -e $work/boot.img/boot.img ]] || fail 'restore moved the backup inside the directory'

# Run through the covered install path or uncovered repair path. Both must select rescue
# exactly once for its image and UKI, skip the sound entry, and then select default.
covered_install() {
  GOOARCHY_TEST_NVIDIA_DEVICES='0x10de,0x030000,0x25a2,0'
  nvidia_find_foreign_driver_packages() { :; }
  nvidia_collect_kernels() { NV_KERNELS=(alpha); }
  nvidia_baseline_kernel_state() { NV_BASELINE_ERROR=; }
  nvidia_kernel_has_headers() { return 0; }
  nvidia_kernel_module_state() { NV_KERNEL_HAS_ALL=1; NV_KERNEL_ERROR=; }
  nvidia_set_early_kms_config() { :; }
  pacman() {
    case "$*" in
      '-Q nvidia-utils'|'-Q nvidia-open-dkms') printf '%s 1-1\n' "$2" ;;
      '-Si extra/nvidia-utils'|'-Si extra/nvidia-open-dkms') echo 'Version : 1-1' ;;
      *) return 1 ;;
    esac
  }
  nvidia_install
}

for coverage in covered uncovered; do
  work=$root/$coverage
  mkdir "$work"
  cat >"$work/test-alpha.preset" <<PRESET
PRESETS=(rescue sound default)
rescue_image="$work/rescue.img"
rescue_uki="$work/new.efi"
sound_image="$work/sound.img"
default_image="$work/default.img"
PRESET
  echo 'prior rescue bytes' >"$work/original.img"
  ln -s original.img "$work/rescue.img"
  echo 'valid: sound' >"$work/sound.img"
  echo 'prior default bytes' >"$work/default.img"
  failed_restore=
  status=0
  if [[ $coverage == covered ]]; then
    ( covered_install ) >"$work/run.log" 2>&1 || status=$?
  else
    failed_restore=$work/rescue.img
    ( nvidia_ensure_uncovered_images alpha 'headers missing' ) >"$work/run.log" 2>&1 || status=$?
  fi
  [[ $status == 1 ]] || fail "expected $coverage regeneration to fail (status $status)"
  diff -u <(printf '%s\n' rescue default) "$work/entries" || fail "wrong $coverage regeneration order"
  grep -Fxq 'second build failed after first write' "$work/run.log" || fail 'later failure never reached'
  [[ ! -e $work/new.efi && ! -L $work/new.efi ]] || fail 'rollback retained a previously absent UKI'
  cmp -s <(echo 'prior default bytes') "$work/default.img" || fail 'rollback skipped the later image'
  cmp -s <(echo 'valid: sound') "$work/sound.img" || fail 'sound image changed'
  if [[ $coverage == covered ]]; then
    [[ $(readlink "$work/rescue.img") == original.img ]] || fail 'original symlink was not restored'
    [[ -z $(find "$work" -name '.gooarchy-nvidia-preserve.*' -print -quit) ]] || fail 'completed rollback left backups'
  else
    grep -Fq 'could not restore its pre-run image copies' "$work/run.log" || fail 'missing restore failure report'
    copies=("$work"/.gooarchy-nvidia-preserve.*/rescue.img)
    [[ ${#copies[@]} == 1 && $(readlink "${copies[0]}") == original.img ]] || fail 'outstanding backup lost'
    cmp -s <(echo 'valid: rebuilt') "$work/rescue.img" || fail 'restore failure fixture did not take effect'
  fi
  cmp -s <(echo 'prior rescue bytes') "$work/original.img" || fail 'original symlink target changed'
done
echo 'NVIDIA package-hook attribution and regeneration rollback passed'
