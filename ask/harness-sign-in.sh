#!/bin/sh
set -eu

case ${1:-} in
  codex)
    provider=Codex
    set -- codex login
    ;;
  claude)
    provider=Claude
    set -- claude auth login
    ;;
  *) exit 2 ;;
esac

if ! command -v "$1" >/dev/null; then
  printf 'Install the %s CLI, then run "%s" in your terminal to sign in.\n' "$provider" "$*" >&2
  exit 127
fi

# Let the provider check its own session. Its status output may identify the
# account and is not needed by Gooarchy.
if { case "$1" in
       codex) codex login status ;;
       claude) claude auth status ;;
     esac; } >/dev/null 2>&1; then
  printf '%s is already signed in.\n' "$provider"
  exit 0
fi

exec "$@"
