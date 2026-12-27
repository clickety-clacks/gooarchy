# Helpers for identifying packages installed from the signed Gooarchy repository.

load_repository_plan() {
  local plan=$GOOARCHY_STATE/repository-plan.sh
  [[ -r $plan ]] || { echo "Gooarchy's repository selection has not been prepared." >&2; return 1; }
  # This file is written by install/packaging/repository.sh and contains only quoted values.
  source "$plan"
}

installed_package_version() {
  pacman -Q "$1" 2>/dev/null | awk '{print $2}'
}

package_is_installed() {
  # pacman -Q NAME accepts a package name or one of its Provides entries. Installer state here
  # tracks exact installed packages, so inspect the package-name list instead of resolving a
  # virtual name through Provides.
  pacman -Qq 2>/dev/null | awk -v wanted="$1" '$0 == wanted { found=1 } END { exit !found }'
}

package_has_validated_signature() {
  local package=$1 info installed_name validated
  info=$(pacman -Qi "$package" 2>/dev/null) || return 1
  installed_name=$(awk -F: '$1 ~ /^[[:space:]]*Name[[:space:]]*$/ {sub(/^[^:]*:[[:space:]]*/, ""); print; exit}' <<<"$info")
  [[ $installed_name == "$package" ]] || return 1
  validated=$(awk -F: '$1 ~ /^[[:space:]]*Validated By[[:space:]]*$/ {sub(/^[^:]*:[[:space:]]*/, ""); print; exit}' <<<"$info")
  [[ $validated == *Signature* ]]
}

# Before an upgrade, the selected repository may already have a newer version than the installed
# package. Pacman does not retain the source repository in its local package record, so preserve
# the prior signed-package classification when that package is still offered by Gooarchy.
package_was_repository_copy() {
  local package=$1 repository_version
  repository_version=$(sync_package_field "$package" Version gooarchy)
  [[ -n $repository_version ]] || return 1
  package_has_validated_signature "$package"
}

# After installation, require the signed installed package to match the version selected from
# Gooarchy. This is the exact post-install recognition used by package consumers.
package_is_repository_copy() {
  local package=$1 installed_version repository_version
  package_has_validated_signature "$package" || return 1
  installed_version=$(installed_package_version "$package") || return 1
  repository_version=$(sync_package_field "$package" Version gooarchy)
  [[ -n $repository_version && $installed_version == "$repository_version" ]]
}

# The imported 0.3.4 through 0.3.7 cores retain their historical metadata fallback. The public
# 0.4.1-1 through 0.4.4-1 and the exact 0.4.13-2, 0.4.14-1, 0.4.15-1, and 0.4.16-1 cores require available upstream Packager metadata;
# their unversioned Wayfire dependency is accepted only for those exact imports, never for overrides.
repository_scottland_is_imported_core() {
  local package_version=$1 packager=$2 metadata_available=$3 override=$4
  [[ $override != 1 ]] || return 1
  case $package_version in
    0.3.4-1|0.3.5-1|0.3.6-1|0.3.7-1)
      [[ $packager == 'Unknown Packager' || $metadata_available == 0 ]]
      ;;
    0.4.1-1|0.4.2-1|0.4.3-1|0.4.4-1)
      [[ $metadata_available == 1 && $packager == 'Unknown Packager' ]]
      ;;
    0.4.13-2)
      [[ $metadata_available == 1 && $packager == 'Scottland Release <release@example.invalid>' ]]
      ;;
    0.4.14-1|0.4.15-1|0.4.16-1)
      [[ $metadata_available == 1 && $packager == 'Unknown Packager' ]]
      ;;
    *) return 1 ;;
  esac
}

repository_scottland_wayfire_import_exception() {
  local package_version=$1 packager=$2 dependency=$3 metadata_available=$4 override=$5
  repository_scottland_is_imported_core \
    "$package_version" "$packager" "$metadata_available" "$override" || return 1
  if [[ $package_version == 0.4.1-1 || $package_version == 0.4.2-1 ||
    $package_version == 0.4.3-1 || $package_version == 0.4.4-1 ||
    $package_version == 0.4.13-2 || $package_version == 0.4.14-1 ||
    $package_version == 0.4.15-1 || $package_version == 0.4.16-1 ]]; then
    [[ $dependency == wayfire ]]
    return
  fi
  [[ -z $dependency || $dependency == wayfire ]]
}

