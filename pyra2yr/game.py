import json
import re
import subprocess
import logging
from pathlib import Path
from dataclasses import dataclass, field, fields
from enum import Enum
from yaml import dump
from google.protobuf.json_format import MessageToJson, ParseDict, ParseError
from ra2yrproto import commands_yr
from pyra2yr.util import read_file, write_file
from pyra2yr.docker import Docker, ComposeService
from pyra2yr.gpu import VncRenderNode, resolve_vnc_render_node

try:
    # pylint: disable=ungrouped-imports
    from yaml import CDumper as Dumper
except ImportError:
    from yaml import Dumper


def prun(args, **kwargs):
    cmdline = [str(x) for x in args]
    logging.info("exec: %s", cmdline)
    # pylint: disable=subprocess-run-check
    return subprocess.run(cmdline, **kwargs)


def popen(args, **kwargs):
    return subprocess.Popen([str(x) for x in args], **kwargs)


GAME_IMAGE = "shmocz/pyra2yr:latest"
TUNNEL_IMAGE = "shmocz/pycncnettunnel:latest"
VNC_IMAGE = "shmocz/vnc:latest"
COMPOSE_FILENAME = "docker-compose.instance.yml"
DEFAULT_VNC_RESOLUTION = "1280x1024"
DEFAULT_WINE_DESKTOP_RESOLUTION = "1024x768"


def teardown_project(project_directory: Path, *, output=None):
    """Remove the project's containers and network using its generated Compose file."""
    compose_file = Path(project_directory).resolve() / COMPOSE_FILENAME
    if not compose_file.is_file():
        raise FileNotFoundError(f"Missing Compose file: {compose_file}")
    prun(Docker.compose([compose_file]) + ["down", "--remove-orphans", "-t", "1"],
         check=True, timeout=30, stdout=output, stderr=output)


def get_game_uid(compose_file: Path):
    return int(
        prun(
            Docker.run(
                [
                    "python3",
                    "-c",
                    'import os; print(os.stat("/home/user/project").st_uid)',
                ],
                "game",
                compose_files=[compose_file],
            ),
            check=True,
            capture_output=True,
            timeout=60,
        ).stdout.strip()
    )


