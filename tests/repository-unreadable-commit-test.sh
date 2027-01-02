#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fixture=$tmp/checkout
mkdir -p "$fixture" "$tmp/bin" "$tmp/build" "$tmp/state" "$tmp/src/target/release"

copy_file() {
  local relative=$1
  mkdir -p "$fixture/$(dirname "$relative")"
  cp "$repo_root/$relative" "$fixture/$relative"
}

for relative in \
  install/sources.conf \
  install/helpers/logging.sh \
  install/helpers/packages.sh \
  install/helpers/repository.sh \
  install/helpers/repository-url.sh \
  install/packaging/repository.sh \
  install/packaging/base.sh \
  install/packaging/xdg-desktop-portal-wlr.sh \
  install/packaging/gooarchy.sh \
  LICENSE \
  packaging/arch/PKGBUILD \
  packaging/arch/30-gooarchy-wayfire-update.hook \
  packaging/arch/gooarchy.install \
  packaging/gooarchy-flavorings/PKGBUILD; do
  copy_file "$relative"
done
mkdir -p "$fixture/packaging/keys" "$fixture/system-tools/vendor" "$fixture/system-tools/target/release"
printf '0123456789abcdef0123456789abcdef01234567\n' >"$fixture/packaging/keys/gooarchy.fingerprint"
printf 'public key fixture\n' >"$fixture/packaging/keys/gooarchy.asc"
printf 'fixture\n' >"$fixture/install/gooarchy-base.packages"
for relative in \
  session/gooarchy-session.sh \
  session/libexec/gooarchy-session-cleanup \
  session/30-gooarchy-keyboard \
  session/35-gooarchy-lock \
  session/gooarchy-lock.pam \
  session/35-gooarchy-lid \
  session/45-gooarchy-ask \
  session/autostart.d/46-gooarchy-agent-setup \
  ask/gooarchy-ask \
  ask/org.gooarchy.Ask.desktop \
  ask/Main.qml \
  ask/qmldir \
  ask/PROVENANCE.md \
  ask/README.md \
  ask/LICENSE \
  ask/licenses/fixture \
  session/autostart.d/45-gooarchy-clamshell \
  session/libexec/gooarchy-clamshell \
  session/03-link-gooarchy-agent-skills \
  agents/skills/gooarchy/SKILL.md \
  system-tools/LICENSE-omarchy; do
  mkdir -p "$fixture/$(dirname "$relative")"
  : >"$fixture/$relative"
done
for binary in gooarchy gooarchy-look gooarchy-lock gooarchy-software gooarchy-source; do
  : >"$fixture/system-tools/target/release/$binary"
  : >"$tmp/src/target/release/$binary"
done
mkdir -p "$tmp/src/gooarchy-source" "$tmp/src/tools/base" "$tmp/scottland-source"
cp -a "$fixture/." "$tmp/src/gooarchy-source/"
mkdir -p "$tmp/src/ask-bridge/node_modules"
: >"$tmp/src/ask-bridge/fixture.js"
: >"$tmp/src/ask-bridge/package.json"
printf '0123456789abcdef0123456789abcdef01234567\n' >"$tmp/src/build-commit"
: >"$tmp/src/base.bundle"
for binary in gooarchy gooarchy-look gooarchy-lock gooarchy-software gooarchy-source; do
  : >"$tmp/src/tools/base/$binary"
done
printf 'MIT license fixture\n' >"$tmp/scottland-source/LICENSE"
printf '[package]\nname = "scottland-source"\n' >"$tmp/scottland-source/Cargo.toml"

cat >"$tmp/bin/git" <<'EOF'
#!/usr/bin/env bash
if [[ ${1:-} == -C && ${2:-} == ${GOOARCHY_PATH:-} &&
  ( ${3:-} == rev-parse || ${3:-} == status ) ]]; then
  if [[ -n ${TEST_CHECKOUT_COMMIT:-} ]]; then
    [[ $3 != rev-parse ]] || printf '%s\n' "$TEST_CHECKOUT_COMMIT"
    exit 0
  fi
  exit 1
fi
if [[ ${1:-} == -C && ${2:-} == ${TEST_SOURCE_ROOT:-} &&
  ${3:-} == rev-parse && ${4:-} == --show-toplevel ]]; then
  printf '%s\n' "$TEST_SOURCE_ROOT"
  exit 0
fi
exec /usr/bin/git "$@"
EOF
cat >"$tmp/bin/gpg" <<'EOF'
#!/usr/bin/env bash
printf 'fpr:::::::::0123456789ABCDEF0123456789ABCDEF01234567:\n'
EOF
cat >"$tmp/bin/grep" <<'EOF'
#!/usr/bin/env bash
for arg in "$@"; do
  [[ $arg == /etc/pacman.conf ]] && exit 1
