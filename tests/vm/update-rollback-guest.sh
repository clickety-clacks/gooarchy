#!/bin/bash
# Guest side of tests/vm/update-rollback.sh. Run only in a disposable Arch guest: it replaces
# pacman's repositories with a local fixture repository and installs fixture packages named
# wayfire, scottland and scottland-sunlight.
#
# The real gooarchy-update and pacman run against small fixture packages. The installed pair is
# Wayfire 1.0 with Scottland and Sunlight built for it, all three saved where gooarchy update
# looks for them; the fixture repository offers Wayfire 1.1. Gooarchy's source tool, snapshot tool
# and Scottland build step are stand-ins: the build step installs a different matched pair
# (Scottland and Sunlight for Wayfire 1.1) and then fails. The update must report the failure and
# restore Wayfire 1.0, Scottland and Sunlight in one pacman transaction. The repository also offers
# a newer scottland-sunlight, which the update's Arch upgrade must not swap in.
set -euo pipefail
control=${1:-}       # earlier revision without the Sunlight restore (rollback control)
hold_control=${2:-}  # earlier revision without the Sunlight hold (hold control)
checkout=$PWD
w=$HOME/update-rollback
ev=$w/evidence
for source in "$w/control-source" "$w/hold-control-source"; do
  [[ ! -d $source ]] || git -C "$checkout" worktree remove --force "$source"
done
rm -rf "$w"
mkdir -p "$w"/{build,pkgs,rebuilt,repo,tools,checkout/install/packaging,checkout/system-tools/update} "$ev"
failures=0
check() { # check NAME OK [DETAIL]
  local verdict=PASS
  [[ $2 == 1 ]] || { verdict=FAIL; failures=$((failures + 1)); }
  printf '%s %s%s\n' "$verdict" "$1" "${3:+: $3}" | tee -a "$ev/results.txt"
}
installed() { pacman -Q "$@" 2>/dev/null | tr '\n' ' ' | sed 's/ $//'; }

# The minimal cloud image has neither Git nor a build toolchain.
sudo -n pacman -Syu --needed --noconfirm git base-devel rust >"$ev/toolchain.log" 2>&1
echo "revision under test: $(git -C "$checkout" rev-parse HEAD)" | tee "$ev/revision.txt"
[[ -z $control ]] || echo "rollback control revision: $control" | tee -a "$ev/revision.txt"
[[ -z $hold_control ]] || echo "hold control revision: $hold_control" | tee -a "$ev/revision.txt"

build_update() { # build_update SOURCE_DIR TARGET_DIR DEST
  (cd "$1/system-tools" &&
    CARGO_TARGET_DIR=$2 cargo build --release --locked -p gooarchy-update) >>"$ev/build.log" 2>&1
  install -m755 "$2/release/gooarchy-update" "$3"
}
build_update "$checkout" "$w/target" "$w/tools/gooarchy-update"
build_control() { # build_control NAME REVISION
  mkdir -p "$w/$1-tools"
  # The tools' build reads its commit from Git, so a control needs a real checkout.
  git -C "$checkout" worktree add -q --detach "$w/$1-source" "$2"
  build_update "$w/$1-source" "$w/target-$1" "$w/$1-tools/gooarchy-update"
}
[[ -z $control ]] || build_control control "$control"
[[ -z $hold_control ]] || build_control hold-control "$hold_control"

