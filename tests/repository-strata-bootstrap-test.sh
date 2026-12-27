#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source "$repo_root/install/helpers/repository.sh"

test_root=$(mktemp -d "${TMPDIR:-/tmp}/gooarchy-strata-bootstrap.XXXXXX")
trap 'rm -rf -- "$test_root"' EXIT
mkdir -p "$test_root/cache"

# Model the bootstrap case: xorg-xwayland is declared but not installed, so
# its archive appears before Gooarchy in pacman's package-name/filename output.
pacman() {
  local mode=${1:-} argument assumed= count=0 cachedir= target= filename
  local previous= print_format=
  for argument in "$@"; do
    if [[ $previous == --print-format ]]; then print_format=$argument; fi
    previous=$argument
    if [[ $assumed == pending ]]; then
      assumed=$argument
      ((count += 1))
    elif [[ $argument == --assume-installed ]]; then
      assumed=pending
    fi
  done
  if [[ ${*: -1} == gooarchy/gooarchy ]]; then
    [[ $count == 1 && $assumed == strata-bin=0 ]] || {
      echo "expected only the strata-bin bootstrap assumption" >&2
      return 1
    }
  elif [[ $count != 0 || -n $assumed ]]; then
    echo "bootstrap assumption escaped into a regular transaction" >&2
    return 1
  fi
  case $mode in
    -Sp)
      [[ $print_format == '%n %f' ]] || {
        echo "archive selection needs package name and filename from pacman" >&2
        return 1
      }
      if [[ $assumed == strata-bin=0 ]]; then
        printf '%s %s\n' xorg-xwayland xorg-xwayland-24.1.6-1-x86_64.pkg.tar.zst
        printf '%s %s\n' gooarchy gooarchy-1-1-any.pkg.tar.zst
      else
        printf '%s %s\n' python python-3.13-1-x86_64.pkg.tar.zst
        printf '%s %s\n' gooarchy-flavorings gooarchy-flavorings-1-1-any.pkg.tar.zst
        printf '%s %s\n' libinih libinih-59-1-x86_64.pkg.tar.zst
        printf '%s %s\n' xdg-desktop-portal-wlr-gooarchy xdg-desktop-portal-wlr-gooarchy-1-1-any.pkg.tar.zst
        printf '%s %s\n' jq jq-1-1-x86_64.pkg.tar.zst
        printf '%s %s\n' gooarchy gooarchy-1-1-any.pkg.tar.zst
      fi
      ;;
    -Sw)
      if [[ $assumed == strata-bin=0 ]]; then
        [[ " $* " != *' --cachedir '* ]] || {
          echo "the bootstrap download must use pacman's configured cache" >&2
          return 1
        }
        return 0
      fi
      for argument in "$@"; do
        if [[ $target == --cachedir ]]; then
          cachedir=$argument
          target=
        elif [[ $argument == --cachedir ]]; then
          target=--cachedir
        fi
      done
      [[ -n $cachedir ]] || { echo "pacman did not receive a cache directory" >&2; return 1; }
      for argument in "$@"; do
        case $argument in
          gooarchy/xdg-desktop-portal-wlr-gooarchy=*) filename=xdg-desktop-portal-wlr-gooarchy-1-1-any.pkg.tar.zst ;;
          gooarchy/gooarchy=*) filename=gooarchy-1-1-any.pkg.tar.zst ;;
          gooarchy/gooarchy-flavorings=*) filename=gooarchy-flavorings-1-1-any.pkg.tar.zst ;;
          *) continue ;;
        esac
        printf 'archive\n' >"$cachedir/$filename"
      done
      ;;
    *) echo "unexpected pacman operation: $mode" >&2; return 1 ;;
  esac
}

sudo() {
  case ${1:-} in
    pacman | test) "$@" ;;
    *) echo "unexpected sudo command: $*" >&2; return 1 ;;
  esac
}

pacman-conf() {
  [[ $* == CacheDir ]] || { echo "unexpected pacman-conf query: $*" >&2; return 1; }
  printf '%s\n' "$test_root/configured-cache/"
}

filename=$(repository_gooarchy_bootstrap_filename)
[[ $filename == gooarchy-1-1-any.pkg.tar.zst ]] || {
  echo "unexpected bootstrap package filename: $filename" >&2
  exit 1
}
download_repository_gooarchy_bootstrap

download_repository_packages "$test_root/cache" \
  gooarchy/xdg-desktop-portal-wlr-gooarchy=1-1 \
  gooarchy/gooarchy=1-1 \
  gooarchy/gooarchy-flavorings=1-1
[[ ${#REPOSITORY_PACKAGE_ARCHIVES[@]} == 3 ]] || {
  echo "unexpected number of selected repository packages: ${#REPOSITORY_PACKAGE_ARCHIVES[@]}" >&2
  exit 1
}
[[ ${REPOSITORY_PACKAGE_ARCHIVES[0]} == "$test_root/cache/xdg-desktop-portal-wlr-gooarchy-1-1-any.pkg.tar.zst" &&
  ${REPOSITORY_PACKAGE_ARCHIVES[1]} == "$test_root/cache/gooarchy-1-1-any.pkg.tar.zst" &&
  ${REPOSITORY_PACKAGE_ARCHIVES[2]} == "$test_root/cache/gooarchy-flavorings-1-1-any.pkg.tar.zst" ]] || {
  echo "dependency archives were not excluded or requested package order was not preserved" >&2
  exit 1
}

echo "Gooarchy bootstrap selected its own archive after xorg-xwayland appeared first."
echo "Repository package downloads selected the requested archives and ignored dependency archives."
