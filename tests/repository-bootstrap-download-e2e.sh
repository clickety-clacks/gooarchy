#!/bin/bash
# Run the installer's repository step (install/packaging/repository.sh) against real pacman and a
# signed local Gooarchy repository whose gooarchy package has dependencies. The step downloads
# gooarchy and its dependency closure into pacman's configured cache and reads the published source
# commit from gooarchy's build-info there, so a later install transaction reuses those archives.
# Signatures, unresolvable dependencies and archives that cannot be fetched must still stop the step
# before any package is installed.
#
# The step edits /etc/pacman.conf, the pacman keyring and sync databases, so run it as root only in
# a disposable Arch container. sudo is a recording shim that runs the command it is given.
set -euo pipefail
for tool in pacman pacman-conf pacman-key repo-add bsdtar gpg cmp; do
  command -v "$tool" >/dev/null || { echo "This journey needs $tool from a disposable Arch environment." >&2; exit 2; }
done
[[ $(id -u) == 0 ]] || { echo 'Run this journey as root in a disposable Arch container.' >&2; exit 2; }
GOOARCHY_INSTALL=$(cd "$(dirname "$0")/../install" && pwd)
root=$(mktemp -d)
cp -p /etc/pacman.conf "$root/pacman.conf.orig"
trap 'cp -p "$root/pacman.conf.orig" /etc/pacman.conf; rm -rf -- "$root"' EXIT
source_commit=0123456789abcdef0123456789abcdef01234567
payload_mib=4

fail() {
  echo "FAIL [$scenario]: $*" >&2
  for file in run.log sudo.log reuse.log; do
    [[ -f $dir/$file ]] && { echo "--- $file" >&2; cat "$dir/$file" >&2; }
  done
  echo "--- cache" >&2
  ls -l "$dir/cache" >&2 || true
  exit 1
}

# The step locally signs the Gooarchy key, which needs the keyring's own secret key.
pacman-key --init >/dev/null 2>&1

# A test signing key stands in for the committed Gooarchy key.
export GNUPGHOME=$root/gnupg
mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --passphrase '' --quick-gen-key 'Gooarchy E2E <e2e@example.invalid>' ed25519 sign never
fingerprint=$(gpg --batch --with-colons --fingerprint | awk -F: '$1 == "fpr" {print $10; exit}')
gooarchy_path=$root/checkout
mkdir -p "$gooarchy_path/packaging/keys"
gpg --batch --armor --export "$fingerprint" >"$gooarchy_path/packaging/keys/gooarchy.asc"
printf '%s\n' "$fingerprint" >"$gooarchy_path/packaging/keys/gooarchy.fingerprint"

# make_package OUT NAME VERSION PAYLOAD_MIB [DEPENDS...]
make_package() {
  local out=$1 name=$2 pkgver=$3 payload=$4 build dependency
  shift 4
  build=$root/build/$name-$pkgver
  rm -rf "$build"
  mkdir -p "$build/usr/share/$name" "$out"
  {
    printf 'pkgname = %s\npkgbase = %s\npkgver = %s\npkgdesc = Gooarchy bootstrap download fixture\n' "$name" "$name" "$pkgver"
    printf 'url = https://example.invalid\nbuilddate = 0\npackager = Gooarchy\nsize = 1024\narch = any\nlicense = custom\n'
    for dependency; do printf 'depend = %s\n' "$dependency"; done
  } >"$build/.PKGINFO"
  if [[ $name == gooarchy ]]; then printf 'source %s\n' "$source_commit" >"$build/usr/share/gooarchy/build-info"; fi
  if ((payload)); then head -c $((payload * 1048576)) /dev/urandom >"$build/usr/share/$name/payload"; fi
  (cd "$build" && bsdtar -cf "$out/$name-$pkgver-any.pkg.tar" .PKGINFO usr)
}