def get_compose_dict(
    ws_ports: list[int],
    container_image: str,
    vnc_port: int = 5901,
    novnc_port: int = 6081,
    tunnel_port: int = 50000,
    tunnel_duration: int = 3600,
    x11_socket: Path = None,
    separate_vnc_desktop: bool = False,
    tunnel_image: str = TUNNEL_IMAGE,
    vnc_image: str = VNC_IMAGE,
    bind_host: str = None,
    dynamic_ws_ports: bool = False,
    vnc_resolution: str = DEFAULT_VNC_RESOLUTION,
    vnc_render_node: str | Path | None = None,
) -> dict:
    """Generate docker-compose dict for game instances.

    Parameters
    ----------
    ws_ports : list[int]
        WebSocket ports for each player; represents the number of players
    container_image : str
        Docker image for game containers
    tunnel_image : str
        Docker image for the tunnel service
    vnc_image : str
        Docker image shared by VNC, noVNC, and the window manager
    bind_host : str
        Optional host address for all published ports (for example, 127.0.0.1)
    dynamic_ws_ports : bool
        Batch mode: publish only WebSockets on ephemeral loopback ports.
    vnc_port : int
        Base VNC port (by default, 5901 for display :1)
    novnc_port : int
        Base noVNC web port (by default, 6081 for 1st display)
    tunnel_port : int
        CnCNet tunnel port (50000 by default)
    tunnel_duration : int
        Seconds the tunnel process stays up. Negative means until the
        container stops (3600 by default)
    separate_vnc_desktop : bool
        If True, create separate VNC session per player (False by default).
        Only applies when using VNC (x11_socket is None)
    x11_socket : Path
        Path to X11 socket for direct display passthrough (no VNC)
    vnc_render_node : str or Path or None
        Resolved DRM device path to map into Wine and Xvnc, or None for no mapping (by default).

    Returns
    -------
    dict
        Services list for docker-compose.
    """
    ports = [tunnel_port] + ws_ports
    use_vnc = x11_socket is None
    services = []
    game_deps = []
    game_volumes = [".:/home/user/project"]
    game_ipc = None
    devices = []
    groups = []

    if x11_socket is not None and not x11_socket.exists():
        raise RuntimeError(f"X11 socket path doesn't exist: {x11_socket}")

    if x11_socket is not None:
        game_volumes.append(f"{x11_socket}:/tmp/{x11_socket.name}:rw")
        game_ipc = "host"

    if use_vnc:
        render_option = ""
        if vnc_render_node is not None:
            node = Path(vnc_render_node)
            if not re.fullmatch(r"/dev/dri/renderD\d+", str(node)) or not node.is_char_device():
                raise RuntimeError(f"Invalid vnc_render_node: {node}. Choose a DRM render node or null.")
            devices = [f"{node}:{node}"]
            groups = [str(node.stat().st_gid)]
            render_option = f" -rendernode {node} "
        for i in range(len(ws_ports) if separate_vnc_desktop else 1):
            vnc_name = f"vnc-{i}"
            novnc_name = f"novnc-{i}"
            vm_name = f"wm-{i}"

            display_num = i + 1  # :1, :2, ...
            player_vnc_port = vnc_port + i
            player_novnc_port = novnc_port + i

            ports.extend([player_vnc_port, player_novnc_port])

            game_deps.append(vm_name)

            services.extend([
                ComposeService(
                    vnc_name,
                    vnc_image,
                    command=(
                        f"sh -c 'exec Xvnc :{display_num} -depth 24 -geometry $$RESOLUTION -br "
                        f"{render_option} -rfbport={player_vnc_port} "
                        "-SecurityTypes None -AcceptSetDesktopSize=off'"
                    ),
                    network_mode="service:tunnel",
                    environment={"RESOLUTION": vnc_resolution},
                    devices=devices,
                    group_add=groups,
                ),
                ComposeService(
                    novnc_name,
                    vnc_image,
                    command=(
                        "/noVNC/utils/novnc_proxy --vnc "
                        f"localhost:{player_vnc_port} --listen {player_novnc_port}"
                    ),
                    depends_on=[vnc_name],
                    network_mode="service:tunnel",
                    user="root",
                ),
                ComposeService(
                    vm_name,
                    vnc_image,
                    command="sh -c 'exec openbox-session'",
                    network_mode="service:tunnel",
                    depends_on=[vnc_name],
                    environment={"DISPLAY": f":{display_num}"},
                ),
            ])

    if len(set(ports)) != len(ports) or any(p < 1 for p in ports):
        raise RuntimeError(
            f"All ports must be unique and positive numbers. Got: {ports}"
        )

    if dynamic_ws_ports:
        # Leave the host port empty so Docker assigns one for each WebSocket.
        published_ports = [f"127.0.0.1::{ws_port}" for ws_port in ws_ports]
    else:
        host_prefix = f"{bind_host}:" if bind_host else ""
        published_ports = [f"{host_prefix}{port}:{port}" for port in ports]

    services.extend([
        ComposeService(
            "tunnel",
            tunnel_image,
            command=f"pycncnettunnel --port {int(tunnel_port)} --duration {int(tunnel_duration)}",
            stop_signal="SIGKILL",
            ports=published_ports,
        ),
        ComposeService(
            "game",
            container_image,
            network_mode="service:tunnel",
            stop_signal="SIGKILL",
            volumes=game_volumes,
            working_dir="/home/user/project",
            depends_on=game_deps,
            cap_add=["SYS_PTRACE"],
            environment={"DISPLAY": ":1"},
            ipc=game_ipc,
            devices=devices,
            group_add=groups,
        ),
    ])

    D = {"services": {}}
    for x in services:
        D["services"].update(x.to_dict())

    return D


class ProtocolVersion(Enum):
    zero = 0
    compress = 2


class Color(Enum):
    Yellow = 0
    Red = 1
    Blue = 2
    Green = 3
    Orange = 4
    Teal = 5
    Purple = 6
    Pink = 7


