#!/usr/bin/env bash
set -euo pipefail

source_dir=$1
build_dir=$2
version=$3
mkdir -m 700 -- "$build_dir"
cp -a -- "$source_dir/packaging/arch/." "$build_dir/"
recipe="$build_dir/PKGBUILD"
updated=$(mktemp)
trap 'rm -f -- "$updated"' EXIT

# Only the Core package's reviewed dependency declaration may be rewritten.
awk -v version="$version" -v quote="'" '
  $0 == "_root=\"$startdir/../..\"" {
    $0 = "_root=\"$startdir/../scottland-source\""
    roots++
  }
  $0 == "package_scottland() {" { core = 1; sections++ }
  /^}/ { core = 0 }
  core && /^  depends=/ {
    declarations++
    prefix = "  depends=("
    wayfire = quote "wayfire" quote
    git = quote "git" quote " "
    if (index($0, prefix wayfire " ") == 1 ||
        index($0, prefix git wayfire " ") == 1) {
      sub(wayfire, quote "wayfire=" version quote)
      if (index($0, prefix quote "wayfire=" version quote " ") == 1 ||
          index($0, prefix git quote "wayfire=" version quote " ") == 1) pinned++
    }
  }
  { print }
  END { if (roots != 1 || sections != 1 || declarations != 1 || pinned != 1) exit 1 }
' "$recipe" >"$updated"
cat "$updated" >"$recipe"
