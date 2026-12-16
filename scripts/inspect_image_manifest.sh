#!/bin/sh
set -eu

[ "$#" -eq 2 ] || exit 64
image=$1
output=$2
printf '%s\n' "$image" | grep -Eq \
  '^[a-z0-9][a-z0-9._/-]*:v[0-9]+\.[0-9]+\.[0-9]+$' || exit 64

error_file=$(mktemp)
trap 'unlink "$error_file" >/dev/null 2>&1 || true' EXIT INT TERM

for delay in 5 15 0; do
  if docker buildx imagetools inspect "$image" --raw > "$output" 2> "$error_file"; then
    [ -s "$output" ] || {
      printf '%s\n' 'image manifest inspection returned an empty manifest' >&2
      exit 1
    }
    printf '%s\n' 'ready'
    exit 0
  else
    status=$?
  fi

  : > "$output"
  error=$(cat "$error_file")
  if [ "$error" = "ERROR: ${image}: not found" ]; then
    printf '%s\n' "$error" >&2
    printf '%s\n' 'defer:image-not-ready'
    exit 0
  fi

  if ! printf '%s\n' "$error" | grep -Eq \
    '^ERROR: failed to authorize: failed to fetch (oauth|anonymous) token: unexpected status from (GET|POST) request to https://auth\.docker\.io/token(\?[^[:space:]]*)?: 429 Too Many Requests$'; then
    printf '%s\n' "$error" >&2
    exit "$status"
  fi

  if [ "$delay" -eq 0 ]; then
    printf '%s\n' 'Docker Hub token service remained rate limited after three attempts' >&2
    printf '%s\n' 'defer:image-rate-limited'
    exit 0
  fi
  printf 'Docker Hub token service rate limited, retrying in %s seconds\n' "$delay" >&2
  sleep "$delay"
done
