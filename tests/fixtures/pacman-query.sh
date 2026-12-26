#!/usr/bin/env bash
set -euo pipefail

# Model the local database separately from the selected repository. Columns are
# name, installed version, origin, and optional comma-separated Provides.
state=$TEST_INSTALLED_PACKAGES
find_package() {
  local row
  row=$(awk -F '\t' -v name="$1" '$1 == name { print; exit }' "$state")
  if [[ -n $row ]]; then
    printf '%s\n' "$row"
    return 0
  fi
  # pacman -Q NAME resolves a package's Provides entry and reports the real package.
  awk -F '\t' -v name="$1" '{
    count = split($4, provided, ",")
    for (i = 1; i <= count; i++) {
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", provided[i])
      if (provided[i] == name) { print; exit }
    }
  }' "$state"
}
case $1 in
  -Qq)
    if (($# > 1)); then
      row=$(find_package "$2")
      [[ -n $row ]] || exit 1
      printf '%s\n' "${row%%$'\t'*}"
    else
      cut -f1 "$state"
    fi
    ;;
  -Q)
    row=$(find_package "$2")
    [[ -n $row ]] || exit 1
    IFS=$'\t' read -r name version origin <<<"$row"
    printf '%s %s\n' "$name" "$version"
    ;;
  -Qi)
    row=$(find_package "$2")
    [[ -n $row ]] || exit 1
    IFS=$'\t' read -r name version origin provides <<<"$row"
    case $origin in
      gooarchy) packager=Gooarchy; validated='Signature' ;;
      arch) packager='Arch Linux'; validated='Signature' ;;
      local) packager='Local build'; validated='Unknown' ;;
      *) exit 2 ;;
    esac
    printf 'Name            : %s\nVersion         : %s\nPackager        : %s\nValidated By    : %s\n' \
      "$name" "$version" "$packager" "$validated"
    ;;
  *) exit 2 ;;
esac
