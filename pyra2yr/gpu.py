"""Select a host render node for Docker/VNC launches."""

import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Literal, TypeAlias

VncRenderNode: TypeAlias = Literal["auto"] | Path | None


def _docker_output(*args: str) -> str:
    try:
        return subprocess.run(
            ["docker", *args], check=True, capture_output=True, text=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _uses_local_docker() -> bool:
    endpoint = os.environ.get("DOCKER_HOST", "")
    if os.environ.get("DOCKER_CONTEXT") or not endpoint:
        endpoint = _docker_output(
            "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
        )
    if not endpoint.startswith("unix://"):
        return False

    # Desktop runs in a VM; rootless and userns-remapped daemons don't share host GIDs.
    info = _docker_output(
        "info",
        "--format",
        "{{.OSType}}\n{{.OperatingSystem}}\n{{json .SecurityOptions}}",
    )
    os_type, _, details = info.partition("\n")
    return os_type == "linux" and not any(
        option in details.lower()
        for option in ("docker desktop", "name=rootless", "name=userns")
    )


def resolve_vnc_render_node(setting: VncRenderNode) -> Path | None:
    """Resolve automatic device selection without affecting explicit settings."""
    if setting != "auto":
        return setting
    if sys.platform != "linux":
        return None

    group_rw = stat.S_IRGRP | stat.S_IWGRP
    for node in sorted(Path("/dev/dri").glob("renderD*")):
        if not re.fullmatch(r"renderD[0-9]+", node.name):
            continue
        try:
            mode = node.stat().st_mode
            driver_link = Path("/sys/class/drm") / node.name / "device/driver"
            driver = driver_link.readlink().name
        except OSError:
            continue
        # The game's UID varies; Compose grants access through the node's group.
        if (
            stat.S_ISCHR(mode)
            # Love you, NVIDIA.
            # Have a look at "VirtualGL".
            and driver in {"i915", "xe", "amdgpu", "radeon"}
            and (mode & group_rw) == group_rw
        ):
            return node if _uses_local_docker() else None
    return None
