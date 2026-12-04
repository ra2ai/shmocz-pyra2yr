import json
import runpy
import subprocess
from configparser import ConfigParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from pyra2yr.docker import Docker
from pyra2yr.game import (
    COMPOSE_FILENAME,
    Game,
    GameInstance,
    MultiGameInstanceConfig,
    get_compose_dict,
    teardown_project,
)


class RuntimeTest(TestCase):
    def test_overlay_is_per_instance_and_reversible(self):
        helper = Path(__file__).resolve().parents[3] / "scripts/run-gamemd.py"  # pyra2yr/scripts/run-gamemd.py
        create_symlinks = runpy.run_path(str(helper))["create_symlinks"]
        with TemporaryDirectory() as tmp:
            data, overlay, instance = (Path(tmp) / p for p in ("data", "overlay", "instance"))
            for path in (data, overlay, instance):
                path.mkdir()
            (data / "ddraw.dll").write_bytes(b"original")
            (overlay / "DDRAW.DLL").write_bytes(b"replacement")
            (overlay / "extra.dll").touch()
            (overlay / "ignored.txt").touch()
            create_symlinks(instance, data, overlay)
            self.assertEqual((instance / "ddraw.dll").read_bytes(), b"replacement")
            self.assertEqual((data / "ddraw.dll").read_bytes(), b"original")
            self.assertTrue((instance / "extra.dll").is_file())
            self.assertFalse((instance / "ignored.txt").exists())
            create_symlinks(instance, data)
            self.assertFalse((instance / "extra.dll").exists())
            self.assertEqual((instance / "ddraw.dll").read_bytes(), b"original")

    def test_bind_host_applies_to_all_published_ports(self):
        args = ([14521, 14522], "local/game")
        default = get_compose_dict(*args)["services"]["tunnel"]["ports"]
        bound = get_compose_dict(*args, bind_host="127.0.0.1")["services"]["tunnel"]["ports"]
        self.assertIn("6081:6081", default)
        self.assertEqual(bound, [f"127.0.0.1:{mapping}" for mapping in default])

    def test_second_desktop_uses_its_own_display_and_ports(self):
        services = get_compose_dict(
            [14521, 14522], "local/game", vnc_port=15901, novnc_port=16081,
            separate_vnc_desktop=True, vnc_resolution="1600x900",
        )["services"]
        self.assertIn("15902:15902", services["tunnel"]["ports"])
        self.assertIn("16082:16082", services["tunnel"]["ports"])
        self.assertIn("Xvnc :2 ", services["vnc-1"]["command"])
        for seat in ("vnc-0", "vnc-1"):
            self.assertEqual(services[seat]["environment"]["RESOLUTION"], "1600x900")
        self.assertIn("-rfbport=15902 ", services["vnc-1"]["command"])
        self.assertIn("--vnc localhost:15902 --listen 16082", services["novnc-1"]["command"])
        self.assertEqual(services["wm-1"]["environment"]["DISPLAY"], ":2")

    def _ra2yrcpp_config_setup(self, tmp) -> tuple[GameInstance, Path, Path]:
        game = GameInstance(MultiGameInstanceConfig.from_dict({
            "project_directory": tmp,
            "scenario": {"map_path": "unused"},
            "players": [{"name": "p", "color": "Red", "side": 0, "location": 0, "ws_port": 14521}],
            "ra2yrcpp_config": "shared.json",
        }), 0)
        game.instance_dir.mkdir(parents=True)
        return game, Path(tmp) / "shared.json", game.instance_dir / "ra2yrcpp.json"

    def test_ra2yrcpp_config_overrides_port(self):
        with TemporaryDirectory() as tmp:
            game, source, output = self._ra2yrcpp_config_setup(tmp)
            source.write_text('{"singleStep": false, "port": 1}')
            with self.assertLogs(level="WARNING") as logs:
                game.generate_ra2yrcpp_config()
            self.assertIn(f"Ignoring port in {source}; using ws_port 14521", logs.output[0])
            self.assertEqual(json.loads(output.read_text()), {"singleStep": False, "port": 14521})

    def test_ra2yrcpp_config_falls_back_to_defaults(self):
        with TemporaryDirectory() as tmp:
            game, source, output = self._ra2yrcpp_config_setup(tmp)
            for content in (None, "{", "[]", '{"unknownField": true}'):
                if content is not None:
                    source.write_text(content)

                with self.subTest(content=content), self.assertLogs(level="WARNING"):
                    game.generate_ra2yrcpp_config()
                    generated_config = json.loads(output.read_text())
                    self.assertEqual(generated_config["logFilename"], "ra2yrcpp.log")
                    self.assertEqual(generated_config["port"], 14521)

    def test_reap_kills_stalled_client_with_bounded_waits(self):
        with TemporaryDirectory() as tmp:
            game, _, _ = self._ra2yrcpp_config_setup(tmp)
            game._proc = Mock()
            game._proc.wait.side_effect = [subprocess.TimeoutExpired("compose", 2), 0]
            # Sequence: wait, kill, wait
            game.reap()
            game._proc.kill.assert_called_once_with()
            # Called twice with a timeout of 2 seconds each time.
            self.assertEqual([c.kwargs for c in game._proc.wait.call_args_list], [{"timeout": 2}, {"timeout": 2}])

    @patch("pyra2yr.game.prun")
    def test_teardown_uses_project_compose_file(self, run):
        with TemporaryDirectory() as tmp:
            project = Path(tmp) / "first" / "!!!"
            project.mkdir(parents=True)
            alias = Path(tmp) / "alias"
            alias.symlink_to(project)
            name = Docker.project_name(project)
            self.assertRegex(name, r"^[a-z0-9][a-z0-9_-]*$")
            self.assertNotEqual(Docker.project_name(Path(tmp) / "second" / "!!!"), name)
            compose_file = project / COMPOSE_FILENAME
            compose_file.touch()
            self.assertEqual(Docker.compose([alias / COMPOSE_FILENAME])[3], name)

            teardown_project(alias, output=subprocess.DEVNULL)
            run.assert_called_once_with(
                ["docker", "compose", "-p", name, "-f", compose_file, "down", "--remove-orphans", "-t", "1"],
                check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )

    @patch("pyra2yr.game.GameInstance.start")
    @patch("pyra2yr.game.prun")
    def test_game_stop_rejects_deleted_compose_file(self, run, _start):
        with TemporaryDirectory() as tmp:
            instance, _, _ = self._ra2yrcpp_config_setup(tmp)
            game = Game(instance.mcfg)
            run.return_value.stdout = b"1000"
            with patch.object(game.games[0], "reap") as reap:
                with self.assertRaises(FileNotFoundError) as error, game:
                    game.cfg.compose_file.unlink()
                    run.reset_mock()
                self.assertIn(str(game.cfg.compose_file), str(error.exception))
                run.assert_not_called()
                reap.assert_called_once_with()

    def _attempt_config(self, tmp, n):
        project = Path(tmp) / str(n) / "Same Attempt"
        project.mkdir(parents=True)
        return MultiGameInstanceConfig.from_dict({
            "project_directory": project,
            "scenario": {"map_path": "unused"}, "game_data_directory": Path(tmp) / "data",
            "players": [{"name": "p", "color": "Red", "side": 0, "location": 0, "ws_port": 14521}],
            "wine_desktop_resolution": "1280x720",
        })

    @patch("pyra2yr.game.GameInstance.prepare_instance_directory")
    @patch("pyra2yr.game.popen")
    @patch("pyra2yr.game.prun")
    def test_attempt_launch_and_teardown_are_scoped(self, run, popen, _prepare):
        run.return_value.stdout = b"1000"
        with TemporaryDirectory() as tmp:
            for n in (1, 2):
                cfg = self._attempt_config(tmp, n)
                name = Docker.project_name(cfg.project_directory)
                prefix = ["docker", "compose", "-p", name, "-f", cfg.compose_file]
                with Game(cfg):
                    popen.assert_called_once()
                    cmd = popen.call_args.args[0]
                    self.assertEqual(cmd[:7], prefix + ["run"])
                    self.assertIn(f"--name={name}-game-0", cmd)
                    self.assertEqual(cmd[cmd.index("--wine-desktop-resolution") + 1], "1280x720")
                self.assertEqual([c.args[0][:7] for c in run.call_args_list],
                                 [prefix + [op] for op in ("up", "run", "down")])
                for call in run.call_args_list:
                    self.assertGreater(call.kwargs["timeout"], 0)
                self.assertEqual(run.call_args.args[0], prefix + ["down", "--remove-orphans", "-t", "1"])
                run.reset_mock()
                popen.reset_mock()

    def test_batch_ports_publish_only_websockets(self):
        services = get_compose_dict([14521, 14522], "game", dynamic_ws_ports=True,
                                    separate_vnc_desktop=True)["services"]
        self.assertEqual(services["tunnel"]["ports"], ["127.0.0.1::14521", "127.0.0.1::14522"])
        for name, service in services.items():
            if name != "tunnel":
                self.assertNotIn("ports", service)
                self.assertEqual(service["network_mode"], "service:tunnel")

    @patch("pyra2yr.game.GameInstance.start")
    @patch("pyra2yr.game.get_game_uid", return_value=1000)
    @patch("pyra2yr.game.prun")
    def test_batch_discovers_websocket_port_in_its_own_project(self, run, _uid, _start):
        with TemporaryDirectory() as tmp:
            for n in (1, 2):
                cfg = self._attempt_config(tmp, n)
                cfg.dynamic_ws_ports = True
                host_port = 40000 + n
                run.return_value.stdout = f"127.0.0.1:{host_port}\n"
                with Game(cfg) as game:
                    name = Docker.project_name(cfg.project_directory)
                    run.assert_any_call(
                        ["docker", "compose", "-p", name, "-f", cfg.compose_file, "port", "tunnel", 14521],
                        check=True, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(game.ws_host_ports, {0: host_port})
                    self.assertEqual(game.human_players[0].ws_port, 14521)
                run.reset_mock()

    def test_spawn_settings_on_both_clients(self):
        # The normal AI is first in the roster, but human houses are numbered first, by color.
        cfg = MultiGameInstanceConfig.from_dict({
            "scenario": {"map_path": "unused", "bridges_destroyable": False},
            "players": [
                # Multi3: built-in AI players come after all non-built-in AI players.
                {"name": "normal AI", "color": "Red", "side": 2, "location": 0, "ai_difficulty": 1},
                # Multi2: the value of Color.Blue is 2.
                {"name": "watch", "color": "Blue", "side": 0, "location": -1, "is_observer": True},
                # Multi1: the value of Color.Yellow is 0.
                {"name": "human", "color": "Yellow", "side": 3},
            ],
        })
        # Each spawn.ini stores the local player's fields in [Settings].
        # In the human's INI, "watch" is the only other client, so its fields go in [Other1];
        # while in the observer's INI, the human is the only other client, so its fields go in [Other1].
        for player_index, watch_section in ((1, "Settings"), (2, "Other1")):
            with self.subTest(local_player=player_index):
                spawn_ini = ConfigParser()
                spawn_ini.optionxform = str
                spawn_ini.read_string(cfg.to_ini(player_index))

                # [IsSpectator] Multi2=True
                self.assertEqual(dict(spawn_ini["IsSpectator"]), {"Multi2": "True"})
                # watch: [Settings] IsSpectator=True
                # human: [Other1] IsSpectator=True
                self.assertTrue(spawn_ini.getboolean(watch_section, "IsSpectator"))
                # Country 0 and BridgeDestroy=False are explicit settings, not missing values.
                # watch: [Settings] Side=0
                # human: [Other1] Side=0
                self.assertEqual(spawn_ini.getint(watch_section, "Side"), 0)
                self.assertFalse(spawn_ini.getboolean("Settings", "BridgeDestroy"))
                self.assertNotIn("BridgeDestory", spawn_ini["Settings"])
                # Only the normal AI reserves a waypoint; both -1 and omission mean random.
                self.assertEqual(dict(spawn_ini["SpawnLocations"]), {"Multi3": "0"})

    def test_fixed_starts_must_be_unique_but_random_starts_can_repeat(self):
        players = [{"name": c, "color": c, "side": 0, "location": -1} for c in ("Red", "Blue")]
        scenario = {"map_path": "unused"}
        cfg = MultiGameInstanceConfig.from_dict({"scenario": scenario, "players": players})

        spawn_ini = ConfigParser()
        spawn_ini.optionxform = str
        spawn_ini.read_string(cfg.to_ini(0))

        self.assertNotIn("SpawnLocations", spawn_ini)
        self.assertNotIn("IsSpectator", spawn_ini)
        self.assertTrue(spawn_ini.getboolean("Settings", "BridgeDestroy"))

        # Two random starts reserve nothing; two requests for waypoint 0 conflict.
        for p in players:
            p["location"] = 0
        with self.assertRaisesRegex(RuntimeError, "location"):
            MultiGameInstanceConfig.from_dict({"scenario": scenario, "players": players})