@dataclass
class PlayerEntry:
    name: str
    color: Color
    side: int
    index: int
    location: int = -1  # Negative location: game auto picks the starting waypoint.
    is_host: bool = False
    is_observer: bool = False
    ai_difficulty: int = -1
    port: int = 0
    ws_port: int = -1
    disable_chat: bool = False
    backend: str = None
    team: str | None = None

    def __post_init__(self):
        if self.port <= 0:
            self.port = 13360 + self.index
        if not isinstance(self.color, Color):
            self.color = Color[self.color]


@dataclass
class ScenarioConfig:
    map_path: str
    unit_count: int = 0
    start_credits: int = 10000
    seed: int = 0
    ra2_mode: bool = False
    short_game: bool = True
    superweapons: bool = True
    game_speed: int = 0
    frame_send_rate: int = 1
    crates: bool = False
    mcv_redeploy: bool = True
    allies_allowed: bool = True
    multi_engineer: bool = False
    bridges_destroyable: bool = True
    build_off_ally: bool = True

    @classmethod
    def from_dict(cls, d):
        fld = {f.name: f.type for f in fields(cls)}
        args = {}
        for k, v in d.items():
            args[k] = fld[k](v)
        return cls(**args)


@dataclass
class MultiGameInstanceConfig:
    scenario: ScenarioConfig
    syringe_dlls: list = field(default_factory=list)
    # Either "docker" or "native"
    backend: str = "docker"
    base_directory: Path = Path("./test_instances")
    container_image: str = GAME_IMAGE
    docker_game_data: Path = Path("/home/user/RA2")
    game_data_directory: Path = None
    ini_overrides: list[Path] = field(default_factory=list)
    players: list[PlayerEntry] = field(default_factory=list)
    protocol: ProtocolVersion = ProtocolVersion.zero
    spawner_name: str = "gamemd-spawn-ra2yrcpp.exe"
    tunnel_address: str = "0.0.0.0"
    tunnel_port: int = 50000
    tunnel_duration: int = 3600
    use_syringe: bool = False
    x11_socket: Path = None
    separate_vnc_desktop: bool = False
    dll_directory: Path = None
    project_directory: Path = Path(".")
    tunnel_image: str = TUNNEL_IMAGE
    vnc_image: str = VNC_IMAGE
    bind_host: str = None
    vnc_port: int = 5901
    novnc_port: int = 6081
    ra2yrcpp_config: Path = None
    dynamic_ws_ports: bool = False
    vnc_resolution: str = DEFAULT_VNC_RESOLUTION
    wine_desktop_resolution: str = DEFAULT_WINE_DESKTOP_RESOLUTION
    vnc_render_node: VncRenderNode = "auto"

    @property
    def compose_file(self):
        return self.project_directory.resolve() / COMPOSE_FILENAME

    def __post_init__(self):
        for k in ["color", "name"]:
            if len(set(getattr(p, k) for p in self.players)) != len(self.players):
                raise RuntimeError(f'Duplicate player attribute: "{k}"')
        # SpawnLocations sanity check.
        fixed_locations = [p.location for p in self.players if p.location >= 0]
        if len(set(fixed_locations)) != len(fixed_locations):
            raise RuntimeError('Duplicate player attribute: "location"')

        for k in ["vnc_resolution", "wine_desktop_resolution"]:
            if not re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", getattr(self, k)):
                raise RuntimeError(f"{k} must be WIDTHxHEIGHT (for example, 1920x1080)")

    @classmethod
    def from_dict(cls, d):
        fld = {f.name: f.type for f in fields(cls)}
        args = {
            "players": [
                PlayerEntry(index=i, **x) for (i, x) in enumerate(d.pop("players"))
            ]
        }
        for k, v in d.items():
            if k == "protocol":
                args[k] = ProtocolVersion[v]
            elif k == "scenario":
                args[k] = ScenarioConfig.from_dict(v)
            elif k == "ra2yrcpp_config" and v is None:
                continue
            elif k == "vnc_render_node":
                args[k] = v if v is None or v == "auto" else Path(v)
            else:
                args[k] = fld[k](v)
        return cls(**args)

    def kv_to_string(self, name, x):
        return f"[{name}]\n" + "\n".join(f"{k}={v}" for k, v in x)

    def others_sections(self, player_index: int):
        """With a "self.players" [Alice, Bob], Alice's [Other1] is Bob, and Bob's
        [Other1] is Alice. Numbering after excluding the local player and built-in AIs.
        """
        other_human_players = [
            p for p in self.players if p.ai_difficulty < 0 and p.index != player_index
        ]
        res = []
        for other_number, player in enumerate(other_human_players, 1):
            pv = self.player_values(player) + [("Ip", self.tunnel_address)]
            res.append(self.kv_to_string(f"Other{other_number}", pv))
        return "\n\n".join(res)

    def player_values(self, p: PlayerEntry):
        kmap = [
            ("Name", "name"),
            ("IsSpectator", "is_observer"),
            ("Port", "port"),
            ("DisableChat", "disable_chat"),
        ]
        return [(k, getattr(p, v)) for k, v in kmap if getattr(p, v)] + [
            # "getattr" ignores keys that have falsy values, but the following
            # fields can be 0 and be valid values.
            ("Side", p.side),
            ("Color", p.color.value),
        ]

    def to_ini(self, player_index: int):
        player = next(p for p in self.players if p.index == player_index)
        ai_players = [p for p in self.players if p.ai_difficulty > -1]
        # The game uses this order for Multi1, Multi2, ... in sections on every client:
        # client players (including observers) first, sorted by ascending color value,
        # then built-in AIs in the order they appear in "self.players".
        client_players = sorted(
            (p for p in self.players if p.ai_difficulty < 0), key=lambda p: p.color.value
        )
        houses = client_players + ai_players
        S = self.scenario
        main_section_values = [
            ("Credits", S.start_credits),
            ("FrameSendRate", S.frame_send_rate),
            ("GameMode", 1),
            ("GameSpeed", S.game_speed),
            ("MCVRedeploy", S.mcv_redeploy),
            ("Protocol", self.protocol.value),
            ("Ra2Mode", S.ra2_mode),
            ("ShortGame", S.short_game),
            ("SidebarHack", "Yes"),
            ("SuperWeapons", S.superweapons),
            ("GameID", 12850),
            ("Bases", "Yes"),
            ("UnitCount", S.unit_count),
            ("UIGameMode", "Battle"),
            ("Host", player.is_host),
            ("Seed", S.seed),
            ("Scenario", "spawnmap.ini"),
            ("PlayerCount", len(self.players) - len(ai_players)),
            ("AIPlayers", len(ai_players)),
            ("Crates", S.crates),
            ("AlliesAllowed", S.allies_allowed),
            ("MultiEngineer", S.multi_engineer),
            ("BridgeDestroy", S.bridges_destroyable),
            ("BuildOffAlly", S.build_off_ally),
            ("AutoSaveInterval", 0),
        ]

        main_section_values.extend(self.player_values(player))

        res = []
        res.append(self.kv_to_string("Settings", main_section_values))
        res.append(self.others_sections(player_index))
        spectators = [
            (f"Multi{i}", True) for i, p in enumerate(client_players, 1) if p.is_observer
        ]
        if spectators:
            res.append(self.kv_to_string("IsSpectator", spectators))
        ally_keys = ("One", "Two", "Three", "Four", "Five", "Six", "Seven")
        for index, p in enumerate(houses):
            if p.team is None:
                continue
            allies = [i for i, other in enumerate(houses) if i != index and other.team == p.team]
            if allies:
                # Section numbers start at 1; HouseAlly values are 0-based house indices.
                res.append(self.kv_to_string(
                    f"Multi{index + 1}_Alliances",
                    [(f"HouseAlly{key}", ally) for key, ally in zip(ally_keys, allies)],
                ))
        locations = [
            (f"Multi{i}", p.location) for i, p in enumerate(houses, 1) if p.location >= 0
        ]
        if locations:
            res.append(self.kv_to_string("SpawnLocations", locations))
        res.append(
            self.kv_to_string(
                "Tunnel", [("Ip", self.tunnel_address), ("Port", self.tunnel_port)]
            )
        )
        if ai_players:
            ai_houses = list(enumerate(ai_players, len(client_players) + 1))
            res.append(
                self.kv_to_string(
                    "HouseHandicaps",
                    [(f"Multi{house_number}", p.ai_difficulty) for house_number, p in ai_houses],
                )
            )
            res.append(
                self.kv_to_string(
                    "HouseCountries",
                    [(f"Multi{house_number}", p.side) for house_number, p in ai_houses],
                )
            )
            res.append(
                self.kv_to_string(
                    "HouseColors",
                    [(f"Multi{house_number}", p.color.value) for house_number, p in ai_houses],
                )
            )
        return "\n\n".join(res) + "\n"


