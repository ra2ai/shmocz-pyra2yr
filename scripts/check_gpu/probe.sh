#!/usr/bin/env bash
set -euo pipefail

node=$1
expected=$2

export LC_ALL=C

work=$(mktemp -d)
Xvnc -displayfd 3 -depth 24 -geometry 640x480 -nolisten tcp \
    -rfbport=-1 -rfbunixpath "$work/rfb.sock" -SecurityTypes None \
    -rendernode "$node" 3>"$work/display" >"$work/xvnc.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true' EXIT

for (( attempt=0; attempt<50; attempt++ )); do
    [[ -s $work/display ]] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
done
if ! read -r display <"$work/display"; then
    printf 'Xvnc did not start:\n' >&2
    cat "$work/xvnc.log" >&2
    exit 1
fi
if ! output=$(DISPLAY=":$display" timeout 10s glxinfo -B); then
    cat "$work/xvnc.log" >&2
    exit 1
fi
printf '%s\n' "$output" | grep -E 'direct rendering|Accelerated:|OpenGL renderer string:'
if ! grep -Eq "^[[:space:]]*Accelerated: $expected[[:space:]]*$" <<< "$output"; then
    printf 'Expected Mesa to report Accelerated: %s\n' "$expected" >&2
    cat "$work/xvnc.log" >&2
    exit 1
fi
