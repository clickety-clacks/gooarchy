#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
recipe=$repo_root/packaging/gooarchy-flavorings/PKGBUILD
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

selected_source() {
  bash -c 'source "$1"; printf "%s\n" "${source[0]}"' _ "$1"
}

expect_rejected() {
  local variant=$1
  if bash -c 'source "$1"' _ "$variant" >/dev/null 2>&1; then
    printf 'expected invalid Flavorings source selectors to fail: %s\n' "$variant" >&2
    return 1
  fi
}

empty_tag_recipe=$tmp/empty-tag.PKGBUILD
sed 's/^_tag=.*/_tag=/' "$recipe" >"$empty_tag_recipe"
expect_rejected "$empty_tag_recipe"

tag_recipe=$tmp/tag.PKGBUILD
sed 's/^_tag=.*/_tag=v0.2.3/' "$recipe" >"$tag_recipe"
tag_source=$(selected_source "$tag_recipe")
[[ $tag_source == 'gooarchy-flavorings::git+https://github.com/clickety-clacks/gooarchy-flavorings.git#tag=v0.2.3' ]]

release_candidate_recipe=$tmp/release-candidate.PKGBUILD
sed 's/^_tag=.*/_tag=v0.1.0-rc1/' "$recipe" >"$release_candidate_recipe"
expect_rejected "$release_candidate_recipe"

branch_recipe=$tmp/branch.PKGBUILD
cat "$tag_recipe" >"$branch_recipe"
printf '_branch=main\n' >>"$branch_recipe"
expect_rejected "$branch_recipe"

printf 'Flavorings PKGBUILD source selector checks passed.\n'
