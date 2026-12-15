# pyra2yr

Python interface for ra2yrcpp.

## Installation

Requires Python 3.11+, `protoc` 25.1 on `PATH` and a local protocol (`ra2yrproto`) checkout. From the repository root, install the bindings first:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e ../ra2yrproto
python -m pip install .
```

For development, replace the last command with `python -m pip install -e '.[dev]'`.
Run `darker --check --diff --isort --lint pylint pyra2yr scripts` to check changes since `HEAD` with the CI tools.
Run `python -m pytest -q pyra2yr/tests/unit` with the protocol and without Docker, DLLs or game data.

After schema changes, reinstall `ra2yrproto` and rebuild the DLLs from the same checkout.

## Game Setup

Install Docker with Compose. Build Wine, VNC and the `pycncnettunnel` relay (requires `--duration` support):

```bash
docker build -f docker/Dockerfile -t shmocz/pyra2yr:latest .
docker build -f docker/vnc.Dockerfile -t shmocz/vnc:latest .
docker build -t shmocz/pycncnettunnel:latest ../pycncnettunnel
```

[Build the DLLs](https://github.com/shmocz/ra2yrcpp#build-with-docker-recommended) using the same `ra2yrproto` checkout as Python.

The [example](pyra2yr/examples/basic_usage.py) and live tests use these paths from [test_util.py](pyra2yr/test_util.py):

- `game_data_directory` (`../ra2yrcpp/maingame`): Yuri's Revenge with `ra2md.mix`, `gamemd.exe`, `Syringe.exe`, [yrpp-spawner, Phobos and Ares](https://github.com/CnCNet/cncnet-yr-client-package).
- `dll_directory` (`../ra2yrcpp-dlls`): `libra2yrcpp.dll` and `zlib1.dll` from `../ra2yrcpp/cbuild/mingw-w64-i686-Release/pkg/bin`. Keep these outside the game data.

Under `[Options]` in `RA2MD.ini`, set `DisableEdgeScrolling=True` and `SkipScoreScreen=False`.

## Example and Live Tests

Check `docker ps` first. The ports are fixed, so run only one game at a time.

```bash
python -m pyra2yr.examples.basic_usage
env -u USE_X11 python -m pytest -q pyra2yr/tests  # Full suite, requires development installation
```

On Linux, any nonempty `USE_X11` value (even `False`) enables host X11 instead of VNC. `X11_SOCKET` overrides `/tmp/.X11-unix`.

### VNC GPU Acceleration

With local rootful Docker on Linux, `vnc_render_node` defaults to `auto` (use an Intel or AMD GPU if available).
Set a path such as `/dev/dri/renderD128` to select a device or `null` to disable passthrough.

Run `bash scripts/check_gpu/run.sh` to check each render node or add `--software` to test without a GPU.
