#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

write_recipe() {
  printf '%s\n' '_root="$startdir/../.."' "depends=('wayfire' 'git')" \
    'build() {' '  [[ -z "$(git -C "$_root" status --porcelain --untracked-files=all)" ]]' \
    '  git -C "$_root" rev-parse HEAD' '}' \
    'package_scottland() {' "  depends=($1)" '}' \
    'package_scottland_sunlight() {' "  depends=('wayfire' 'scottland')" '}'
}

prepare_fixture() {
  local trial=$1 ordering=$2
  source="$trial/scottland-source"
  overlay="$trial/recipe"
  mkdir -p "$source/packaging/arch"
  write_recipe "$ordering" >"$source/packaging/arch/PKGBUILD"
  touch "$source/packaging/arch/scottland.install"
  git -C "$source" init -q
  git -C "$source" add packaging
  git -C "$source" -c user.name=Fixture -c user.email=fixture@example.invalid commit -qm 'Fixture source'
}

for ordering in "'wayfire' 'git'" "'git' 'wayfire'"; do
  prepare_fixture "$(mktemp -d "$scratch/order.XXXXXX")" "$ordering 'cairo'"
  write_recipe "${ordering/wayfire/wayfire=0.11.0} 'cairo'" |
    sed 's|^_root=.*|_root="$startdir/../scottland-source"|' >"$scratch/expected"
  bash "$root/packaging/repository/prepare-scottland-recipe.sh" "$source" "$overlay" 0.11.0
  cmp "$scratch/expected" "$overlay/PKGBUILD"
  test -f "$overlay/scottland.install"
  test -z "$(git -C "$source" status --porcelain --untracked-files=all)"
  test "$(startdir="$overlay" bash -ec 'source "$startdir/PKGBUILD"; build')" = \
    "$(git -C "$source" rev-parse HEAD)"
done

for unsupported in "'git' 'cairo'" "'cairo' 'wayfire'"; do
  prepare_fixture "$(mktemp -d "$scratch/reject.XXXXXX")" "$unsupported"
  if bash "$root/packaging/repository/prepare-scottland-recipe.sh" "$source" "$overlay" 0.11.0; then
    printf 'Unexpected acceptance of a Core declaration containing %s\n' "$unsupported" >&2
    exit 1
  fi
  test -z "$(git -C "$source" status --porcelain --untracked-files=all)"
done
