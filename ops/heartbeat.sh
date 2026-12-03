#!/usr/bin/env bash
# Dead man's switch: schedules an ntfy alert NTFY_DEADMAN_AFTER from now (an
# ntfy duration such as 26h; at most 3 days on ntfy.sh) under a fixed sequence
# id, which replaces the alert the previous run scheduled. While runs keep
# coming, no alert is ever delivered; when they stop, the last one is. Run it
# after every run, failed or not: it tracks whether runs happen at all (failures
# have their own alert). Needs an ntfy server of version 2.16 or later.
#
#   ops/heartbeat.sh [--dry-run] <name>
#
# <name> goes into the alert's title, so make it unique per job. A dry run
# (--dry-run, or DRY_RUN=true) only says what it would schedule. Off unless
# NTFY_URL and NTFY_DEADMAN_AFTER are set (read from .env when not in the
# environment). Never fails the run: if the alert can't be re-armed, the one
# scheduled by the previous run still goes off.
set -uo pipefail

dry=${DRY_RUN:-false}
if [ "${1:-}" = "--dry-run" ]; then
  dry=true
  shift
fi
name=${1:?usage: ops/heartbeat.sh [--dry-run] <name>}

if [ -z "${NTFY_URL:-}" ] && [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
url=${NTFY_URL:-}
after=${NTFY_DEADMAN_AFTER:-}
if [ -z "$url" ] || [ -z "$after" ]; then
  echo "heartbeat: off (NTFY_URL or NTFY_DEADMAN_AFTER not set)"
  exit 0
fi

sid=$(printf '%s-deadman' "$name" | tr -c 'A-Za-z0-9_-' '-' | cut -c1-64)
title="$name missed its schedule"
if [ "$dry" = "true" ]; then
  echo "heartbeat (dry run): would schedule \"$title\" in $after; nothing sent"
  exit 0
fi

message="No $name run since $(date -u '+%Y-%m-%d %H:%M UTC'). Its schedule may have stopped."
if curl -fsS -o /dev/null --max-time 20 \
  -H "In: $after" -H "Title: $title" -H "Priority: high" \
  -d "$message" "${url%/}/$sid"; then
  echo "heartbeat: \"$title\" re-armed for $after from now"
else
  echo "heartbeat: could not re-arm \"$title\"; the previously scheduled alert still stands" >&2
fi
exit 0
