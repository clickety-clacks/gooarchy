#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/bin"
cat >"$tmp/bin/pacman" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
case ${1:-} in
  -Qi)
    printf 'Name            : %s\n' "${FAKE_INSTALLED_NAME:-scottland}"
    printf 'Version         : %s\n' "${FAKE_INSTALLED_VERSION:-0.3.5-1}"
    printf 'Packager        : %s\n' "${FAKE_PACKAGER:-Unknown Packager}"
    printf 'Validated By    : %s\n' "${FAKE_VALIDATED_BY:-Signature}"
    ;;
  -Q)
    printf 'scottland %s\n' "${FAKE_INSTALLED_VERSION:-0.3.5-1}"
    ;;
  -Si)
    case ${2:-} in
      gooarchy/scottland)
        printf 'Name            : scottland\n'
        repository_version=${FAKE_REPOSITORY_VERSION-0.3.5-1}
        if [[ -n $repository_version ]]; then
          printf 'Version         : %s\n' "$repository_version"
        fi
        ;;
      *) exit 1 ;;
    esac
    ;;
  *) exit 2 ;;
esac
SH
chmod +x "$tmp/bin/pacman"
PATH="$tmp/bin:$PATH"
export PATH
GOOARCHY_STATE="$tmp/state"
export GOOARCHY_STATE
source "$repo_root/install/helpers/repository.sh"

expect_wayfire_status() {
  local expected=$1 status=0
  shift
  if repository_scottland_wayfire_allowed "$@"; then
    status=0
  else
    status=$?
  fi
  if ((status != expected)); then
    echo "Wayfire policy for $* returned $status, expected $expected" >&2
    exit 1
  fi
}

if ! package_is_repository_copy scottland; then
  echo "signed package matching the Gooarchy repository version was not recognized" >&2
  exit 1
fi
FAKE_INSTALLED_NAME=another-package
export FAKE_INSTALLED_NAME
if package_was_repository_copy scottland; then
  echo "a different installed package name was recognized as a repository copy" >&2
  exit 1
fi
unset FAKE_INSTALLED_NAME
FAKE_PACKAGER='An unrelated packager'
export FAKE_PACKAGER
if ! package_is_repository_copy scottland; then
  echo "repository-copy recognition depended on the Packager field" >&2
  exit 1
fi
unset FAKE_PACKAGER
FAKE_VALIDATED_BY=None
export FAKE_VALIDATED_BY
if package_is_repository_copy scottland; then
  echo "an unvalidated package was recognized as a repository copy" >&2
  exit 1
fi
FAKE_VALIDATED_BY=Signature
FAKE_REPOSITORY_VERSION=0.3.4-2
export FAKE_VALIDATED_BY FAKE_REPOSITORY_VERSION
if package_is_repository_copy scottland; then
  echo "a different repository version was recognized as the installed copy" >&2
  exit 1
fi
if ! package_was_repository_copy scottland; then
  echo "an older signed package offered by the selected Gooarchy repository was not recognized before upgrade" >&2
  exit 1
fi
FAKE_REPOSITORY_VERSION=
export FAKE_REPOSITORY_VERSION
if package_was_repository_copy scottland; then
  echo "a signed package was recognized when the selected Gooarchy repository did not offer it" >&2
  exit 1
fi
FAKE_VALIDATED_BY=None
FAKE_REPOSITORY_VERSION=0.3.4-2
if package_was_repository_copy scottland; then
  echo "an older package without signature validation was recognized before upgrade" >&2
  exit 1
fi

if repository_scottland_is_imported_core 0.4.1-1 'Unknown Packager' 0 0; then
  echo "missing metadata was accepted for the v0.4.1-1 imported core" >&2
  exit 1
fi

if repository_scottland_is_imported_core 0.4.13-2 'Unknown Packager' 1 0; then
  echo "a non-upstream packager was accepted as the v0.4.13-2 imported core" >&2
  exit 1
fi

# Exercise the installer decision across legacy, named-packager and current imports.
expect_wayfire_status 0 0.3.4-1 "" "" 0 "" 0
# Each of these reviewed package versions must remain upgradeable.
for version in 0.3.4-1 0.3.5-1; do
  expect_wayfire_status 0 "$version" 'Unknown Packager' wayfire 1 0.13.0 0
done
for version in 0.3.6-1 0.3.7-1 0.4.1-1 0.4.2-1 0.4.3-1 0.4.4-1 0.4.14-1 0.4.15-1 0.4.16-1; do
  expect_wayfire_status 0 "$version" 'Unknown Packager' wayfire 1 0.11.0 0
done
expect_wayfire_status 2 0.3.6-1 Gooarchy wayfire 1 0.11.0 0
expect_wayfire_status 0 0.4.13-2 'Scottland Release <release@example.invalid>' wayfire 1 0.11.0 0
expect_wayfire_status 2 0.4.16-1 'Unknown Packager' wayfire 1 0.11.0 1
expect_wayfire_status 2 0.4.16-1 'Unknown Packager' "" 1 0.11.0 0
expect_wayfire_status 2 0.4.16-1 Gooarchy wayfire 1 0.11.0 0
expect_wayfire_status 2 0.4.16-2 'Unknown Packager' wayfire 1 0.11.0 0
expect_wayfire_status 0 0.4.1-1 Gooarchy wayfire=0.11.0 1 0.11.0 0
expect_wayfire_status 1 0.3.3-1 Gooarchy wayfire=0.11.0 1 0.10.0 0
expect_wayfire_status 3 0.3.3-1 Gooarchy wayfire=0.11.0 1 "" 0
expect_wayfire_status 1 0.3.4-1 'Unknown Packager' wayfire=0.11.0 1 0.10.0 0
expect_wayfire_status 0 0.3.3-1 Gooarchy wayfire=0.11.0 1 0.10.0 1

echo "repository signature/version recognition and Wayfire dependency policy passed"
