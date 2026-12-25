#!/bin/sh
# The host configuration file, prepared before the app's mount attaches (#247).
#
# Since #247 the admin panel edits a host-owned config file, mounted read-write
# at /var/lib/cortex/config with CONFIG_FILE pointing at it. Docker creates a
# missing bind source as a root-owned directory; this one-shot creates the
# directory, seeds config.yaml from the repo's config.yaml only when it is
# absent (never overwriting an existing non-empty file), and hands directory
# and file to the app's uid/gid before the app starts.
#
# $1 is the config directory, $2 the seed file; UID_ARG/GID_ARG are the owner to
# hand them to (the app's user, the same pair compose runs it as).
set -eu

config="${1:-/config}"
seed="${2:-/seed-config.yaml}"
owner="${UID_ARG:-$(id -u)}:${GID_ARG:-$(id -g)}"
file="$config/config.yaml"
scratch="$config/.config.yaml.tmp.$$"

trap 'rm -f "$scratch"' EXIT
trap 'exit 1' HUP INT TERM

if [ ! -f "$seed" ]; then
  echo "config-file: seed file $seed is missing" >&2
  exit 1
fi

mkdir -p "$config"

# The artifact an earlier `up` could leave: an empty directory where the file
# belongs. `rmdir` removes nothing else, so a directory that holds something is
# a human's call — stop and let compose hold the app back.
if [ -d "$file" ]; then
  if ! rmdir "$file" 2>/dev/null; then
    echo "config-file: $file (~/.config/cortex/config/config.yaml on the host) is a directory that is not empty; remove it and run \`docker compose up\` again" >&2
    exit 1
  fi
fi

# An empty file is not a live configuration: a seed killed before its first
# byte leaves one, so it counts as broken and is replaced. A non-empty file is
# the operator's to change and is never overwritten.
if [ -e "$file" ] && [ ! -s "$file" ]; then
  rm -f "$file"
fi

if [ ! -e "$file" ]; then
  cp "$seed" "$scratch"
  chmod 0644 "$scratch"
  chown "$owner" "$scratch"
  # No-clobber: a file written while this run was copying is the live one.
  mv -n "$scratch" "$file"
  if [ -e "$scratch" ]; then
    rm -f "$scratch"
  fi
fi

chown "$owner" "$config" "$file"
chmod 0755 "$config"
chmod 0644 "$file"

exit 0