# new_scenario NAME GOOARCHY_DEPENDS...
# [gooarchy] serves the five packages the step requires, signed; [extra] serves Wayfire and two
# payload dependencies, one pulled in only through the other. pacman's cache starts with one
# unrelated archive that the step must leave alone.
new_scenario() {
  scenario=$1
  shift
  dir=$root/$scenario
  mkdir -p "$dir"/{gooarchy,extra,state,build,cache,log}
  make_package "$dir/gooarchy" gooarchy 1-1 0 "$@"
  make_package "$dir/gooarchy" gooarchy-flavorings 1-1 "$payload_mib"
  make_package "$dir/gooarchy" scottland 9.9.9-1 0 wayfire=0.11.0
  make_package "$dir/gooarchy" xdg-desktop-portal-wlr-gooarchy 1-1 0
  make_package "$dir/gooarchy" cua-driver 1-1 0
  make_package "$dir/extra" wayfire 0.11.0-1 0
  make_package "$dir/extra" e2e-payload 1-1 "$payload_mib" e2e-payload-lib
  make_package "$dir/extra" e2e-payload-lib 1-1 "$payload_mib"
  local package
  for package in "$dir"/gooarchy/*.pkg.tar; do gpg --batch --yes --detach-sign --no-armor "$package"; done
  make_package "$dir/cache" e2e-unrelated 1-1 0
  cache_before=$(sha256sum "$dir/cache/e2e-unrelated-1-1-any.pkg.tar")
  cat >/etc/pacman.conf <<CONF
[options]
Architecture = auto
CacheDir = $dir/cache
LogFile = $dir/log/pacman.log
SigLevel = Required DatabaseOptional
LocalFileSigLevel = Optional

[extra]
SigLevel = Never
Server = file://$dir/extra
CONF
  rm -rf /tmp/gooarchy-repository-package.*
  installed_before=$(pacman -Q)
}

publish() {
  repo-add -q "$dir/gooarchy/gooarchy.db.tar.gz" "$dir"/gooarchy/*.pkg.tar
  repo-add -q "$dir/extra/extra.db.tar.gz" "$dir"/extra/*.pkg.tar
}

# Run the repository step as install.sh's run_logged does.
run_step() {
  mkdir -p "$dir/bin"
  cat >"$dir/bin/sudo" <<'SHIM'
#!/bin/bash
printf '%s\n' "$*" >>"$E2E_DIR/sudo.log"
exec "$@"
SHIM
  chmod 755 "$dir/bin/sudo"
  status=0
  local started=$SECONDS
  (
    export E2E_DIR=$dir PATH=$dir/bin:$PATH
    export GOOARCHY_INSTALL GOOARCHY_PATH=$gooarchy_path GOOARCHY_STATE=$dir/state GOOARCHY_BUILD=$dir/build
    export GOOARCHY_INSTALL_LOG_FILE=$dir/install.log
    export GOOARCHY_REPOSITORY_URL=file://$dir/gooarchy/gooarchy.db
    # A final-tag override keeps the fixture's scottland independent of the pinned release.
    export GOOARCHY_SCOTTLAND_REF=v9.9.9
    bash -eE -o pipefail -c 'source "$1"' bash "$GOOARCHY_INSTALL/packaging/repository.sh"
  ) </dev/null >"$dir/run.log" 2>&1 || status=$?
  elapsed=$((SECONDS - started))
}

check_untouched() {
  [[ $(sha256sum "$dir/cache/e2e-unrelated-1-1-any.pkg.tar" 2>/dev/null) == "$cache_before" ]] ||
    fail 'an existing archive in pacman cache changed'
  ! compgen -G '/tmp/gooarchy-repository-package.*' >/dev/null || fail 'a temporary package cache was left behind'
  [[ $(pacman -Q) == "$installed_before" ]] || fail 'installed packages changed'
}
cached() { [[ -s $dir/cache/$1 ]]; }
closure='gooarchy-1-1-any.pkg.tar gooarchy-flavorings-1-1-any.pkg.tar e2e-payload-1-1-any.pkg.tar e2e-payload-lib-1-1-any.pkg.tar'

# Journey 1: gooarchy depends on a Gooarchy package and an Arch package with its own dependency.
new_scenario download strata-bin gooarchy-flavorings e2e-payload
publish
run_step
[[ $status == 0 ]] || fail "repository step exited $status"
grep -q '^pacman -Sw .*gooarchy/gooarchy$' "$dir/sudo.log" || fail 'the step did not download the bootstrap package'
! grep -q -- '--cachedir' "$dir/sudo.log" || fail 'the bootstrap download used a separate cache'
grep -q 'checking package integrity' "$dir/run.log" || fail 'pacman did not check the downloaded packages'
bytes=0
for archive in $closure; do
  cached "$archive" || fail "pacman's cache does not hold $archive"
  bytes=$((bytes + $(stat -c %s "$dir/cache/$archive")))
done
grep -Fq "bsdtar -xOf $dir/cache/gooarchy-1-1-any.pkg.tar usr/share/gooarchy/build-info" "$dir/sudo.log" ||
  fail "build-info was not read from the archive in pacman's cache"
grep -Fxq "GOOARCHY_REPOSITORY_SOURCE_COMMIT=$source_commit" "$dir/state/repository-plan.sh" ||
  fail 'the repository plan did not record the build-info source commit'
check_untouched
# A later transaction over the same packages needs nothing from the servers.
rm -f "$dir"/gooarchy/*.pkg.tar "$dir"/gooarchy/*.sig "$dir"/extra/*.pkg.tar
pacman -Sw --noconfirm --assume-installed strata-bin=0 gooarchy/gooarchy >"$dir/reuse.log" 2>&1 ||
  fail 'a later transaction could not use the cached archives'
echo "PASS [$scenario]: cached gooarchy and its 3 dependencies ($bytes bytes) in ${elapsed}s, read source $source_commit, and a later transaction reused them with the archives gone from the servers"

# Journey 2: a gooarchy archive whose signature does not match is refused before build-info.
new_scenario bad-signature strata-bin gooarchy-flavorings e2e-payload
printf 'tampered' >>"$dir/gooarchy/gooarchy-1-1-any.pkg.tar"
publish
run_step
[[ $status == 1 ]] || fail "repository step exited $status, expected the refused download"
grep -Fq "Gooarchy can't install here: the gooarchy package could not be downloaded from file://$dir/gooarchy/gooarchy.db; no package was installed or built." \
  "$dir/run.log" || fail 'the download refusal message is missing'
grep -Eiq 'signature|PGP' "$dir/run.log" || fail 'pacman did not report the signature failure'
! grep -Fq 'bsdtar -xOf' "$dir/sudo.log" || fail 'build-info was read from an archive with a bad signature'
[[ ! -e $dir/state/repository-plan.sh ]] || fail 'a repository plan was written'
check_untouched
echo "PASS [$scenario]: refused the gooarchy archive with a bad signature before reading build-info"

# Journey 3: an archive the server lacks stops the step at the bootstrap download with no package
# change, and a rerun succeeds once the archive is back. Both a dependency archive listed in a valid
# database and the gooarchy archive itself are checked.
check_missing_archive() {
  local archive=$1 repo=$2
  new_scenario "missing-$archive" strata-bin gooarchy-flavorings e2e-payload
  publish
  mv "$dir/$repo/$archive-1-1-any.pkg.tar" "$root/held-$archive.pkg.tar"
  run_step
  [[ $status == 1 ]] || fail "repository step exited $status, expected the failed download"
  grep -Fq "Gooarchy can't install here: the gooarchy package could not be downloaded from file://$dir/gooarchy/gooarchy.db; no package was installed or built." \
    "$dir/run.log" || fail 'the download failure message is missing'
  ! grep -Fq 'bsdtar -xOf' "$dir/sudo.log" || fail 'the step continued past the failed download'
  [[ ! -e $dir/state/repository-plan.sh ]] || fail 'a repository plan was written'
  check_untouched
  echo "PASS [$scenario]: stopped at the bootstrap download with no package change"
  mv "$root/held-$archive.pkg.tar" "$dir/$repo/$archive-1-1-any.pkg.tar"
  : >"$dir/sudo.log"
  run_step
  [[ $status == 0 ]] || fail "rerun exited $status after the archive returned"
  grep -Fxq "GOOARCHY_REPOSITORY_SOURCE_COMMIT=$source_commit" "$dir/state/repository-plan.sh" ||
    fail 'the rerun did not record the build-info source commit'
  for cached_archive in $closure; do cached "$cached_archive" || fail "the rerun did not cache $cached_archive"; done
  check_untouched
  echo "PASS [$scenario]: rerun succeeded after the archive returned and read source $source_commit"
}
check_missing_archive e2e-payload-lib extra
check_missing_archive gooarchy gooarchy

# Journey 5: with two cache directories, a valid gooarchy archive already in the second is the one
# pacman uses, so build-info is read there; the rest of the closure is written to the first.
new_scenario second-cache strata-bin gooarchy-flavorings e2e-payload
publish
mkdir -p "$dir/cache-first"
sed -i "s|^CacheDir = .*|CacheDir = $dir/cache-first\\n&|" /etc/pacman.conf
# pacman reuses a cached package only when its signature is cached beside it.
cp "$dir/gooarchy/gooarchy-1-1-any.pkg.tar" "$dir/gooarchy/gooarchy-1-1-any.pkg.tar.sig" "$dir/cache/"
run_step
[[ $status == 0 ]] || fail "repository step exited $status"
[[ ! -e $dir/cache-first/gooarchy-1-1-any.pkg.tar ]] || fail 'pacman downloaded gooarchy again despite the cached archive'
cached_first() { [[ -s $dir/cache-first/$1 ]]; }
for archive in gooarchy-flavorings-1-1-any.pkg.tar e2e-payload-1-1-any.pkg.tar e2e-payload-lib-1-1-any.pkg.tar; do
  cached_first "$archive" || fail "pacman did not write $archive to the first cache directory"
done
grep -Fq "bsdtar -xOf $dir/cache/gooarchy-1-1-any.pkg.tar usr/share/gooarchy/build-info" "$dir/sudo.log" ||
  fail 'build-info was not read from the archive pacman used in the second cache directory'
grep -Fxq "GOOARCHY_REPOSITORY_SOURCE_COMMIT=$source_commit" "$dir/state/repository-plan.sh" ||
  fail 'the repository plan did not record the build-info source commit'
check_untouched
echo "PASS [$scenario]: read source $source_commit from gooarchy in the second cache directory, with its dependencies written to the first"

# Journey 6: later package steps download repository targets with their own --cachedir and install
# the selected archives, as gooarchy.sh and base.sh do after the bootstrap. pacman searches that
# directory ahead of its configured cache, so signed archives already cached there are validated in
# place, not copied; the step must still select and install them as signed repository copies, and
# leave the configured cache as it was. By then Strata is installed; this fixture's gooarchy omits it.
new_scenario later-step gooarchy-flavorings e2e-payload
# Scottland Sunlight ships with Scottland and is restored with it.
make_package "$dir/gooarchy" scottland-sunlight 9.9.9-1 0 scottland=9.9.9-1
gpg --batch --yes --detach-sign --no-armor "$dir/gooarchy/scottland-sunlight-9.9.9-1-any.pkg.tar"
publish
run_step
[[ $status == 0 ]] || fail "repository step exited $status"

# later_step_install PACMAN_U_ARGS TARGETS... downloads TARGETS with a temporary --cachedir and
# installs the selected archives in one pacman -U transaction.
later_step_install() {
  local install_args=$1 step_cache
  shift
  step_cache=$(mktemp -d)
  chmod 755 "$step_cache"
  status=0
  (
    export E2E_DIR=$dir PATH=$dir/bin:$PATH
    bash -eE -o pipefail -c 'source "$1/helpers/repository.sh"
      download_repository_packages "$2" "${@:4}"
      printf "selected %s\n" "${REPOSITORY_PACKAGE_ARCHIVES[@]}"
      sudo pacman -U $3 --noconfirm "${REPOSITORY_PACKAGE_ARCHIVES[@]}"
      for target in "${@:4}"; do
        package=${target#gooarchy/}
        package_is_repository_copy "${package%%=*}" || { echo "${package%%=*} is not a signed repository copy" >&2; exit 1; }
      done' bash "$GOOARCHY_INSTALL" "$step_cache" "$install_args" "$@"
  ) </dev/null >"$dir/run.log" 2>&1 || status=$?
  rm -rf -- "$step_cache"
}
check_selected() {
  local archive selected
  for archive; do
    selected=$(sed -n "s|^selected \(.*/$archive\)\$|\1|p" "$dir/run.log")
    [[ -n $selected ]] || fail "the later step did not select $archive"
    cmp -s "$selected" "$dir/gooarchy/$archive" || fail "the later step selected a different $archive"
  done
}
check_signed() {
  local package=$1 version=$2
  [[ $(pacman -Q "$package") == "$package $version" ]] || fail "$package $version is not installed"
  pacman -Qi "$package" | grep -Eq '^Validated By +: .*Signature' || fail "$package was not validated by signature"
}
cache_snapshot() { (cd "$dir/cache" && sha256sum -- *) ; }