done
exec /usr/bin/grep "$@"
EOF
cat >"$tmp/bin/awk" <<'EOF'
#!/usr/bin/env bash
for arg in "$@"; do
  if [[ $arg == /etc/pacman.conf ]]; then
    [[ $* == *'print count + 0'* ]] && printf '0\n'
    exit 0
  fi
done
exec /usr/bin/awk "$@"
EOF
cat >"$tmp/bin/cmp" <<'EOF'
#!/usr/bin/env bash
for arg in "$@"; do
  [[ $arg == /etc/pacman.conf ]] && exit 1
done
exec /usr/bin/cmp "$@"
EOF
cat >"$tmp/bin/mktemp" <<'EOF'
#!/usr/bin/env bash
if [[ ${1:-} == -d && ${2:-} == /tmp/gooarchy-repository-package.XXXXXX ]]; then
  exec /usr/bin/mktemp -d "$TEST_TMPDIR/gooarchy-repository-package.XXXXXX"
fi
exec /usr/bin/mktemp "$@"
EOF
cat >"$tmp/bin/pacman" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
if [[ " $* " == *' -Syy '* ]]; then exit 0; fi
case ${1:-} in
  -Si)
    package=${2##*/}
    case $package in
      wayfire) version=0.12.0-1 ;;
      scottland)
        printf 'Name : scottland\nVersion : %s\nPackager : Gooarchy\nDepends On : wayfire=0.12.0\n' "$TEST_CORE_VERSION"
        exit 0
        ;;
      scottland-sunlight)
        printf 'Name : scottland-sunlight\nVersion : %s\n' "${TEST_SUNLIGHT_VERSION:-$TEST_CORE_VERSION}"
        exit 0
        ;;
      cua-driver) version=0.1.0-1 ;;
      gooarchy) version=1.0-1 ;;
      gooarchy-flavorings) version=0.2.0-1 ;;
      xdg-desktop-portal-wlr-gooarchy) version=0.8.4-1 ;;
      *) exit 2 ;;
    esac
    printf 'Name : %s\nVersion : %s\n' "$package" "$version"
    ;;
  -Sp | -Sw)
    operation=$1
    case ${*: -1} in
      gooarchy/gooarchy) name=gooarchy; version=1.0-1 ;;
      "gooarchy/scottland=$TEST_CORE_VERSION") name=scottland; version=$TEST_CORE_VERSION ;;
      *) exit 2 ;;
    esac
    filename=$name-$version-x86_64.pkg.tar.zst
    if [[ $operation == -Sp ]]; then
      printf '%s %s\n' "$name" "$filename"
      exit 0
    fi
    cache=$TEST_PACMAN_CACHE
    while (($#)); do
      if [[ $1 == --cachedir ]]; then cache=$2; shift 2; else shift; fi
    done
    printf 'package fixture\n' >"$cache/$filename"
    ;;
  -Qq | -Q | -Qi) exec bash "$TEST_QUERY_FIXTURE" "$@" ;;
  -U)
    if [[ ${*: -1} == */scottland-"$TEST_CORE_VERSION"-x86_64.pkg.tar.zst ]]; then
      [[ -s ${*: -1} ]]
      sed -i '/^scottland[[:space:]]/d' "$TEST_INSTALLED_PACKAGES"
      printf 'scottland\t%s\tgooarchy\n' "$TEST_CORE_VERSION" >>"$TEST_INSTALLED_PACKAGES"
      exit 0
    fi
    # makepkg in this fixture produces local packages at version 1.0-1.
    for archive in "${@:2}"; do
      [[ $archive == *-1.0-1-any.pkg.tar.zst ]] || continue
      name=${archive##*/}
      printf '%s\t1.0-1\tlocal\n' "${name%-1.0-1-any.pkg.tar.zst}" >>"$TEST_INSTALLED_PACKAGES"
    done
    ;;
  -Syu)
    [[ " $* " == *" gooarchy/scottland "* && " $* " == *" gooarchy/scottland-sunlight=$TEST_CORE_VERSION "* ]]
    cp "$TEST_UPGRADED_PACKAGES" "$TEST_INSTALLED_PACKAGES"
    ;;
  -D | -S) exit 0 ;;
  *)
    echo "unexpected pacman command: $*" >&2
    exit 2
    ;;
