#!/bin/sh
# The host access paths, prepared before the app's mounts attach (#216, ADR-0029).
#
# Docker creates a missing bind source as a root-owned directory. For the token
# that is the bug: the sidecar cannot write its file there and exits with "Is a
# directory". Both paths — the token's directory and the socket directory — must
# belong to the host user and must exist by the time the app mounts them
# read-only, so a one-shot does that first, as root, and exits.
#
# $1 is the token's directory, $2 the socket directory; UID_ARG/GID_ARG are the
# owner to hand them to (the app's user, the same pair compose runs it as).
set -eu

config="${1:-/config}"
runtime="${2:-/run/cortex}"
owner="${UID_ARG:-$(id -u)}:${GID_ARG:-$(id -g)}"
token="$config/access-token"
scratch="$token.tmp.$$"

# The write below is atomic, so a killed run leaves either no token or a whole
# one — but the scratch file it writes through must not outlive it. A signal is
# turned into an ordinary exit so this one cleanup path covers every way out.
trap 'rm -f "$scratch"' EXIT
trap 'exit 1' HUP INT TERM

mkdir -p "$config" "$runtime"
chown "$owner" "$config" "$runtime"

# The artifact an earlier `up` left: an empty directory where the file belongs.
# `rmdir` removes nothing else, so a directory that holds something is a human's
# call — this stops and lets compose hold the app back.
if [ -d "$token" ]; then
  if ! rmdir "$token" 2>/dev/null; then
    echo "access-paths: $config/access-token (~/.config/cortex/access-token on the host) is a directory that is not empty; remove it and run \`docker compose up\` again" >&2
    exit 1
  fi
fi

# An empty file is not a live secret: a write killed before its first byte
# leaves one, so it counts as broken and is replaced. A non-empty token is a
# live secret the sidecar or the app may be reading, so its bytes are kept.
if [ -e "$token" ] && [ ! -s "$token" ]; then
  rm -f "$token"
fi

# Only a missing token is created, in the shape the sidecar's own generator
# writes: 32 random bytes as hex, one line, mode 0600.
if [ ! -e "$token" ]; then
  umask 077
  od -An -tx1 -N32 /dev/urandom | tr -d ' \n' >"$scratch"
  printf '\n' >>"$scratch"
  chown "$owner" "$scratch"
  chmod 0600 "$scratch"
  # No-clobber: a token a sidecar created while this file was being written is
  # the live one. `mv -n` leaves the scratch behind when it declines to rename.
  mv -n "$scratch" "$token"
  if [ -e "$scratch" ]; then
    rm -f "$scratch"
  fi
fi

# Mode and owner are repaired on every run: a 0644 or wrongly-owned token is a
# broken deployment, and fixing them does not rotate the secret.
chown "$owner" "$token"
chmod 0600 "$token"

exit 0