# (a) gooarchy.sh replaces local gooarchy and gooarchy-flavorings builds with the signed archives
# the bootstrap cached.
make_package "$dir/local" gooarchy 0.9-1 0
make_package "$dir/local" gooarchy-flavorings 0.9-1 0
pacman -U --noconfirm "$dir/local/gooarchy-0.9-1-any.pkg.tar" "$dir/local/gooarchy-flavorings-0.9-1-any.pkg.tar" \
  >"$dir/reuse.log" 2>&1 || fail 'the local gooarchy builds could not be installed'
cache_before_step=$(cache_snapshot)
later_step_install '' gooarchy/gooarchy=1-1 gooarchy/gooarchy-flavorings=1-1
[[ $status == 0 ]] || fail "the gooarchy replacement from the cached signed archives exited $status"
check_selected gooarchy-1-1-any.pkg.tar gooarchy-flavorings-1-1-any.pkg.tar
check_signed gooarchy 1-1
check_signed gooarchy-flavorings 1-1
[[ $(cache_snapshot) == "$cache_before_step" ]] || fail "the gooarchy replacement changed pacman's cache"
pacman -Rns --noconfirm gooarchy gooarchy-flavorings >>"$dir/reuse.log" 2>&1 || fail 'gooarchy could not be removed after the replacement'
check_untouched
echo "PASS [$scenario]: replaced local gooarchy and gooarchy-flavorings with the signed archives the bootstrap had cached"

