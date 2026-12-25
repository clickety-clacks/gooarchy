# Prepare the signed Gooarchy repository before any package is installed or upgraded.
source "$GOOARCHY_INSTALL/helpers/logging.sh"
source "$GOOARCHY_INSTALL/helpers/repository.sh"
source "$GOOARCHY_INSTALL/helpers/repository-url.sh"

fail_repository() {
  echo "Gooarchy can't install here: $*" >&2
  exit 1
}

scottland_override=0
[[ -n ${GOOARCHY_SCOTTLAND_REF:-} ]] && scottland_override=1
source "$GOOARCHY_INSTALL/sources.conf"

repository_url=${GOOARCHY_REPOSITORY_URL%/}
[[ $repository_url =~ ^(https?://|file://)[^[:space:]#]+$ ]] ||
  fail_repository "the Gooarchy repository address must be a URL using https://, http:// or file://, without spaces or fragments."
case $repository_url in
  *\\*) fail_repository "the Gooarchy repository address must not contain backslashes." ;;
esac
repository_server=$(gooarchy_pacman_server "$repository_url") ||
  fail_repository "the Gooarchy repository address must be a database URL or Pacman Server directory using https://, http:// or file://."
repository_database_url=$(gooarchy_repository_database_url "$repository_url") ||
  fail_repository "the Gooarchy repository address could not be resolved to a database URL."

fingerprint_file=$GOOARCHY_PATH/packaging/keys/gooarchy.fingerprint
key_file=$GOOARCHY_PATH/packaging/keys/gooarchy.asc
fingerprint=$(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$fingerprint_file" | sed -n '/./{p;q;}')
[[ $fingerprint =~ ^([[:xdigit:]]{40}|[[:xdigit:]]{64})$ ]] ||
  fail_repository "the Gooarchy signing key is not configured yet; packaging/keys/gooarchy.fingerprint is still a placeholder."
[[ -s $key_file ]] || fail_repository "the committed Gooarchy public key is missing at $key_file."
if grep -q '^Placeholder:' "$key_file"; then
  fail_repository "the Gooarchy public signing key is still a placeholder; signing-key custody is not configured."
fi

actual_fingerprint=$(gpg --batch --show-keys --with-colons --with-fingerprint "$key_file" 2>/dev/null |
  awk -F: '$1 == "fpr" {print toupper($10); exit}') ||
  fail_repository "the committed Gooarchy public key at $key_file could not be read."
[[ -n $actual_fingerprint ]] || fail_repository "the committed Gooarchy public key at $key_file contains no public key."
[[ ${actual_fingerprint^^} == ${fingerprint^^} ]] ||
  fail_repository "the Gooarchy public key fingerprint is $actual_fingerprint, but the checkout commits $fingerprint; pacman.conf was not changed."

pacman_conf=/etc/pacman.conf
section_count=$(grep -Ec '^\[gooarchy\][[:space:]]*(#.*)?$' "$pacman_conf" || true)
if ((section_count > 1)); then
  fail_repository "multiple [gooarchy] sections exist in /etc/pacman.conf; keep only the Gooarchy installer section before running install.sh."
fi
managed_section_count=$(awk '
  $0 == "# Gooarchy installer repository" { marker = 1; next }
  /^\[gooarchy\][[:space:]]*(#.*)?$/ {
    if (marker) count++
    marker = 0
    next
  }
  /^\[[^]]+\][[:space:]]*(#.*)?$/ { marker = 0; next }
  /^[[:space:]]*$/ { next }
  { marker = 0 }
  END { print count + 0 }
' "$pacman_conf")
if ((section_count > 0 && managed_section_count != section_count)); then
  fail_repository "[gooarchy] already exists in /etc/pacman.conf; remove or rename that user-managed section before running install.sh."
fi

# A key substitution must be rejected before either trusting it or touching pacman.conf.
sudo pacman-key --add "$key_file"
sudo pacman-key --lsign-key "$fingerprint"
report "Trusted Gooarchy repository key $fingerprint. To undo: sudo pacman-key --delete $fingerprint."

config_tmp=$(mktemp)
root_config_tmp=/etc/.pacman.conf.gooarchy.$$
trap 'rm -f -- "$config_tmp"; sudo rm -f -- "$root_config_tmp"' EXIT
awk -v url="$repository_server" '
  $0 == "# Gooarchy installer repository" { marker_pending = 1; next }
  /^\[gooarchy\][[:space:]]*(#.*)?$/ { marker_pending = 0; in_repo = 1; next }
  /^\[[^]]+\][[:space:]]*(#.*)?$/ {
    in_repo = 0
    if (marker_pending) { print "# Gooarchy installer repository"; marker_pending = 0 }
  }
  in_repo { next }
  {
    if (marker_pending) { print "# Gooarchy installer repository"; marker_pending = 0 }
    print
  }
  END {
    if (marker_pending) print "# Gooarchy installer repository"
    print ""
    print "# Gooarchy installer repository"
    print "[gooarchy]"
    print "SigLevel = PackageRequired DatabaseOptional"
    print "Server = " url
  }
' "$pacman_conf" >"$config_tmp"

old_server=$(awk '
  /^\[gooarchy\][[:space:]]*(#.*)?$/ { in_repo = 1; next }
  /^\[[^]]+\][[:space:]]*(#.*)?$/ { in_repo = 0 }
  in_repo && /^[[:space:]]*Server[[:space:]]*=/ {
    sub(/^[[:space:]]*Server[[:space:]]*=[[:space:]]*/, "")
    print
    exit
  }
' "$pacman_conf")
if ! cmp -s "$config_tmp" "$pacman_conf"; then
  sudo install -o root -g root -m 0644 "$config_tmp" "$root_config_tmp"
  sudo mv -f -- "$root_config_tmp" "$pacman_conf"
  report "Added [gooarchy] at $repository_server for database $repository_database_url with package signatures required. To undo: remove the [gooarchy] section from /etc/pacman.conf."
  if [[ -n $old_server && $old_server != "$repository_server" ]]; then
    report "Updated the installer-managed [gooarchy] Server from $old_server to $repository_server."
  fi
else
  report "[gooarchy] already points at $repository_server for database $repository_database_url with package signatures required."
fi
rm -f -- "$config_tmp"
config_tmp=
trap - EXIT

refresh_conf=$(mktemp)
cat >"$refresh_conf" <<EOF
[options]
Architecture = auto
SigLevel = Required TrustedOnly

[gooarchy]
SigLevel = PackageRequired DatabaseOptional
Server = $repository_server
EOF
trap 'rm -f -- "$refresh_conf"' EXIT
if ! sudo pacman --config "$refresh_conf" -Syy --noconfirm; then
  fail_repository "the Gooarchy repository database at $repository_database_url could not be reached during pacman refresh; no package was installed or built."
fi
if ! sudo pacman -Syy --noconfirm; then
  if ! sudo pacman --config "$refresh_conf" -Syy --noconfirm; then
    fail_repository "the Gooarchy repository database at $repository_database_url could not be reached during pacman refresh; no package was installed or built."
  fi
  rm -f -- "$refresh_conf"
  trap - EXIT
  fail_repository "Arch package databases could not be refreshed; no package was installed or built."
fi
rm -f -- "$refresh_conf"
trap - EXIT

for package in gooarchy gooarchy-flavorings scottland xdg-desktop-portal-wlr-gooarchy cua-driver; do
  sync_package_field "$package" Version >/dev/null ||
    fail_repository "the Gooarchy repository at $repository_url did not provide $package after refresh; no package was installed or built."
done

repo_scottland_version=$(sync_package_field scottland Version)
scottland_sunlight_target=
if [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.1-rc1 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.1-1 ]] ||
    fail_repository "Scottland v0.4.1-rc1 requires repository scottland 0.4.1-1."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.1-1 ]] ||
    fail_repository "Scottland v0.4.1-rc1 requires repository scottland-sunlight 0.4.1-1."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.3-rc1 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.3-1 ]] ||
    fail_repository "Scottland v0.4.3-rc1 requires repository scottland 0.4.3-1."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.3-1 ]] ||
    fail_repository "Scottland v0.4.3-rc1 requires repository scottland-sunlight 0.4.3-1."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.4-rc1 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.4-1 ]] ||
    fail_repository "Scottland v0.4.4-rc1 requires repository scottland 0.4.4-1."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.4-1 ]] ||
    fail_repository "Scottland v0.4.4-rc1 requires repository scottland-sunlight 0.4.4-1."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.13-rc2 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.13-2 ]] ||
    fail_repository "Scottland v0.4.13-rc2 requires repository scottland 0.4.13-2."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.13-2 ]] ||
    fail_repository "Scottland v0.4.13-rc2 requires repository scottland-sunlight 0.4.13-2."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.14-rc1 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.14-1 ]] ||
    fail_repository "Scottland v0.4.14-rc1 requires repository scottland 0.4.14-1."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.14-1 ]] ||
    fail_repository "Scottland v0.4.14-rc1 requires repository scottland-sunlight 0.4.14-1."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.15-rc1 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.15-1 ]] ||
    fail_repository "Scottland v0.4.15-rc1 requires repository scottland 0.4.15-1."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.15-1 ]] ||
    fail_repository "Scottland v0.4.15-rc1 requires repository scottland-sunlight 0.4.15-1."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.16-rc1 && $scottland_override == 0 ]]; then
  [[ $repo_scottland_version == 0.4.16-1 ]] ||
    fail_repository "Scottland v0.4.16-rc1 requires repository scottland 0.4.16-1."
  repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version)
  [[ $repo_scottland_sunlight_version == 0.4.16-1 ]] ||
    fail_repository "Scottland v0.4.16-rc1 requires repository scottland-sunlight 0.4.16-1."
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc1 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]gc3674c8[.]wf.+-1$ ]] ||
    fail_repository "Scottland v0.4.18-rc1 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc1 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc2 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]g0c52284[.]wf.+-8$ ]] ||
    fail_repository "Scottland v0.4.18-rc2 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc2 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc3 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]g0b9775b[.]wf.+-9$ ]] ||
    fail_repository "Scottland v0.4.18-rc3 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc3 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc4 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]gd88969c[.]wf.+-9$ ]] ||
    fail_repository "Scottland v0.4.18-rc4 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc4 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc5 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]g132aa7f[.]wf.+-9$ ]] ||
    fail_repository "Scottland v0.4.18-rc5 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc5 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc6 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]ge86745f[.]wf.+-9$ ]] ||
    fail_repository "Scottland v0.4.18-rc6 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc6 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