repository_scottland_wayfire_allowed() {
  local package_version=$1 packager=$2 dependency=$3 metadata_available=$4
  local arch_version=$5 override=$6 required_version
  repository_scottland_wayfire_import_exception \
    "$package_version" "$packager" "$dependency" "$metadata_available" "$override" && return 0
  case $dependency in
    wayfire=*) required_version=${dependency#wayfire=} ;;
    *) return 2 ;;
  esac
  [[ -n $required_version ]] || return 2
  [[ -n $arch_version ]] || return 3
  [[ $override == 1 || $required_version == "$arch_version" ]]
}

sync_package_field() {
  local package=$1 field=$2 repository=${3:-gooarchy}
  pacman -Si "$repository/$package" 2>/dev/null |
    awk -F: -v wanted="$field" '$1 ~ "^[[:space:]]*" wanted "[[:space:]]*$" {
      sub(/^[^:]*:[[:space:]]*/, ""); print; exit
    }'
}

# Gooarchy's signed archive is inspected before the later Strata AUR step builds
# strata-bin. Keep its hard dependency, but satisfy that one unversioned name
# only while pacman resolves or downloads the bootstrap archive. The `=0` value
# is a resolver placeholder; the actual package is built and installed later.
repository_gooarchy_bootstrap_filename() {
  local package_list package filename gooarchy_filename=
  package_list=$(pacman -Sp --nodeps --assume-installed strata-bin=0 \
    --print-format '%n %f' gooarchy/gooarchy) || return 1

  while read -r package filename; do
    [[ $package == gooarchy ]] || continue
    if [[ -z $filename || $filename == */* || -n $gooarchy_filename ]]; then
      echo "Pacman returned an invalid Gooarchy bootstrap package filename." >&2
      return 1
    fi
    gooarchy_filename=$filename
  done <<<"$package_list"

  if [[ -z $gooarchy_filename ]]; then
    echo "Pacman did not resolve the Gooarchy bootstrap package filename." >&2
    return 1
  fi
  printf '%s\n' "$gooarchy_filename"
}

# Download into pacman's configured cache so the later install steps reuse the validated archives.
download_repository_gooarchy_bootstrap() {
  sudo pacman -Sw --nodeps --assume-installed strata-bin=0 --noconfirm gooarchy/gooarchy
}

download_repository_packages() {
  local cache=$1 filename_output package filename target target_package index archive dir
  shift
  local -a package_names=() filenames=() caches=()
  REPOSITORY_PACKAGE_ARCHIVES=()

  for target in "$@"; do
    target_package=${target##*/}
    target_package=${target_package%%=*}
    if [[ -z $target_package ]]; then
      echo "Gooarchy's repository package target has no package name: $target" >&2
      return 1
    fi
    for package in "${package_names[@]}"; do
      if [[ $package == "$target_package" ]]; then
        echo "Gooarchy's repository package target is duplicated: $target_package" >&2
        return 1
      fi
    done
    package_names+=("$target_package")
    filenames+=("")
  done

  filename_output=$(pacman -Sp --nodeps --print-format '%n %f' "$@") || {
    echo "Gooarchy's repository packages could not be resolved: $*" >&2
    return 1
  }
  while read -r package filename target_package; do
    for index in "${!package_names[@]}"; do
      [[ $package == "${package_names[index]}" ]] || continue
      if [[ -z $filename || -n $target_package || $filename == */* ||
        -n ${filenames[index]} ]]; then
        echo "Pacman returned an invalid or duplicate repository package filename for $package." >&2
        return 1
      fi
      filenames[index]=$filename
    done
  done <<<"$filename_output"

  for index in "${!package_names[@]}"; do
    if [[ -z ${filenames[index]} ]]; then
      echo "Pacman did not resolve Gooarchy repository package ${package_names[index]}." >&2
      return 1
    fi
  done

  sudo pacman -Sw --nodeps --noconfirm --cachedir "$cache" "$@" || return 1
  # pacman searches --cachedir ahead of its configured cache directories and validates an archive
  # already cached there in place, so take each archive from the first directory where pacman, as
  # root, finds it as a regular file.
  mapfile -t caches < <(printf '%s\n' "$cache"; pacman-conf CacheDir)
  for filename in "${filenames[@]}"; do
    archive=
    for dir in "${caches[@]}"; do
      sudo test -f "${dir%/}/$filename" && { archive=${dir%/}/$filename; break; }
    done
    if [[ -z $archive ]]; then
      echo "Pacman did not cache Gooarchy repository package $filename." >&2
      return 1
    fi
    REPOSITORY_PACKAGE_ARCHIVES+=("$archive")
  done
}