# (b) base.sh returns Scottland and Scottland Sunlight to their signed repository copies from local
# builds, in one transaction, while the signed pair is still cached from an earlier install.
pacman -S --noconfirm gooarchy/scottland gooarchy/scottland-sunlight >>"$dir/reuse.log" 2>&1 ||
  fail 'the signed scottland pair could not be installed from the repository'
for archive in scottland-9.9.9-1-any.pkg.tar scottland-sunlight-9.9.9-1-any.pkg.tar; do
  cached "$archive" && cached "$archive.sig" || fail "pacman's cache does not hold the signed $archive"
done
make_package "$dir/local" scottland 9.10.0-1 0 wayfire=0.11.0
make_package "$dir/local" scottland-sunlight 9.10.0-1 0 scottland=9.10.0-1
pacman -U --noconfirm "$dir/local/scottland-9.10.0-1-any.pkg.tar" "$dir/local/scottland-sunlight-9.10.0-1-any.pkg.tar" \
  >>"$dir/reuse.log" 2>&1 || fail 'the local scottland builds could not be installed'
cache_before_step=$(cache_snapshot)
later_step_install --asdeps gooarchy/scottland=9.9.9-1 gooarchy/scottland-sunlight=9.9.9-1
[[ $status == 0 ]] || fail "the Scottland return from the cached signed pair exited $status"
check_selected scottland-9.9.9-1-any.pkg.tar scottland-sunlight-9.9.9-1-any.pkg.tar
check_signed scottland 9.9.9-1
check_signed scottland-sunlight 9.9.9-1
# (c) The configured cache keeps every archive it held, the unrelated one and the signed ones alike.
[[ $(cache_snapshot) == "$cache_before_step" ]] || fail "the Scottland return changed pacman's cache"
pacman -Rns --noconfirm scottland-sunlight scottland >>"$dir/reuse.log" 2>&1 || fail 'scottland could not be removed after the return'
check_untouched
echo "PASS [$scenario]: returned local scottland and scottland-sunlight to the signed pair already in pacman's cache, leaving the cache as it was"

# Journey 4: a repository that cannot satisfy gooarchy's dependencies stops at package resolution.
new_scenario missing-dependency strata-bin gooarchy-flavorings e2e-missing
publish
run_step
[[ $status != 0 ]] || fail 'repository step succeeded without a dependency'
grep -Fq 'error: failed to prepare transaction (could not satisfy dependencies)' "$dir/run.log" ||
  fail 'pacman did not report the missing dependency'
! grep -q '^pacman -Sw ' "$dir/sudo.log" || fail 'the step downloaded packages despite the missing dependency'
[[ ! -e $dir/state/repository-plan.sh ]] || fail 'a repository plan was written'
check_untouched
echo "PASS [$scenario]: stopped at resolution of the missing dependency before any download"

echo 'Gooarchy bootstrap download passed with real pacman'
