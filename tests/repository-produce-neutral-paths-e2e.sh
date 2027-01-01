#!/bin/bash
# Run the repository producer (packaging/repository/produce.sh) with real makepkg as an ordinary
# build user whose TMPDIR, GOOARCHY_BUILD_TMPDIR and BUILDDIR all point into their home directory.
# makepkg writes builddir and startdir into every package's public .BUILDINFO, so the archive in the
# finished transfer bundle must name only the producer's private /var/tmp workspace, never the
# operator's home or environment.
#
# The producer reads the latest public release; a curl shim serves a small signed base release
# signed by a test key. The recipes are synthetic arch=any packages.
#
# The same run checks release ordering: a rebuild replaces its published package only when its
# version is newer. One recipe raises the last segment of a dotted pkgrel (2.1 to 2.2), as a
# Gooarchy kernel release bump does; the other keeps its published version, so the producer
# refuses it and the transfer keeps the published file.
#
# The journey adds a user, so run it as root only in a disposable Arch container.
set -euo pipefail
for tool in makepkg fakeroot repo-add vercmp bsdtar gpg git jq python3 runuser useradd zstd; do
  command -v "$tool" >/dev/null || { echo "This journey needs $tool from a disposable Arch environment." >&2; exit 2; }
done
[[ $(id -u) == 0 ]] || { echo 'Run this journey as root in a disposable Arch container.' >&2; exit 2; }
[[ $(uname -m) == x86_64 ]] || { echo 'The producer requires an x86_64 machine.' >&2; exit 2; }

repo_root=$(cd "$(dirname "$0")/.." && pwd)
builder=e2e-operator
builder_home=/home/$builder
package=gooarchy-e2e-neutral-paths
unbumped=gooarchy-e2e-unbumped
root=$(mktemp -d)
chmod 755 "$root"
cleanup() {
  rm -rf -- "$root"
  userdel -r "$builder" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
  echo "FAIL: $*" >&2
  [[ -f $root/produce.log ]] && { echo '--- produce.log' >&2; cat "$root/produce.log" >&2; }
  exit 1
}

useradd --create-home --home-dir "$builder_home" "$builder"
as_builder() { runuser -u "$builder" -- "$@"; }

# A test signing key stands in for the committed Gooarchy key.
export GNUPGHOME=$root/gnupg
mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --passphrase '' --quick-gen-key 'Gooarchy E2E <e2e@example.invalid>' ed25519 sign never
fingerprint=$(gpg --batch --with-colons --fingerprint | awk -F: '$1 == "fpr" {print $10; exit}')

# The published base release holds signed cua-driver, $package 1-2.1 and $unbumped 1-1. The
# producer retains cua-driver, replaces $package with its 1-2.2 rebuild, and refuses the
# $unbumped rebuild because it is not newer.
release=$root/release
mkdir -p "$release" "$root/base-db"
base_assets=(gooarchy.db)
publish_base() {
  local name=$1 version=$2 file=$1-$2-any.pkg.tar
  mkdir -p "$root/base-package/$name"
  printf 'pkgname = %s\npkgbase = %s\npkgver = %s\npkgdesc = Gooarchy producer fixture\nurl = https://example.invalid\nbuilddate = 0\npackager = Gooarchy\nsize = 0\narch = any\nlicense = custom\n' \
    "$name" "$name" "$version" >"$root/base-package/$name/.PKGINFO"
  (cd "$root/base-package/$name" && bsdtar -cf "$release/$file" .PKGINFO)
  repo-add -q "$root/base-db/gooarchy.db.tar.gz" "$release/$file"
  base_assets+=("$file")
}
publish_base cua-driver 1-1
publish_base "$package" 1-2.1
publish_base "$unbumped" 1-1
cp -- "$root/base-db/gooarchy.db.tar.gz" "$release/gooarchy.db"
for asset in "${base_assets[@]}"; do
  gpg --batch --yes --detach-sign --output "$release/$asset.sig" "$release/$asset"
done
chmod -R a+rX "$release"

shims=$root/bin
mkdir -p "$shims"
cat >"$shims/curl" <<'EOF'
#!/bin/bash
# Serve the producer's public release reads from the local base-release fixture.
out= url= write_out=
while (($#)); do
  case $1 in
    --output) out=$2; shift 2 ;;
    --write-out) write_out=$2; shift 2 ;;
    -*) shift ;;
    *) url=$1; shift ;;
  esac
done
case $url in
  https://api.github.com/repos/clickety-clacks/gooarchy/releases/latest)
    printf '{"tag_name":"e2e-base","draft":false,"prerelease":false}\n' >"$out"
    [[ -z $write_out ]] || printf '200'
    ;;
  https://github.com/clickety-clacks/gooarchy/releases/download/e2e-base/*)
    cp -- "$RELEASE_FIXTURE/${url##*/}" "$out"
    ;;
  *)
    echo "unexpected curl URL: $url" >&2
    exit 22
    ;;
esac
EOF
chmod 755 "$shims" "$shims/curl"

# The operator's Gooarchy main checkout: the real producer, a test key, and two synthetic recipes.
checkout=$builder_home/src/gooarchy
as_builder mkdir -p "$checkout/packaging/keys" "$checkout/packaging/arch/$package" \
  "$checkout/packaging/arch/$unbumped" "$checkout/install"
