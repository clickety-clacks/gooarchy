# Scottland is built locally only when its source pin is explicitly overridden. Otherwise the
# repository package is selected in base.sh's system-upgrade transaction so its exact Wayfire
# dependency stays atomic with Arch's update.
source "$GOOARCHY_INSTALL/helpers/packages.sh"
source "$GOOARCHY_INSTALL/helpers/repository.sh"
source "$GOOARCHY_INSTALL/helpers/logging.sh"
source "$GOOARCHY_INSTALL/sources.conf"
load_repository_plan

# Move the two Sunlight files of an older recipe's core package into a scottland-sunlight split
# that requires the exact core, as newer recipes declare it.
stage_scottland_sunlight() {
  local recipe=$1 updated
  updated=$(awk -v q="'" '
    BEGIN {
      autostart = "  install -Dm755 \"$_root/core/autostart.d/07-solar-theme\" \"$pkgdir/usr/lib/scottland/autostart.d/07-solar-theme\""
      scheduler = "  install -Dm755 \"$_root/core/libexec/scottland-solar-theme\" \"$pkgdir/usr/lib/scottland/libexec/scottland-solar-theme\""
    }
    /^pkgname=\(scottland / { names += sub(/^pkgname=\(scottland /, "pkgname=(scottland scottland-sunlight ") }
    $0 == "package_scottland() {" { core = 1 }
    core && /^}/ { core = 0 }
    core && $0 == autostart { autostarts++; next }
    core && $0 == scheduler { schedulers++; next }
    { print }
    END {
      if (names != 1 || autostarts != 1 || schedulers != 1) exit 1
      print ""
      print "package_scottland-sunlight() {"
      print "  pkgdesc=\"Sunrise and sunset transition scheduler for Scottland\""
      print "  arch=(" q "any" q ")"
      print "  depends=(\"scottland=${pkgver}-${pkgrel}\")"
      print autostart
      print scheduler
      print "}"
    }
  ' "$recipe") || return 1
  printf '%s\n' "$updated" >"$recipe"
}

if ((GOOARCHY_BUILD_LOCAL_SCOTTLAND)); then
  # The recipe builds only from a clean full-history checkout, so stage it outside the source the
  # way the repository producer does.
  src=$GOOARCHY_BUILD/scottland-source
  recipe=$GOOARCHY_BUILD/scottland-recipe
  checkout_source "$GOOARCHY_SCOTTLAND_REPO" "$GOOARCHY_SCOTTLAND_REF" "$src" \
    "$GOOARCHY_SCOTTLAND_SOURCE_KIND"

  rev=$(git -C "$src" rev-parse HEAD)
  count=$(git -C "$src" rev-list --count HEAD)
  wayfire=$(pacman -Q wayfire | awk '{print $2}')
  wayfire=${wayfire#*:}
  wayfire=${wayfire%-*}
  upstream=$(sed -n 's/^pkgver=//p' "$src/packaging/arch/PKGBUILD")
  version="$upstream.r$count.g${rev:0:7}.wf$wayfire"
  rm -rf -- "$recipe"
  bash "$GOOARCHY_PATH/packaging/repository/prepare-scottland-recipe.sh" "$src" "$recipe" "$wayfire" &&
    sed -i "s/^pkgver=.*/pkgver=$version/" "$recipe/PKGBUILD" &&
    grep -q "^pkgver=$version\$" "$recipe/PKGBUILD" || {
    echo "Scottland's PKGBUILD has changed shape; can't set the build identity" >&2
    exit 1
  }
  report "Building Scottland locally from $GOOARCHY_SCOTTLAND_SOURCE_KIND pin $GOOARCHY_SCOTTLAND_REF because the pin is overridden; the repository copy is skipped. To return, unset GOOARCHY_SCOTTLAND_REF and rerun install.sh."
  echo "Scottland ${rev:0:12} ($(git -C "$src" log -1 --format=%s)) for Wayfire $wayfire: scottland $version"

  # Sunlight requires its exact core, so an installed Sunlight is replaced with the core in one
  # transaction. Older recipes install Sunlight's two files in the core package; when Sunlight is
  # installed they move to a matching companion so ownership changes without a removal.
  packages=(scottland)
  if pacman -Q scottland-sunlight >/dev/null 2>&1; then
    packages+=(scottland-sunlight)
    grep -q '^package_scottland-sunlight()' "$recipe/PKGBUILD" || stage_scottland_sunlight "$recipe/PKGBUILD" || {
      echo "Scottland $GOOARCHY_SCOTTLAND_SOURCE_KIND pin $GOOARCHY_SCOTTLAND_REF has no Sunlight package or files to replace the installed scottland-sunlight; the installed Scottland and Sunlight are unchanged." >&2
      exit 1
    }
  fi

  build_package "$recipe"
  built=$(built_files "$recipe" "${packages[@]}") || exit 1
  mapfile -t files <<<"$built"
  install_built --asdeps "${files[@]}"
  record_build scottland "$GOOARCHY_SCOTTLAND_REPO" "$rev" "$version" \
    "$GOOARCHY_SCOTTLAND_SOURCE_KIND" "$GOOARCHY_SCOTTLAND_REF"
else
  package_is_repository_copy scottland || {
    echo "Gooarchy's scottland package was not installed as a signed repository copy." >&2
    exit 1
  }
  if [[ -n $GOOARCHY_SCOTTLAND_SUNLIGHT_TARGET ]]; then
    package_is_repository_copy scottland-sunlight || {
      echo "Gooarchy's scottland-sunlight package was not installed as a signed repository copy." >&2
      exit 1
    }
    echo "Scottland Sunlight $(pacman -Q scottland-sunlight | awk '{print $2}') from the Gooarchy repository."
  fi
  sudo pacman -D --asdeps scottland
  forget_build scottland
  echo "Scottland $(pacman -Q scottland | awk '{print $2}') from the Gooarchy repository."
fi
