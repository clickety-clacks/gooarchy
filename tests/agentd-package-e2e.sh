#!/usr/bin/env bash
# Recipe staging coverage; release acceptance separately checks the actual archives.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
recipe=$root/packaging/arch/agentd
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
source "$recipe/PKGBUILD"
srcdir=$work/source
mkdir -p "$srcdir/$_release_dir/docs"

# Fetch the recipe's real immutable guide and license, checking their declared hashes.
# Binary payload fixtures keep this journey focused on the package functions.
for index in 1 2; do
  entry=${source[$index]}
  name=${entry%%::*}
  url=${entry#*::}
  curl --fail --location --silent --show-error "$url" -o "$srcdir/$name"
  printf '%s  %s\n' "${sha256sums[$index]}" "$srcdir/$name" | sha256sum --check -
done
[[ ${source[1]} == *"/${_readme_commit}/docs/installed-README.md" ]]
[[ $_readme_commit =~ ^[0-9a-f]{40}$ ]]
printf '#!/bin/sh\nexit 0\n' > "$srcdir/$_release_dir/agentd"
cp "$srcdir/$_release_dir/agentd" "$srcdir/$_release_dir/agentd-attention"
printf 'Attention bridge fixture\n' > "$srcdir/$_release_dir/docs/agentd-attention.md"
cp "$recipe/agentd.service" "$recipe/agentd-attention.service" "$srcdir/"
# A release archive's old developer README must never win over the pinned guide.
printf 'Developer checkout README fixture\n' > "$srcdir/$_release_dir/README.md"

pkgdir=$work/agentd
package_agentd
cmp "$srcdir/$_readme_source" "$pkgdir/usr/share/doc/agentd/README.md"
guide=$pkgdir/usr/share/doc/agentd/README.md
grep -Fq '### Arch packages' "$guide"
grep -Fq 'systemctl --user enable --now agentd.service' "$guide"
grep -Fq 'agentd list' "$guide"
[[ $(stat -c '%a' "$guide") == 644 ]]
test -x "$pkgdir/usr/bin/agentd"
cmp "$recipe/agentd.service" "$pkgdir/usr/lib/systemd/user/agentd.service"
test ! -e "$pkgdir/usr/bin/agentd-attention"

pkgdir=$work/attention
package_agentd-attention
[[ ${#depends[@]} == 1 && ${depends[0]} == "agentd=${pkgver}-${pkgrel}" ]]
test -x "$pkgdir/usr/bin/agentd-attention"
cmp "$recipe/agentd-attention.service" "$pkgdir/usr/lib/systemd/user/agentd-attention.service"
test ! -e "$pkgdir/usr/bin/agentd"
printf 'Agentd %s-%s stages the pinned installed guide and matching optional bridge dependency.\n' "$pkgver" "$pkgrel"