esac
EOF
cat >"$tmp/bin/bsdtar" <<'EOF'
#!/usr/bin/env bash
printf 'source 0123456789abcdef0123456789abcdef01234567\n'
EOF
cat >"$tmp/bin/pacman-conf" <<'EOF'
#!/usr/bin/env bash
[[ $* == CacheDir ]] && printf '%s/\n' "$TEST_PACMAN_CACHE"
EOF
cat >"$tmp/bin/pacman-key" <<'EOF'
#!/usr/bin/env bash
exit 0
EOF
cat >"$tmp/bin/sudo" <<'EOF'
#!/usr/bin/env bash
case ${1:-} in
  pacman | pacman-key | bsdtar | test) exec "$@" ;;
  install | mv) exit 0 ;;
  rm)
    if [[ " $* " == *' /etc/'* ]]; then exit 0; fi
    exec /bin/rm "$@"
    ;;
  *)
    echo "unexpected privileged command: $*" >&2
    exit 97
    ;;
esac
EOF
cat >"$tmp/bin/makepkg" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
package=$(sed -nE "s/^pkgname=['\"]?([^'\"]+)['\"]?$/\1/p" PKGBUILD | head -n 1)
[[ -n $package ]]
archive=$PWD/$package-1.0-1-any.pkg.tar.zst
if [[ ${1:-} == --packagelist ]]; then
  : >"$archive"
  printf '%s\n' "$archive"
else
  printf '%s\n' "$package" >>"$TEST_BUILD_CALLS"
  : >"$archive"
