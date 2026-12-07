#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' \
        'Usage: bash run.sh [--node /dev/dri/renderD128 | --software]' \
        'Check Xvnc and Mesa OpenGL with local Linux Docker. No game or workspace required.' \
        'By default, check each DRM render node separately. --software checks without a GPU.'
}

shopt -s nullglob
case "$#:${1-}" in
    0:) nodes=(/dev/dri/renderD*) ;;
    1:--software) nodes=("") ;;
    1:-h|1:--help) usage; exit 0 ;;
    2:--node) nodes=("$2") ;;
    *) usage >&2; exit 2 ;;
esac

if (( ${#nodes[@]} == 0 )); then
    printf 'No DRM render nodes found. Run with --software to check the software renderer.\n' >&2
    exit 1
fi
for node in "${nodes[@]}"; do
    if [[ $node || ${1-} == --node ]] && [[ ! $node =~ ^/dev/dri/renderD[0-9]+$ || ! -c $node ]]; then
        printf 'Not a DRM render device: %s\n' "$node" >&2
        exit 2
    fi
done

probe_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
printf 'Kernel: %s\n' "$(uname -sr)"
docker info --format 'Docker: {{.ServerVersion}} {{.OSType}} {{json .SecurityOptions}}'
printf 'Preparing probe image (cached after the first build)...\n'
image=pyra2yr-gpu-check:26.04
if ! docker build --progress=plain --tag "$image" "$probe_dir"; then
    printf 'Probe image build failed; no renderer was tested. See the Docker error above.\n' >&2
    exit 1
fi

probe() {
    local node=$1 gid driver expected=no
    local -a device=()
    if [[ $node ]]; then
        gid=$(stat -Lc '%g' "$node") || return
        driver=$(readlink "/sys/class/drm/${node##*/}/device/driver" || true)
        printf '\nDevice: %s (driver=%s, gid=%s)\n' "$node" "${driver##*/}" "$gid"
        device=(--device "$node:$node:rw" --group-add "$gid")
        expected=yes
    else
        printf '\nSoftware control: no device mapped\n'
    fi
    docker run --rm --network none "${device[@]}" "$image" "$node" "$expected"
}

status=0
for node in "${nodes[@]}"; do
    probe "$node" || status=1
done
exit "$status"
