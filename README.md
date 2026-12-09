# pyra2yr

Python interface for ra2yrcpp.

## Installation

### Method 1: Install pre-built wheel using pip

Install a pre-built wheel:
```bash
pip install -U https://github.com/shmocz/pyra2yr/releases/download/v0.3.0/pyra2yr-0.3.0-py3-none-any.whl
```

### Method 2: Install with poetry

TODO

## Setup

Build the the following images with their default names from the repository root:

```bash
docker build -f docker/vnc.Dockerfile    -t shmocz/vnc:latest            ./
docker build -f docker/tunnel.Dockerfile -t shmocz/pycncnettunnel:latest ./
docker build -f docker/Dockerfile        -t shmocz/pyra2yr:latest        ./
```

Docker Compose is required to launch games. The launcher generates a separate `docker-compose.instance.yml` for each run.

Download and extract [ra2yrcpp](https://github.com/shmocz/ra2yrcpp/releases/download/latest/ra2yrcpp.zip) outside the game data folder. In the game configuration, set `dll_directory` to the folder that directly contains the extracted DLLs. Each game instance uses those DLLs in preference to same-named DLLs (case-insensitive) in the game data folder, without modifying any original game files.

Games launch through `Syringe.exe` with `gamemd.exe`, yrpp-spawner, Phobos and Ares in the game data folder. Please check [CnCNet/cncnet-yr-client-package](https://github.com/CnCNet/cncnet-yr-client-package).

Graceful Docker shutdown requires `libra2yrcpp.dll` with the `exit_game@16` export. With an older DLL, Docker can still force-stop the container after the 10-second grace period.

## Usage

See `pyra2yr/examples/basic_usage.py` files for example usage.

### VNC GPU Acceleration

With a local rootful Linux Docker engine, `pyra2yr` automatically maps an available Intel or AMD DRM render node into Wine and Xvnc. Without a suitable local device, no GPU is mapped. Direct X11 is unchanged.

Set `vnc_render_node` in the game configuration:

- Omitted or `auto`: detect a compatible host DRM render node; run without GPU passthrough if none is available.
- A path such as `/dev/dri/renderD128` (`Path` in Python): map that DRM render character device.
- `null` (`None` in Python): disable GPU passthrough without probing Docker or DRM devices.

Check Xvnc and Mesa without launching the game:

```bash
bash scripts/check_gpu/run.sh             # Check each DRM render node
bash scripts/check_gpu/run.sh --software  # Check without a mapped GPU
```

## Tests

In a suitable python environment, run:

```bash
python -m unittest
```

Various environment variables are accepted:

- `USE_X11` (Linux only) Use host X server instead of VNC by exposing `/tmp/.X11-unix` to container.
- `X11_SOCKET` (Linux only) is `USE_X11` is defined alternative path to X server socket.

> [!NOTE]
> Any value will enable a boolean setting, even values like `no`, `False` and `n`.

For example:

```bash
USE_X11=y python -m unittest
```

Don't forget to modify `game_data_directory` in "pyra2yr/test_util.py" if your game data folder is not "../ra2yrcpp/maingame".
