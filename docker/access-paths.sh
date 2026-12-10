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

mkdir -p "$config" "$runtime"
chown "$owner" "$config" "$runtime"

# The artifact an earlier `up` left: an empty directory where the file belongs.
# `rmdir` removes nothing else, so a directory that holds something is a human's
# call — this stops and lets compose hold the app back.
if [ -d "$token" ]; then
  if ! rmdir "$token" 2>/dev/null; then
    echo "access-paths: $token is a directory that is not empty; left alone" >&2
    exit 1
  fi
fi

# An existing token is a live secret the sidecar or the app may be reading, so it
# is never rewritten. Only a missing one is created, in the shape the sidecar's
# own generator writes: 32 random bytes as hex, one line, mode 0600.
if [ ! -e "$token" ]; then
  umask 077
  od -An -tx1 -N32 /dev/urandom | tr -d ' \n' >"$token"
  printf '\n' >>"$token"
  chown "$owner" "$token"
  chmod 0600 "$token"
fi

exit 0