class GameInstance:
    def __init__(self, cfg: MultiGameInstanceConfig, player_index: int):
        self.mcfg = cfg
        self.cfg = self.mcfg.players[player_index]
        self.player_index = player_index
        self.game_data_dir: Path = None

        project = cfg.project_directory.resolve()
        self.base_directory = project / cfg.base_directory
        self.instance_dir = (self.base_directory / self.cfg.name).resolve()
        if not self.instance_dir.is_relative_to(project):
            raise ValueError("Game instance must be inside project_directory")
        if cfg.game_data_directory and self.instance_dir.is_relative_to(cfg.game_data_directory.resolve()):
            raise ValueError("Game instance must be outside game_data_directory")

        self.map_path = self.instance_dir / "spawnmap.ini"
        self.spawn_path = self.instance_dir / "spawn.ini"
        self.wineprefix_dir = self.instance_dir / ".wine"
        self._container_name = f"{Docker.project_name(project)}-game-{self.player_index}"
        self._proc: subprocess.Popen = None
        if not self.cfg.backend:
            self.cfg.backend = self.mcfg.backend

    def generate_map_ini(self):
        m = read_file(self.mcfg.scenario.map_path, encoding="latin-1")
        if self.mcfg.ini_overrides:
            write_file(
                self.map_path,
                "\n\n".join([m] + [read_file(p) for p in self.mcfg.ini_overrides]),
            )
        else:
            write_file(self.map_path, m)

    def generate_spawn_ini(self):
        write_file(self.spawn_path, self.mcfg.to_ini(self.player_index))

    def generate_ra2yrcpp_config(self):
        output = self.instance_dir / "ra2yrcpp.json"
        if self.mcfg.ra2yrcpp_config is not None:
            path = self.mcfg.project_directory / self.mcfg.ra2yrcpp_config
            try:
                config = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(config, dict):
                    raise ValueError("Expected a JSON object in %s" % path)
                if "port" in config:
                    logging.warning("Ignoring port in %s; using ws_port %s", path, self.cfg.ws_port)
                config["port"] = self.cfg.ws_port
                ParseDict(config, commands_yr.Configuration())
            except (OSError, ValueError, ParseError) as exc:
                logging.warning("Cannot use %s: %s; using built-in defaults", path, exc)
            else:
                write_file(output, json.dumps(config, indent=2))
                return

        # Default configuration.
        C = commands_yr.Configuration(
            debug_log=False,
            allowed_hosts_regex=r"0.0.0.0|127.0.0.1|172..+",
            port=self.cfg.ws_port,
            log_filename="ra2yrcpp.log",
        )
        write_file(output, MessageToJson(C))

    def prepare_instance_directory(self):
        if not self.instance_dir.exists():
            self.instance_dir.mkdir(parents=True)
        self.generate_map_ini()
        self.generate_spawn_ini()
        self.generate_ra2yrcpp_config()

    def __start_native(self):
        raise NotImplementedError()

    def __start_docker(self, *, uid: int):
        project = self.mcfg.project_directory.resolve()
        cmd = [
            "./scripts/run-gamemd.py",
            "-w",
            self.wineprefix_dir.relative_to(project),
            "-i",
            self.instance_dir.relative_to(project),
            "-g",
            self.mcfg.docker_game_data,
            "-s",
            self.mcfg.spawner_name,
            "--wine-desktop-resolution",
            self.mcfg.wine_desktop_resolution,
        ]
        if self.mcfg.use_syringe:
            cmd.extend(["--syringe", "--cpu-slot", str(self.player_index)])

        volumes = [(self.mcfg.game_data_directory.resolve(), f"{self.mcfg.docker_game_data}:ro")]
        if self.mcfg.dll_directory is not None:
            overlay = self.mcfg.dll_directory.resolve(strict=True)
            if not overlay.is_dir():
                raise NotADirectoryError(overlay)
            volumes.append((overlay, "/opt/instance-dlls:ro"))
            cmd.extend(["--dll-directory", "/opt/instance-dlls"])

        # Use separate display per player if configured
        if self.mcfg.separate_vnc_desktop:
            display_num = 1 + sum(
                p.ai_difficulty < 0 for p in self.mcfg.players[:self.player_index]
            )
        else:
            display_num = 1

        cmd_full = Docker.run(
            cmd,
            service="game",
            name=self._container_name,
            env=[
                ("DISPLAY", f":{display_num}"),
                ("HOME", "/home/user"),
                ("WINEARCH", "win32"),
            ],
            uid=uid,
            compose_files=[self.mcfg.compose_file],
            volumes=volumes,
        )
        return popen(cmd_full)

    # TODO: call non-member fn
    def start(self, *, uid: int):
        self.prepare_instance_directory()
        if self.cfg.backend == "docker":
            self._proc = self.__start_docker(uid=uid)
        elif self.cfg.backend == "native":
            self._proc = self.__start_native()
        else:
            raise RuntimeError(f"Unknown backend: {self.cfg.backend}")

    def reap(self):
        if self._proc:
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=2)

    def wait(self):
        if self._proc:
            self._proc.wait()