elif [[ ${GOOARCHY_SCOTTLAND_PIN_REF:-} == v0.4.18-rc7 && $scottland_override == 0 ]]; then
  # The producer derives the full version from the source revision and current Wayfire.
  [[ $repo_scottland_version =~ ^0[.]4[.]18[.]r[0-9]+[.]g35ee26c[.]wf.+-9$ ]] ||
    fail_repository "Scottland v0.4.18-rc7 requires a repository Core package built from its pinned source."
  if ! repo_scottland_sunlight_version=$(sync_package_field scottland-sunlight Version) ||
    [[ $repo_scottland_sunlight_version != "$repo_scottland_version" ]]; then
    fail_repository "Scottland v0.4.18-rc7 requires a repository Sunlight package matching Core $repo_scottland_version."
  fi
  scottland_sunlight_target="gooarchy/scottland-sunlight=$repo_scottland_sunlight_version"
fi
repo_scottland_metadata_available=1
if ! repo_scottland_metadata=$(pacman -Si gooarchy/scottland 2>/dev/null); then
  repo_scottland_metadata_available=0
  repo_scottland_metadata=
fi
repo_scottland_depends=$(awk '
  /^Depends On[[:space:]]*:/ {
    in_depends = 1
    sub(/^[^:]*:[[:space:]]*/, "")
    depends = $0
    next
  }
  /^[^[:space:]].*:/ { in_depends = 0 }
  in_depends { depends = depends " " $0 }
  END { print depends }
' <<<"$repo_scottland_metadata")
repo_scottland_packager=$(awk -F: '$1 ~ /^[[:space:]]*Packager[[:space:]]*$/ {sub(/^[^:]*:[[:space:]]*/, ""); print; exit}' <<<"$repo_scottland_metadata")
repo_wayfire_dependency=
repo_dependency_fields=()
read -r -a repo_dependency_fields <<<"$repo_scottland_depends"
for repo_dependency in "${repo_dependency_fields[@]}"; do
  if [[ $repo_dependency == wayfire || $repo_dependency == wayfire=* ]]; then
    repo_wayfire_dependency=$repo_dependency
    break
  fi
done
repo_wayfire_version=
if [[ $repo_wayfire_dependency == wayfire=* ]]; then
  repo_wayfire_version=${repo_wayfire_dependency#wayfire=}
fi
arch_wayfire_package_version=
arch_wayfire_version=
if arch_wayfire_package_version=$(sync_package_field wayfire Version extra); then
  if [[ -n $arch_wayfire_package_version ]]; then
    arch_wayfire_version=${arch_wayfire_package_version#*:}
    arch_wayfire_version=${arch_wayfire_version%-*}
  fi
fi
if [[ -z $arch_wayfire_version ]]; then
  report "Warning: Arch's current Wayfire version is unavailable, so a version comparison could not be made; pacman will still enforce package dependencies and signatures."
fi
wayfire_policy_status=0
repository_scottland_wayfire_allowed \
  "$repo_scottland_version" "$repo_scottland_packager" \
  "$repo_wayfire_dependency" "$repo_scottland_metadata_available" \
  "$arch_wayfire_version" "$scottland_override" || wayfire_policy_status=$?
if repository_scottland_is_imported_core \
  "$repo_scottland_version" "$repo_scottland_packager" \
  "$repo_scottland_metadata_available" "$scottland_override"; then
  if repository_scottland_wayfire_import_exception \
    "$repo_scottland_version" "$repo_scottland_packager" "$repo_wayfire_dependency" \
    "$repo_scottland_metadata_available" "$scottland_override"; then
    if [[ $repo_scottland_metadata_available == 0 || -z $repo_wayfire_dependency ]]; then
      report "Warning: the selected Gooarchy repository did not expose Wayfire dependency metadata for Scottland ${repo_scottland_version}; pacman will still enforce the package's actual dependencies and signatures."
    fi
    if [[ -z $arch_wayfire_version ]]; then
      report "Warning: Arch's current Wayfire version is unavailable; runtime compatibility cannot be assessed."
    fi
  fi
  report "Upstream Scottland ${repo_scottland_version} records build Wayfire 0.11.0-1; this is build evidence and does not establish runtime compatibility."
fi
case $wayfire_policy_status in
  0) ;;
  1)
    fail_repository "repository scottland requires ${repo_wayfire_dependency#wayfire=}, while Arch serves Wayfire ${arch_wayfire_version}. Publish a matching Scottland first; to build one deliberately, set GOOARCHY_SCOTTLAND_REF and rerun install.sh. No package was installed or upgraded."
    ;;
  2)
    fail_repository "the repository's scottland package does not declare an exact Wayfire dependency."
    ;;
  3)
    fail_repository "repository scottland declares ${repo_wayfire_dependency}, but Arch's current Wayfire version is unavailable for the required comparison. No package was installed or upgraded."
    ;;
  *) fail_repository "the repository's scottland package has no supported Wayfire dependency." ;;