# Fixture packages: each owns one file, so only their versions and dependencies matter.
mkpkg() { # mkpkg NAME VERSION RELEASE DEST [DEPENDS...]
  local name=$1 version=$2 release=$3 dest=$4 dir; shift 4
  dir=$w/build/$name-$version-$release
  mkdir -p "$dir"
  {
    printf 'pkgname=%s\npkgver=%s\npkgrel=%s\narch=(any)\noptions=(!strip !debug)\n' "$name" "$version" "$release"
    (($# == 0)) || { printf 'depends=('; printf '"%s" ' "$@"; printf ')\n'; }
    printf 'package() { mkdir -p "$pkgdir/usr/share/gooarchy-update-fixture"; echo "$pkgver-$pkgrel" >"$pkgdir/usr/share/gooarchy-update-fixture/$pkgname"; }\n'
  } >"$dir/PKGBUILD"
  (cd "$dir" && PKGDEST=$dest PKGEXT=.pkg.tar.zst makepkg -f --nodeps) >>"$ev/fixture-packages.log" 2>&1
}
mkpkg wayfire 1.0 1 "$w/pkgs"
mkpkg scottland 1.0.wf1.0 1 "$w/pkgs" wayfire=1.0
mkpkg scottland-sunlight 1.0.wf1.0 1 "$w/pkgs" scottland=1.0.wf1.0-1
mkpkg wayfire 1.1 1 "$w/repo"
# The repository's own Sunlight is newer than the local one; the Arch upgrade must leave it alone.
mkpkg scottland-sunlight 2.0 1 "$w/repo" scottland=2.0-1
mkpkg scottland 1.0.wf1.1 1 "$w/rebuilt" wayfire=1.1
mkpkg scottland-sunlight 1.0.wf1.1 1 "$w/rebuilt" scottland=1.0.wf1.1-1
# gooarchy update refreshes archlinux-keyring with --needed; offer the installed version.
keyring=$(pacman -Q archlinux-keyring | awk '{print $2}')
mkpkg archlinux-keyring "${keyring%-*}" "${keyring##*-}" "$w/repo"
repo-add -q "$w/repo/gooarchy-update-fixture.db.tar.gz" "$w"/repo/*.pkg.tar.zst
# Pacman downloads as its own unprivileged user, so serve the repository from a readable path.
served=/srv/gooarchy-update-fixture
sudo -n rm -rf -- "$served"
sudo -n install -d -m755 "$served"
sudo -n cp -L "$w"/repo/* "$served/"
sudo -n chmod 644 "$served"/*

# Only the fixture repository from here on.
sudo -n cp /etc/pacman.conf "$ev/pacman.conf.before"
{ awk '/^\[/ { keep = ($0 == "[options]") } keep' /etc/pacman.conf
  printf '\n[gooarchy-update-fixture]\nSigLevel = Never\nServer = file://%s\n' "$served"; } >"$w/pacman.conf"
sudo -n install -m644 "$w/pacman.conf" /etc/pacman.conf
sudo -n pacman -Sy --noconfirm >/dev/null

# The installed pair and where gooarchy update finds its archives: Wayfire in pacman's cache, the
# locally built Scottland and Sunlight in the staged recipe build directory.
cache=$(pacman-conf CacheDir | head -n1)
recipe=$HOME/.cache/gooarchy/build/scottland-recipe
mkdir -p "$recipe"
sudo -n cp "$w"/pkgs/wayfire-1.0-1-any.pkg.tar.zst "$cache/"
cp "$w"/pkgs/scottland-*.pkg.tar.zst "$recipe/"
state=$HOME/.local/state/gooarchy
mkdir -p "$state"
echo 'GOOARCHY_BUILD_LOCAL_SCOTTLAND=1' >"$state/repository-plan.sh"
printf 'scottland\thttps://example.invalid/scottland.git\t%s\t1.0.wf1.0-1\tbranch\tbranch\t0.3\n' \
  0000000000000000000000000000000000000000 >"$state/builds.tsv"
install_pair() {
  sudo -n pacman -U --noconfirm -- "$cache/wayfire-1.0-1-any.pkg.tar.zst" \
    "$recipe"/scottland-1.0.wf1.0-1-any.pkg.tar.zst "$recipe"/scottland-sunlight-1.0.wf1.0-1-any.pkg.tar.zst >/dev/null
}
install_pair
pair='wayfire 1.0-1 scottland 1.0.wf1.0-1 scottland-sunlight 1.0.wf1.0-1'
check "the fixture starts from the matched pair" "$([[ $(installed wayfire scottland scottland-sunlight) == "$pair" ]] && echo 1 || echo 0)" \
  "$(installed wayfire scottland scottland-sunlight)"

# Stand-ins for Gooarchy's own tools and for the Scottland build step.
cat >"$w/tools/gooarchy-source" <<TOOL
#!/bin/bash
case "\$*" in
  update) echo 'fixture gooarchy-source: update (no change)' ;;
  'edit update --path') echo '$w/checkout/system-tools/update' ;;
  *) echo "fixture gooarchy-source: unexpected \$*" >&2; exit 2 ;;
esac
TOOL
cat >"$w/tools/gooarchy-boot" <<'TOOL'
#!/bin/bash
case "$*" in
  'snapshot take update') echo 'fixture gooarchy-boot: snapshot taken' ;;
  'snapshot list') echo '1 gooarchy-update-fixture' ;;
  *) echo "fixture gooarchy-boot: unexpected $*" >&2; exit 2 ;;
esac
TOOL
cat >"$w/tools/gooarchy-software" <<'TOOL'
#!/bin/bash
echo "fixture gooarchy-software: reached ($*), so the update did not stop" >&2
exit 3
TOOL
cat >"$w/checkout/install/packaging/scottland.sh" <<STEP
echo 'fixture Scottland build: installing Scottland and Sunlight for Wayfire 1.1'
sudo -n pacman -U --noconfirm -- '$w/rebuilt/scottland-1.0.wf1.1-1-any.pkg.tar.zst' \\
  '$w/rebuilt/scottland-sunlight-1.0.wf1.1-1-any.pkg.tar.zst'
echo 'fixture Scottland build: failing after the install' >&2
exit 1
STEP
chmod +x "$w"/tools/gooarchy-*
for tools in "$w/control-tools" "$w/hold-control-tools"; do
  [[ ! -d $tools ]] || cp "$w"/tools/gooarchy-{source,boot,software} "$tools/"
done

run_update() { # run_update TOOLS LABEL; sets rc, log
  local tools=$1 label=$2 start
  rm -rf "$HOME/.cache/gooarchy/update-recovery"
  start=$(wc -l </var/log/pacman.log)
  rc=0
  (cd / && "$tools/gooarchy-update" --headless --yes) >"$ev/$label.log" 2>&1 || rc=$?
  tail -n +$((start + 1)) /var/log/pacman.log >"$ev/$label-pacman.log"
  log=$ev/$label-pacman.log
  echo "$label: exit $rc; now $(installed wayfire scottland scottland-sunlight)" | tee -a "$ev/results.txt"
}
has() { grep -qF -- "$1" "$2" && echo 1 || echo 0; }

# The newer repository Sunlight is a real upgrade candidate before the update runs.
candidate=$(pacman -Qu 2>/dev/null | grep '^scottland-sunlight ' || true)
check "pacman sees the repository's newer Sunlight as an upgrade for the local one" \
  "$([[ $candidate == 'scottland-sunlight 1.0.wf1.0-1 -> 2.0-1' ]] && echo 1 || echo 0)" "${candidate:-none}"
# Pacman's log up to the stand-in build step's own transaction: the Arch upgrade alone.
before_build() { awk -v rebuilt="$w/rebuilt/" 'index($0, "Running") && index($0, rebuilt) { exit } { print }' "$1"; }
run_update "$w/tools" update
check "the update fails" "$([[ $rc != 0 ]] && echo 1 || echo 0)" "exit $rc"
check "Wayfire 1.1 was installed by the update" "$(has 'upgraded wayfire (1.0-1 -> 1.1-1)' "$log")"
held=$(grep -F 'scottland-sunlight: ignoring package upgrade (1.0.wf1.0-1 => 2.0-1)' "$ev/update.log" || true)
touched=$(before_build "$log" | grep -E '\] (upgraded|installed|removed|downgraded|reinstalled) scottland(-sunlight)? ' || true)
check "the Arch upgrade holds the local Sunlight back from the repository's newer one" \
  "$([[ -n $held ]] && echo 1 || echo 0)" "${held:-no ignore notice from pacman}"
check "Scottland and Sunlight stay the local pair through the Arch upgrade" \
  "$([[ -z $touched && -n $(before_build "$log" | grep -F 'upgraded wayfire (1.0-1 -> 1.1-1)') ]] && echo 1 || echo 0)" \
  "${touched:-no Scottland or Sunlight transaction before the build step}"
check "the build step installed a different matched Scottland and Sunlight" \
  "$(( $(has 'upgraded scottland (1.0.wf1.0-1 -> 1.0.wf1.1-1)' "$log") & $(has 'upgraded scottland-sunlight (1.0.wf1.0-1 -> 1.0.wf1.1-1)' "$log") ))"
restore=$(grep -F "Running '" "$log" | grep -F ' -U ' | grep -F update-recovery/wayfire-1.0-1 |
  grep -F update-recovery/scottland-1.0.wf1.0-1 | grep -F update-recovery/scottland-sunlight-1.0.wf1.0-1 || true)
check "Wayfire, Scottland and Sunlight are restored from the saved archives in one pacman transaction" \
  "$([[ -n $restore ]] && echo 1 || echo 0)" "${restore:-no such pacman -U}"
check "the installed pair is the original one" \
  "$([[ $(installed wayfire scottland scottland-sunlight) == "$pair" ]] && echo 1 || echo 0)" "$(installed wayfire scottland scottland-sunlight)"
check "installed package dependencies are consistent" "$(pacman -Dk >"$ev/dependencies.txt" 2>&1 && echo 1 || echo 0)"
check "the update reports the build failure and the restore" \
  "$(( $(has 'local Scottland rebuild failed' "$ev/update.log") & $(has 'restored the previous Wayfire and Scottland packages (with Sunlight' "$ev/update.log") ))" \
  "$(grep -m1 -E 'restored|restoring' "$ev/update.log" || true)"
check "the update stops before AUR updates" "$(( 1 - $(has 'fixture gooarchy-software: reached' "$ev/update.log") ))"

if [[ -n $control ]]; then
  # The same fixture through an earlier gooarchy-update that saves and restores only Wayfire and
  # Scottland: the rebuilt Sunlight then blocks the restore.
  if [[ $(installed wayfire scottland scottland-sunlight) != "$pair" ]]; then install_pair; fi
  run_update "$w/control-tools" control
  check "rollback control $control: it cannot restore the pair" \
    "$(has 'restoring the previous desktop packages also failed' "$ev/control.log")" \
    "exit $rc; installed: $(installed wayfire scottland scottland-sunlight)"
fi
if [[ -n $hold_control ]]; then
  # An earlier gooarchy-update whose Arch upgrade ignores only Scottland. It looks for the core's
  # archive only in the older build directory, so give it a copy there.
  if [[ $(installed wayfire scottland scottland-sunlight) != "$pair" ]]; then install_pair; fi
  old_build=$HOME/.cache/gooarchy/build/scottland/packaging/arch
  mkdir -p "$old_build"
  cp "$recipe"/scottland-*.pkg.tar.zst "$old_build/"
  run_update "$w/hold-control-tools" hold-control
  swapped=$(before_build "$log" | grep -F 'upgraded scottland-sunlight (1.0.wf1.0-1 -> 2.0-1)' || true)
  check "hold control $hold_control: its Arch upgrade replaces the local Sunlight with the repository's" \
    "$([[ -n $swapped ]] && echo 1 || echo 0)" "${swapped:-not replaced; exit $rc}"
  rm -rf -- "$old_build"
fi
sudo -n install -m644 "$ev/pacman.conf.before" /etc/pacman.conf
for source in "$w/control-source" "$w/hold-control-source"; do
  [[ ! -d $source ]] || git -C "$checkout" worktree remove --force "$source"
done
echo "failures: $failures" | tee -a "$ev/results.txt"
exit $((failures > 0))
