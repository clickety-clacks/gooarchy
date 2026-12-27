#!/bin/sh
# All paths and commands in the updater's environment belong to one temporary desktop.
set -eu
cd "$HOME"
command=${0##*/}
printf '%s\n' "$command $*" >> calls
case "$command" in
  systemd-inhibit)
    [ "$1" = "--what=sleep" ] && [ "$2" = "--why=Gooarchy system update" ] &&
      [ "$3" = "--mode=block" ] && [ "$4" = "--" ] || exit 64
    shift 4
    [ -z "${INHIBIT_EXIT:-}" ] || exit "$INHIBIT_EXIT"
    exec "$@"
    ;;
  df) echo 20000000000 ;;
  findmnt) echo ext4 ;;
  pacman-conf) echo "$HOME/archives" ;;
  sudo)
    [ "$1" = "--" ] && [ "$2" = env ] && [ "$3" = GOOARCHY_UPDATE=1 ] &&
      [ "$4" = pacman ] || exit 64
    shift
    exec "$@"
    ;;
  pacman)
    case "$1" in
      -Q)
        [ "$2" = "--" ] || exit 64
        shift 2
        status=0
        for target do
          if [ -s "installed/$target" ]; then
            cat "installed/$target"
          else
            status=1
          fi
        done
        exit "$status"
        ;;
      -Qp) cat "$3" ;;
      -Sy) [ "$*" = "-Sy --needed archlinux-keyring" ] ;;
      -Syu)
        cp transaction/* installed/
        [ -z "${FAIL_SYU:-}" ] || exit 8
        ;;
      -U)
        [ "$2" = "--noconfirm" ] && [ "$3" = "--" ] && [ "$#" -ge 5 ] || exit 64
        [ -z "${FAIL_RESTORE:-}" ] || exit 9
        shift 3
        # Each fixture archive holds its "name version" row; one transaction installs them all.
        for archive do
          read -r name version < "$archive"
          echo "$name $version" > "installed/$name"
        done
        if [ -n "${MISMATCH:-}" ]; then echo 'scottland wrong' > installed/scottland; fi
        ;;
      *) exit 64 ;;
    esac
    ;;
  gooarchy-source)
    case "$*" in
      update)
        if [ -f refreshed ]; then
          [ -z "${PENDING:-}" ] || exit 7
        else
          # Simulate cache cleanup and a changed build record at source refresh.
          rm -f archives/* state/gooarchy/builds.tsv
          touch refreshed
        fi
        ;;
      'edit update --path') echo "$HOME/checkout/system-tools/update" ;;
      *) exit 64 ;;
    esac
    ;;
  gooarchy-software)
    [ -z "${FAIL_AUR:-}" ] || exit 6
    if [ -f aur-package ]; then cp aur-package installed/gooarchy; fi
    ;;
  *) exit 64 ;;
esac