esac

mkdir -p "$GOOARCHY_BUILD"
repo_cache=$(mktemp -d /tmp/gooarchy-repository-package.XXXXXX)
chmod 755 "$repo_cache"
trap 'sudo rm -rf -- "$repo_cache"' EXIT
repo_filename=$(repository_gooarchy_bootstrap_filename)
[[ -n $repo_filename && $repo_filename != */* ]] ||
  fail_repository "pacman could not resolve the repository's gooarchy package at $repository_url."
if ! download_repository_gooarchy_bootstrap "$repo_cache"; then
  fail_repository "the gooarchy package could not be downloaded from $repository_url; no package was installed or built."
fi
repo_archive=$repo_cache/$repo_filename
[[ -s $repo_archive ]] || fail_repository "pacman did not cache the repository's gooarchy package from $repository_url."
repo_source_commit=$(sudo bsdtar -xOf "$repo_archive" usr/share/gooarchy/build-info |
  sed -nE 's/^source ([[:xdigit:]]{40})$/\1/p' | sed -n '1p')
[[ $repo_source_commit =~ ^[[:xdigit:]]{40}$ ]] ||
  fail_repository "the repository's gooarchy package at $repository_url has no valid source commit in build-info."
sudo rm -rf -- "$repo_cache"
trap - EXIT

checkout_commit=$(git -C "$GOOARCHY_PATH" rev-parse HEAD 2>/dev/null || true)
if [[ ! $checkout_commit =~ ^[[:xdigit:]]{40}$ ]]; then
  report "Warning: the installer checkout's Git commit is unreadable; treating it as different from published source commit $repo_source_commit."
  checkout_commit=unknown
fi
checkout_dirty=0
[[ -n $(git -C "$GOOARCHY_PATH" status --porcelain 2>/dev/null) ]] && checkout_dirty=1
local_gooarchy=0
if ((checkout_dirty)) || [[ $checkout_commit == unknown || $checkout_commit != "$repo_source_commit" ]]; then
  local_gooarchy=1
fi

local_scottland=$scottland_override
replace_scottland=0
previous_scottland_version=
previous_scottland_ref=
previous_scottland_ref_kind=
if package_is_installed scottland; then
  previous_scottland_version=$(installed_package_version scottland)
  if [[ -r $GOOARCHY_STATE/builds.tsv ]]; then
    previous_scottland_ref=$(awk -F '\t' '$1 == "scottland" { ref = ($7 != "" ? $7 : $3) } END { print ref }' "$GOOARCHY_STATE/builds.tsv")
    previous_scottland_ref_kind=$(awk -F '\t' '$1 == "scottland" { kind = $6 } END { print kind }' "$GOOARCHY_STATE/builds.tsv")
  fi
  if ((local_scottland == 0)) && ! package_was_repository_copy scottland; then
    replace_scottland=1
  fi
fi

scottland_target=
if ((local_scottland == 0)); then scottland_target=gooarchy/scottland; fi

# Save the pre-upgrade package state. The later base step runs pacman -Syu and can replace local
# packages or upgrade signed repository copies before the individual consumer steps report them.
previous_gooarchy_installed=0
previous_gooarchy_repository_copy=0
previous_gooarchy_version=
previous_flavorings_installed=0
previous_flavorings_repository_copy=0
previous_flavorings_version=
previous_gooarchy_source_commit=
if package_is_installed gooarchy; then
  previous_gooarchy_installed=1
  previous_gooarchy_version=$(installed_package_version gooarchy)
  package_was_repository_copy gooarchy && previous_gooarchy_repository_copy=1
  if [[ -r /usr/share/gooarchy/build-info ]]; then
    previous_gooarchy_source_commit=$(sed -nE \
      -e 's/^source ([[:xdigit:]]{40})$/\1/p' \
      -e 's/^checkout ([[:xdigit:]]{40})( with uncommitted changes)?$/\1/p' \
      /usr/share/gooarchy/build-info | sed -n '1p')
  fi
fi
if package_is_installed gooarchy-flavorings; then
  previous_flavorings_installed=1
  previous_flavorings_version=$(installed_package_version gooarchy-flavorings)
  package_was_repository_copy gooarchy-flavorings && previous_flavorings_repository_copy=1
fi
previous_portal_installed=0
previous_portal_repository_copy=0
previous_portal_version=
previous_arch_portal_installed=0
previous_arch_portal_version=
if package_is_installed xdg-desktop-portal-wlr-gooarchy; then
  previous_portal_installed=1
  previous_portal_version=$(installed_package_version xdg-desktop-portal-wlr-gooarchy)
  package_was_repository_copy xdg-desktop-portal-wlr-gooarchy && previous_portal_repository_copy=1
fi
if package_is_installed xdg-desktop-portal-wlr; then
  previous_arch_portal_installed=1
  previous_arch_portal_version=$(installed_package_version xdg-desktop-portal-wlr)
fi

plan_tmp=$GOOARCHY_STATE/repository-plan.sh.$$
{
  printf 'GOOARCHY_REPOSITORY_URL=%q\n' "$repository_url"
  printf 'GOOARCHY_REPOSITORY_PACKAGER=%q\n' "$GOOARCHY_REPOSITORY_PACKAGER"
  printf 'GOOARCHY_REPOSITORY_FINGERPRINT=%q\n' "$fingerprint"
  printf 'GOOARCHY_REPOSITORY_SOURCE_COMMIT=%q\n' "$repo_source_commit"
  printf 'GOOARCHY_REPOSITORY_SCOTTLAND_VERSION=%q\n' "$repo_scottland_version"
  printf 'GOOARCHY_REPOSITORY_WAYFIRE_VERSION=%q\n' "$repo_wayfire_version"
  printf 'GOOARCHY_ARCH_WAYFIRE_VERSION=%q\n' "$arch_wayfire_version"
  printf 'GOOARCHY_CHECKOUT_COMMIT=%q\n' "$checkout_commit"
  printf 'GOOARCHY_BUILD_LOCAL_GOOARCHY=%q\n' "$local_gooarchy"
  printf 'GOOARCHY_BUILD_LOCAL_SCOTTLAND=%q\n' "$local_scottland"
  printf 'GOOARCHY_REPLACE_SCOTTLAND=%q\n' "$replace_scottland"
  printf 'GOOARCHY_PREVIOUS_SCOTTLAND_VERSION=%q\n' "$previous_scottland_version"
  printf 'GOOARCHY_PREVIOUS_SCOTTLAND_REF=%q\n' "$previous_scottland_ref"
  printf 'GOOARCHY_PREVIOUS_SCOTTLAND_REF_KIND=%q\n' "$previous_scottland_ref_kind"
  printf 'GOOARCHY_SCOTTLAND_TARGET=%q\n' "$scottland_target"
  printf 'GOOARCHY_SCOTTLAND_SUNLIGHT_TARGET=%q\n' "$scottland_sunlight_target"
  printf 'GOOARCHY_PREVIOUS_GOOARCHY_INSTALLED=%q\n' "$previous_gooarchy_installed"
  printf 'GOOARCHY_PREVIOUS_GOOARCHY_REPOSITORY_COPY=%q\n' "$previous_gooarchy_repository_copy"
  printf 'GOOARCHY_PREVIOUS_GOOARCHY_VERSION=%q\n' "$previous_gooarchy_version"
  printf 'GOOARCHY_PREVIOUS_FLAVORINGS_INSTALLED=%q\n' "$previous_flavorings_installed"
  printf 'GOOARCHY_PREVIOUS_FLAVORINGS_REPOSITORY_COPY=%q\n' "$previous_flavorings_repository_copy"
  printf 'GOOARCHY_PREVIOUS_FLAVORINGS_VERSION=%q\n' "$previous_flavorings_version"
  printf 'GOOARCHY_PREVIOUS_PORTAL_INSTALLED=%q\n' "$previous_portal_installed"
  printf 'GOOARCHY_PREVIOUS_PORTAL_REPOSITORY_COPY=%q\n' "$previous_portal_repository_copy"
  printf 'GOOARCHY_PREVIOUS_PORTAL_VERSION=%q\n' "$previous_portal_version"
  printf 'GOOARCHY_PREVIOUS_ARCH_PORTAL_INSTALLED=%q\n' "$previous_arch_portal_installed"
  printf 'GOOARCHY_PREVIOUS_ARCH_PORTAL_VERSION=%q\n' "$previous_arch_portal_version"
  printf 'GOOARCHY_PREVIOUS_GOOARCHY_SOURCE_COMMIT=%q\n' "$previous_gooarchy_source_commit"
} >"$plan_tmp"
mv -f -- "$plan_tmp" "$GOOARCHY_STATE/repository-plan.sh"

if ((local_gooarchy)); then
  if ((checkout_dirty)); then
    report "The checkout has uncommitted changes, so gooarchy and gooarchy-flavorings will be built locally instead of using the repository copies."
  elif [[ $checkout_commit == unknown ]]; then
    report "The checkout's Git commit is unreadable, so gooarchy and gooarchy-flavorings will be built locally instead of using the repository copies."
  else
    report "Checkout commit $checkout_commit differs from the repository gooarchy source commit $repo_source_commit, so gooarchy and gooarchy-flavorings will be built locally."
  fi
fi
if ((local_scottland)); then
  report "GOOARCHY_SCOTTLAND_REF is overridden; Scottland will be built locally and the repository copy will be skipped."
fi
