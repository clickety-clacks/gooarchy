#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

write_recipe() {
  printf '%s\n' "depends=('wayfire' 'git')" 'package_scottland() {' "  depends=($1)" \
    '}' 'package_scottland_sunlight() {' "  depends=('wayfire' 'scottland')" '}'
}

for ordering in "'wayfire' 'git'" "'git' 'wayfire'"; do
  write_recipe "$ordering 'cairo'" >"$scratch/PKGBUILD"
  write_recipe "${ordering/wayfire/wayfire=0.11.0} 'cairo'" >"$scratch/expected"
  bash "$root/packaging/repository/pin-scottland-wayfire.sh" "$scratch/PKGBUILD" 0.11.0
  cmp "$scratch/expected" "$scratch/PKGBUILD"
done

for unsupported in "'git' 'cairo'" "'cairo' 'wayfire'"; do
  write_recipe "$unsupported" >"$scratch/PKGBUILD"
  cp "$scratch/PKGBUILD" "$scratch/expected"
  if bash "$root/packaging/repository/pin-scottland-wayfire.sh" "$scratch/PKGBUILD" 0.11.0; then
    printf 'Unexpected acceptance of a Core declaration containing %s\n' "$unsupported" >&2
    exit 1
  fi
  cmp "$scratch/expected" "$scratch/PKGBUILD"
done
