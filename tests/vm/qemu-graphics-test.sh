#!/usr/bin/env bash
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd)
source "$here/qemu-graphics.sh"

declare -a actual
check_software() {
  local vnc=$1
  shift
  qemu_graphics_args actual software 1920x1080 "$vnc"
  diff -u <(printf '%s\n' "$@") <(printf '%s\n' "${actual[@]}")
}
check_software 0 -device VGA -display none
check_software 1 -device VGA -display none -vnc 127.0.0.1:0

GOOARCHY_VM_RENDERNODE=/dev/dri/renderD128
if qemu_graphics_args actual virgl 1920x1080 1; then
  echo 'virgl unexpectedly accepted VNC' >&2
  exit 1
fi
if qemu_graphics_args actual unsupported 1920x1080 0; then
  echo 'unsupported graphics mode was accepted' >&2
  exit 1
fi