fi
EOF
cat >"$tmp/bin/cargo" <<'EOF'
#!/usr/bin/env bash
printf '{"packages":[{"name":"scottland-source","manifest_path":"%s"}]}\n' "$TEST_SOURCE_MANIFEST"
EOF
cat >"$tmp/bin/jq" <<'EOF'
#!/usr/bin/env bash
cat >/dev/null
printf '%s\n' "$TEST_SOURCE_MANIFEST"
EOF
chmod +x "$tmp"/bin/*

export PATH="$tmp/bin:$PATH"
export GOOARCHY_PATH=$fixture
export GOOARCHY_INSTALL=$fixture/install
export GOOARCHY_BUILD=$tmp/build
export GOOARCHY_STATE=$tmp/state
export GOOARCHY_INSTALL_LOG_FILE=$tmp/install.log
export TEST_BUILD_CALLS=$tmp/build-calls.log
export TEST_TMPDIR=$tmp TEST_PACMAN_CACHE=$tmp/pacman-cache
mkdir -p "$TEST_PACMAN_CACHE"
export TEST_SOURCE_ROOT=$tmp/scottland-source
export TEST_SOURCE_MANIFEST=$tmp/scottland-source/Cargo.toml
export TEST_QUERY_FIXTURE="$repo_root/tests/fixtures/pacman-query.sh"
export TEST_INSTALLED_PACKAGES="$tmp/installed.tsv"
export TEST_CORE_VERSION=0.4.18.r1234.geeb4042.wf0.12.0-9
: >"$TEST_INSTALLED_PACKAGES"
: >"$TEST_BUILD_CALLS"
: >"$GOOARCHY_INSTALL_LOG_FILE"

run_packaging() {
  bash -eE -o pipefail "$GOOARCHY_INSTALL/packaging/$1.sh" </dev/null >"$tmp/$1.out" 2>&1 || {
    cat "$tmp/$1.out" >&2
    return 1
  }
}

reject_pair() {
  local expected=$1
  if run_packaging repository >"$tmp/rejection.out" 2>&1; then
    echo "Installer accepted an invalid Scottland pair (expected: $expected)." >&2
    exit 1
  fi
  grep -Fq "$expected" "$tmp/rejection.out" || { cat "$tmp/rejection.out" >&2; return 1; }
}

TEST_SUNLIGHT_VERSION=0.4.18.r1234.geeb4042.wf0.11.0-9 reject_pair 'requires a repository Sunlight package matching Core'
TEST_CORE_VERSION=0.4.18.r1234.gaccbaf2.wf0.12.0-9 reject_pair 'requires a repository Core package built from its pinned source'
TEST_CORE_VERSION=0.4.18.r1234.geeb4042.wf0.12.0-8 reject_pair 'requires a repository Core package built from its pinned source'

run_packaging repository
grep -Fq "Warning: the installer checkout's Git commit is unreadable; treating it as different from published source commit" \
  "$GOOARCHY_STATE/reports.log"
grep -Fqx 'GOOARCHY_CHECKOUT_COMMIT=unknown' "$GOOARCHY_STATE/repository-plan.sh"
grep -Fqx 'GOOARCHY_BUILD_LOCAL_GOOARCHY=1' "$GOOARCHY_STATE/repository-plan.sh"
grep -Fqx 'GOOARCHY_SCOTTLAND_SUNLIGHT_TARGET=gooarchy/scottland-sunlight=0.4.18.r1234.geeb4042.wf0.12.0-9' \
  "$GOOARCHY_STATE/repository-plan.sh"

run_packaging gooarchy
[[ $(cat "$TEST_BUILD_CALLS") == $'gooarchy\ngooarchy-flavorings' ]]
grep -Fq 'unknown checkout commit because it could not be read' "$GOOARCHY_STATE/reports.log"
awk -F '\t' '$1 == "gooarchy" && $3 == "unknown" { found=1 } END { exit !found }' \
  "$GOOARCHY_STATE/builds.tsv"

(
  export GOOARCHY_PATH=$fixture
  pkgdir=$tmp/package-root
  srcdir=$tmp/src
  startdir=$fixture/packaging/arch
  source "$fixture/packaging/arch/PKGBUILD"
  package
)
grep -Fqx 'source 0123456789abcdef0123456789abcdef01234567' \
  "$tmp/package-root/usr/share/gooarchy/build-info"
[[ -x $tmp/package-root/usr/lib/gooarchy/tools/base/gooarchy-software ]]
[[ -f $tmp/package-root/usr/share/licenses/gooarchy/scottland-source/LICENSE ]]

# Retry against the same pre-upgrade database, then let the package consumers read
# the saved plan after the normal upgrade has replaced the installed versions.
export TEST_UPGRADED_PACKAGES="$tmp/upgraded.tsv"
export TEST_CHECKOUT_COMMIT=0123456789abcdef0123456789abcdef01234567
printf '%s\n' $'scottland\t0.4.13-2\tlocal' $'gooarchy\t0.9-2\tlocal' \
  $'gooarchy-flavorings\t0.1-1\tgooarchy' \
  $'xdg-desktop-portal-wlr-gooarchy\t0.8.3-1\tgooarchy\txdg-desktop-portal-wlr' >"$TEST_INSTALLED_PACKAGES"
printf 'scottland\tfixture\toldrevision\t0.4.13-2\tdate\tbranch\ttest/previous\n' >>"$GOOARCHY_STATE/builds.tsv"
plan=$GOOARCHY_STATE/repository-plan.sh
run_packaging repository
cp "$plan" "$tmp/first-plan"
run_packaging repository
diff -u "$tmp/first-plan" "$plan"
(
  source "$plan"
  [[ $GOOARCHY_REPLACE_SCOTTLAND == 1 && $GOOARCHY_PREVIOUS_SCOTTLAND_VERSION == 0.4.13-2 ]]
  [[ $GOOARCHY_PREVIOUS_SCOTTLAND_REF_KIND == branch && $GOOARCHY_PREVIOUS_SCOTTLAND_REF == test/previous ]]
  [[ $GOOARCHY_PREVIOUS_GOOARCHY_INSTALLED == 1 && $GOOARCHY_PREVIOUS_GOOARCHY_REPOSITORY_COPY == 0 ]]
  [[ $GOOARCHY_PREVIOUS_FLAVORINGS_INSTALLED == 1 && $GOOARCHY_PREVIOUS_FLAVORINGS_REPOSITORY_COPY == 1 ]]
  [[ $GOOARCHY_PREVIOUS_FLAVORINGS_VERSION == 0.1-1 ]]
  [[ $GOOARCHY_PREVIOUS_ARCH_PORTAL_INSTALLED == 0 && -z $GOOARCHY_PREVIOUS_ARCH_PORTAL_VERSION ]]
)
printf '%s\n' $'gooarchy\t1.0-1\tgooarchy' $'gooarchy-flavorings\t0.2.0-1\tgooarchy' \
  $'xdg-desktop-portal-wlr-gooarchy\t0.8.4-1\tgooarchy\txdg-desktop-portal-wlr' >"$TEST_UPGRADED_PACKAGES"
for name in scottland scottland-sunlight; do
  printf '%s\t%s\tgooarchy\n' "$name" "$TEST_CORE_VERSION" >>"$TEST_UPGRADED_PACKAGES"
done
run_packaging base
run_packaging gooarchy
run_packaging xdg-desktop-portal-wlr
grep -F "Replaced local scottland 0.4.13-2 with Gooarchy repository scottland $TEST_CORE_VERSION" "$GOOARCHY_STATE/reports.log" |
  grep -F 'To go back, run GOOARCHY_SCOTTLAND_REF=test/previous GOOARCHY_SCOTTLAND_REF_KIND=branch ./install.sh'
grep -F 'Replaced local gooarchy 0.9-2 with Gooarchy repository gooarchy 1.0-1' "$GOOARCHY_STATE/reports.log" |
  grep -F 'To go back, restore the previous local checkout'
grep -F 'Updated signed Gooarchy xdg-desktop-portal-wlr-gooarchy from 0.8.3-1 to 0.8.4-1' "$GOOARCHY_STATE/reports.log" |
  grep -F 'reinstall the previous xdg-desktop-portal-wlr-gooarchy 0.8.3-1 archive'

# A real Arch portal takes the opposite recovery path from its virtual provider.
sed -i '/^xdg-desktop-portal-wlr-gooarchy[[:space:]]/d' "$TEST_INSTALLED_PACKAGES"
printf 'xdg-desktop-portal-wlr\t0.8.2-1\tarch\n' >>"$TEST_INSTALLED_PACKAGES"
run_packaging repository
(
  source "$plan"
  [[ $GOOARCHY_REPLACE_SCOTTLAND == 0 && $GOOARCHY_PREVIOUS_SCOTTLAND_VERSION == "$TEST_CORE_VERSION" ]]
  [[ $GOOARCHY_PREVIOUS_PORTAL_INSTALLED == 0 && -z $GOOARCHY_PREVIOUS_PORTAL_VERSION ]]
)
cp "$TEST_UPGRADED_PACKAGES" "$TEST_INSTALLED_PACKAGES"
run_packaging xdg-desktop-portal-wlr
grep -F 'Replaced Arch xdg-desktop-portal-wlr 0.8.2-1' "$GOOARCHY_STATE/reports.log" |
  grep -F 'run sudo pacman -S xdg-desktop-portal-wlr to restore'

# Exercise historical checkout pins through sources.conf and the installer.
set_pin() {
  sed -i "s/^GOOARCHY_SCOTTLAND_PIN_REF=.*/GOOARCHY_SCOTTLAND_PIN_REF=$1/" "$fixture/install/sources.conf"
}
while read -r pin version; do
  set_pin "$pin"
  TEST_CORE_VERSION=$version run_packaging repository
  (
    source "$plan"
    [[ $GOOARCHY_REPOSITORY_SCOTTLAND_VERSION == "$version" ]]
    [[ $GOOARCHY_SCOTTLAND_TARGET == gooarchy/scottland ]]
    [[ $GOOARCHY_SCOTTLAND_SUNLIGHT_TARGET == "gooarchy/scottland-sunlight=$version" ]]
  )