class Game:
    def __init__(self, cfg: MultiGameInstanceConfig):
        self.cfg = cfg
        self.human_players = [p for p in cfg.players if p.ai_difficulty < 0]
        self.games = [GameInstance(cfg, c.index) for c in self.human_players]

        self.ws_host_ports = {p.index: p.ws_port for p in self.human_players}

    def start(self):
        """Start the main game."""
        # This needs to be generated dynamically to properly set port numbers
        c = self.cfg.compose_file
        ws_ports = [p.ws_port for p in self.human_players]
        render_node = None
        if self.cfg.backend == "docker" and self.cfg.x11_socket is None:
            render_node = resolve_vnc_render_node(self.cfg.vnc_render_node)
        D = get_compose_dict(
            ws_ports,
            container_image=self.cfg.container_image,
            tunnel_port=self.cfg.tunnel_port,
            tunnel_duration=self.cfg.tunnel_duration,
            x11_socket=self.cfg.x11_socket,
            separate_vnc_desktop=self.cfg.separate_vnc_desktop,
            tunnel_image=self.cfg.tunnel_image,
            vnc_image=self.cfg.vnc_image,
            bind_host=self.cfg.bind_host,
            vnc_port=self.cfg.vnc_port,
            novnc_port=self.cfg.novnc_port,
            dynamic_ws_ports=self.cfg.dynamic_ws_ports,
            vnc_resolution=self.cfg.vnc_resolution,
            vnc_render_node=render_node,
        )
        tmp = c.with_suffix(".tmp")
        write_file(tmp, dump(D, Dumper=Dumper))
        tmp.replace(c)
        base_services = [k for k in D["services"] if k != "game"]
        # TODO: report base service failures that occur after startup.
        prun(Docker.up(base_services, compose_files=[c]), check=True, timeout=90)
        if self.cfg.dynamic_ws_ports:
            for player in self.human_players:
                result = prun(Docker.compose([c]) + ["port", "tunnel", player.ws_port],
                              check=True, capture_output=True, text=True, timeout=10)
                host, port_text = result.stdout.strip().rsplit(":", 1)
                host_port = int(port_text)
                if host != "127.0.0.1" or not 1 <= host_port <= 65535:
                    raise RuntimeError(f"Unexpected WebSocket mapping: {result.stdout!r}")
                self.ws_host_ports[player.index] = host_port
        uid = get_game_uid(c)
        for g in self.games:
            g.start(uid=uid)

    def stop(self):
        """Tear down the Compose project and reap its local clients."""
        try:
            teardown_project(self.cfg.project_directory)
        finally:
            for g in self.games:
                g.reap()

    def wait(self):
        """Wait for game to exit."""
        for g in self.games:
            g.wait()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, tb):
        self.stop()