cp -a "$repo_root/packaging/repository" "$checkout/packaging/"
cp "$repo_root/install/sources.conf" "$checkout/install/"
gpg --batch --armor --export "$fingerprint" >"$checkout/packaging/keys/gooarchy.asc"
printf '%s\n' "$fingerprint" >"$checkout/packaging/keys/gooarchy.fingerprint"
write_recipe() {
  local name=$1 pkgrel=$2
  cat >"$checkout/packaging/arch/$name/PKGBUILD" <<EOF
pkgname=$name
pkgver=1
pkgrel=$pkgrel
pkgdesc='Gooarchy producer fixture'
arch=(any)
url=https://example.invalid
license=(MIT)
options=(!debug !strip)

build() {
  printf 'fixture\n' >"\$srcdir/fixture"
}

package() {
  install -Dm644 "\$srcdir/fixture" "\$pkgdir/usr/share/$name/fixture"
}
EOF
}
write_recipe "$package" 2.2
write_recipe "$unbumped" 1
chown -R "$builder:$builder" "$builder_home"
as_builder git -C "$checkout" init -q -b main
as_builder git -C "$checkout" add -A
as_builder git -C "$checkout" -c user.name='Gooarchy E2E' -c user.email=e2e@example.invalid \
  commit -q -m 'Producer fixture'

# Every location the operator's environment offers for temporary or build files is in their home.
operator_tmp=$builder_home/tmp
operator_build_tmp=$builder_home/build-tmp
operator_builddir=$builder_home/makepkg-build
as_builder mkdir -p "$operator_tmp" "$operator_build_tmp" "$operator_builddir"
output=$builder_home/transfer

runuser -u "$builder" -- env -i \
  HOME="$builder_home" USER="$builder" LOGNAME="$builder" LANG=C.UTF-8 \
  PATH="$shims:/usr/local/sbin:/usr/local/bin:/usr/bin" \
  RELEASE_FIXTURE="$release" \
  TMPDIR="$operator_tmp" GOOARCHY_BUILD_TMPDIR="$operator_build_tmp" BUILDDIR="$operator_builddir" \
  bash "$checkout/packaging/repository/produce.sh" --output "$output" "$package" "$unbumped" \
  >"$root/produce.log" 2>&1 || fail 'the producer did not create a transfer bundle'
grep -Fq "Transfer bundle: $output" "$root/produce.log" || fail 'the producer did not report its transfer bundle'
[[ -f $output/payload/cua-driver-1-1-any.pkg.tar ]] || fail 'the transfer did not retain the base package'


# Release ordering: 1-2.2 is newer than the published 1-2.1 and replaces it; the unbumped rebuild is
# refused and the published $unbumped file stays in the transfer.
[[ ! -e $output/payload/$package-1-2.1-any.pkg.tar ]] || fail "the transfer kept the published $package 1-2.1 beside its 1-2.2 rebuild"
grep -Fq "Refused $unbumped: new version 1-1 is not newer than published version 1-1;" "$root/produce.log" ||
  fail "the producer did not report refusing the unbumped $unbumped rebuild"
[[ -f $output/payload/$unbumped-1-1-any.pkg.tar ]] || fail "the transfer did not keep the published $unbumped file"
[[ ! -e $output/payload/$unbumped-1-1-any.pkg.tar.zst ]] || fail "the transfer shipped the refused $unbumped rebuild"

archive=$output/payload/$package-1-2.2-any.pkg.tar.zst
[[ -f $archive ]] || fail "the transfer has no $package archive: $(ls "$output/payload")"
buildinfo=$(bsdtar -xOf "$archive" .BUILDINFO) || fail 'the produced archive has no .BUILDINFO'
builddir=$(sed -n 's/^builddir = //p' <<<"$buildinfo")
startdir=$(sed -n 's/^startdir = //p' <<<"$buildinfo")
printf 'Recorded builddir: %s\nRecorded startdir: %s\n' "$builddir" "$startdir"

[[ $builddir =~ ^/var/tmp/gooarchy-produce\.[A-Za-z0-9]{6}/build$ ]] ||
  fail "builddir is not the producer's private /var/tmp workspace: ${builddir:-<missing>}"
[[ $startdir =~ ^/var/tmp/gooarchy-produce\.[A-Za-z0-9]{6}/recipe-[0-9a-f]{12}$ ]] ||
  fail "startdir is not the producer's private recipe copy: ${startdir:-<missing>}"
[[ ${builddir%/build} == "${startdir%/recipe-*}" ]] || fail 'builddir and startdir name different workspaces'
! grep -Fq -e "$builder_home" -e "$builder" <<<"$buildinfo" ||
  fail ".BUILDINFO names the operator's home or account: $(grep -F -e "$builder_home" -e "$builder" <<<"$buildinfo")"

# The operator's directories were offered but not used, and the private workspace is gone.
[[ -z $(find "$operator_tmp" "$operator_build_tmp" -name 'gooarchy-produce.*' -print -quit) ]] ||
  fail 'the producer created its workspace under TMPDIR or GOOARCHY_BUILD_TMPDIR'
[[ -z $(find "$operator_builddir" -mindepth 1 -print -quit) ]] || fail 'makepkg built in the inherited BUILDDIR'
[[ ! -e ${builddir%/build} ]] || fail 'the producer left its private workspace behind'

printf 'Producer neutral build path and release ordering journey passed.\n'
