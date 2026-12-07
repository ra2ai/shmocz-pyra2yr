from dataclasses import dataclass, field, asdict
from hashlib import sha256
from os import fsencode
from pathlib import Path
import re


class Docker:
    @classmethod
    def project_name(cls, project_directory):
        directory = Path(project_directory).resolve()
        prefix = re.sub(r"[^a-z0-9_-]", "", directory.name.lower()).lstrip("_-")[:32] or "game"
        return f"{prefix}-{sha256(fsencode(directory)).hexdigest()[:16]}"

    @classmethod
    def compose(cls, compose_files):
        if not compose_files:
            raise ValueError("At least one Compose file is required")
        r = ["docker", "compose", "-p", cls.project_name(Path(compose_files[0]).parent)]
        for c in compose_files:
            r.extend(["-f", c])
        return r

    @classmethod
    def run(
        cls,
        cmd,
        service,
        compose_files,
        uid=None,
        name=None,
        env=None,
        volumes=None,
    ):
        r = cls.compose(compose_files)
        r.extend(["run", "--rm", "-T", "--pull", "never"])
        if uid is not None:
            r.extend(["-u", f"{uid}:{uid}"])
        if env:
            for k, v in env:
                r.extend(["-e", f"{k}={v}"])
        if volumes:
            for k, v in volumes:
                r.extend(["-v", f"{k}:{v}"])
        if name:
            r.append(f"--name={name}")
        r.append(service)
        r.extend(cmd)
        return r

    @classmethod
    def exec(cls, cmd, service, compose_files, uid=None, env=None):
        r = cls.compose(compose_files)
        r.extend(["exec", "-T"])
        if uid:
            r.extend(["-u", f"{uid}:{uid}"])
        if env:
            for k, v in env:
                r.extend(["-e", f"{k}={v}"])
        r.append(service)
        r.extend(cmd)
        return r

    @classmethod
    def up(cls, services, compose_files):
        r = cls.compose(compose_files)
        r.extend(["up", "--wait", "--pull", "never"])
        r.extend(services)
        return r


@dataclass
class ComposeService:
    name: str
    image: str
    command: str = None
    network_mode: str = None
    user: str = None
    ports: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    environment: dict[str, str] = field(default_factory=dict)
    stop_signal: str = None
    cap_add: list[str] = field(default_factory=list)
    working_dir: str = None
    volumes: list[str] = field(default_factory=list)
    ipc: str = None
    devices: list[str] = field(default_factory=list)
    group_add: list[str] = field(default_factory=list)

    def to_dict(self):
        d = asdict(self)
        n = d.pop("name")
        return {n: {k: v for k, v in d.items() if v}}
