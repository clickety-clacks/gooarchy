#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
recipe=$repo_root/packaging/arch/cua-driver/PKGBUILD
service=$repo_root/packaging/arch/cua-driver/cua-driver.service

source "$recipe"

# Exercise the package function with a small upstream-shaped archive.
if [[ -n ${POOL_RUN_ID:-} ]]; then
  tmp_parent=$PWD/scratch/$POOL_RUN_ID
  mkdir -p "$tmp_parent"
  tmp=$(mktemp -d "$tmp_parent/run.XXXXXX")
else
  tmp=$(mktemp -d)
fi
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/src" "$tmp/release/wayland-helper"
cat >"$tmp/release/cua-driver" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$CUA_TEST_UPSTREAM_LOG"
EOF
printf '%s\n' fixture >"$tmp/release/cua-cursor-theme"
printf '%s\n' fixture >"$tmp/release/libcua_driver_sdk.so"
printf '%s\n' fixture >"$tmp/release/cua_driver_node_runtime.node"
chmod +x "$tmp/release/cua-driver" "$tmp/release/cua-cursor-theme"
printf '%s\n' fixture >"$tmp/release/wayland-helper/extension.js"
tar -czf "$tmp/src/cua-driver-rs-${pkgver}-linux-x86_64-binary.tar.gz" -C "$tmp/release" .
cp -- "$service" "$tmp/src/cua-driver.service"
cp -- "$(dirname -- "$recipe")/cua-driver-wrapper.sh" "$tmp/src/cua-driver-wrapper.sh"
printf 'MIT License\nfixture\n' >"$tmp/src/LICENSE.md"

srcdir=$tmp/src
pkgdir=$tmp/pkg
package
[[ -x $pkgdir/usr/lib/cua-driver/cua-driver-upstream ]]
[[ -x $pkgdir/usr/lib/cua-driver/cua-driver ]]
[[ $(readlink "$pkgdir/usr/bin/cua-driver") == /usr/lib/cua-driver/cua-driver ]]
[[ $(readlink "$pkgdir/usr/bin/cua-cursor-theme") == /usr/lib/cua-driver/cua-cursor-theme ]]
[[ $(readlink "$pkgdir/usr/lib/systemd/user/graphical-session.target.wants/cua-driver.service") == ../cua-driver.service ]]
cmp -- "$service" "$pkgdir/usr/lib/systemd/user/cua-driver.service"
cmp -- "$tmp/src/LICENSE.md" "$pkgdir/usr/share/licenses/cua-driver/LICENSE"

package_archive=
if command -v makepkg >/dev/null 2>&1; then
  mkdir -p "$tmp/sources" "$tmp/build" "$tmp/packages"
  (
    cd "$(dirname "$recipe")"
    SRCDEST=$tmp/sources BUILDDIR=$tmp/build PKGDEST=$tmp/packages \
      makepkg --noconfirm --force --cleanbuild --nosign
  )
  archive=$(find "$tmp/packages" -type f -name 'cua-driver-0.38.0-1-x86_64.pkg.tar.*' -print -quit)
  [[ -n $archive && -s $archive ]]
  package_archive=$archive
  bsdtar -xOf "$archive" .PKGINFO >"$tmp/pkginfo"
  grep -Fxq 'pkgname = cua-driver' "$tmp/pkginfo"
  grep -Fxq 'pkgver = 0.38.0-1' "$tmp/pkginfo"
  bsdtar -tf "$archive" | grep -Eq '(^|/)usr/lib/systemd/user/graphical-session.target.wants/cua-driver.service$'
  bsdtar -tf "$archive" | grep -Eq '(^|/)usr/lib/cua-driver/cua-driver$'
  bsdtar -tf "$archive" | grep -Eq '(^|/)usr/lib/cua-driver/cua-driver-upstream$'
  sha256sum "$archive"
else
  echo 'makepkg unavailable; unsigned archive build skipped.'
fi

bash "$repo_root/tests/cua-driver-pacman-ownership-test.sh"
bash "$repo_root/tests/cua-driver-install-start-check-test.sh"
echo 'cua-driver package and installer checks passed.'