done <<'PAIRS'
v0.4.1-rc1 0.4.1-1
v0.4.3-rc1 0.4.3-1
v0.4.4-rc1 0.4.4-1
v0.4.13-rc2 0.4.13-2
v0.4.14-rc1 0.4.14-1
v0.4.15-rc1 0.4.15-1
v0.4.16-rc1 0.4.16-1
v0.4.18-rc1 0.4.18.r1234.gc3674c8.wf0.12.0-1
v0.4.18-rc2 0.4.18.r1234.g0c52284.wf0.12.0-8
v0.4.18-rc3 0.4.18.r1234.g0b9775b.wf0.12.0-9
v0.4.18-rc4 0.4.18.r1234.gd88969c.wf0.12.0-9
v0.4.18-rc5 0.4.18.r1234.g132aa7f.wf0.12.0-9
v0.4.18-rc6 0.4.18.r1234.ge86745f.wf0.12.0-9
v0.4.18-rc7 0.4.18.r1234.g35ee26c.wf0.12.0-9
v0.4.18-rc8 0.4.18.r1234.gb025160.wf0.12.0-9
v0.4.18-rc9 0.4.18.r1234.gaccbaf2.wf0.12.0-9
v0.4.18-rc10 0.4.18.r1234.geeb4042.wf0.12.0-9
PAIRS
set_pin v0.4.13-rc2
TEST_CORE_VERSION=0.4.13-1 reject_pair 'requires repository scottland 0.4.13-2'
TEST_CORE_VERSION=0.4.13-2 TEST_SUNLIGHT_VERSION=0.4.13-1 reject_pair 'requires repository scottland-sunlight 0.4.13-2'
GOOARCHY_SCOTTLAND_REF=v0.4.13 run_packaging repository
(
  source "$plan"
  [[ $GOOARCHY_BUILD_LOCAL_SCOTTLAND == 1 && -z $GOOARCHY_SCOTTLAND_TARGET && -z $GOOARCHY_SCOTTLAND_SUNLIGHT_TARGET ]]
)

printf 'Repository plan, retry and recovery checks passed.\n'
