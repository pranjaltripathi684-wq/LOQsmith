# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Game library: finding launchers and games, program-name guesses, starting, the library file."""
import builtins
import contextlib
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from loqsmith import library as lib

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL_32 = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
XBOX_GAMES = r"SOFTWARE\Microsoft\GamingServices\PackageRepository\Root"
PACKAGES = (r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
            r"\AppModel\Repository\Packages")
HALO = "Microsoft.254428597CFE2_1.3872.7239.0_x64__8wekyb3d8bbwe"
ADD_ON = "38985CA0.HaloSkins_1.0.0.0_x64__5bkah9njm3e9g"
STUB = "38985CA0.MWIIDLC04GameStub04_0.0.9.0_x64__5bkah9njm3e9g"          # seen on a real PC
XBOX_APP = "Microsoft.GamingApp_2701.1001.48.0_x64__8wekyb3d8bbwe"


class FakeRegistry:
    def __init__(self, values=None, keys=None):
        self.values, self.keys = values or {}, keys or {}

    def value(self, hive, path, name):
        return self.values.get((hive, path, name))

    def subkeys(self, hive, path):
        return self.keys.get((hive, path), [])


def make_file(path: Path, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def acf(appid, name, installdir, flags=4):
    return (f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n'
            f'\t"StateFlags"\t\t"{flags}"\n\t"installdir"\t\t"{installdir}"\n}}\n')


def manifest(name, *entries, title=""):
    """How an app from Microsoft's Store describes itself (shortened from the Xbox app's)."""
    return (f'<?xml version="1.0" encoding="utf-8"?>\n<Package xmlns="http://schemas.microsoft.com'
            '/appx/manifest/foundation/windows10" xmlns:uap="http://schemas.microsoft.com/appx/'
            f'manifest/uap/windows10">\n<Identity Name="{name}" Publisher="CN=X" Version="1.0.0.0"/>'
            f'<Properties><DisplayName>{title}</DisplayName><Logo>StoreLogo.png</Logo></Properties>'
            f'<Applications>{"".join(entries)}</Applications></Package>')


def entry(app_id, title, big="Logo.png", small="Small.png", extra=""):
    return (f'<Application Id="{app_id}" Executable="x.exe"><uap:VisualElements DisplayName='
            f'"{title}" Square150x150Logo="{big}" Square44x44Logo="{small}" {extra}/></Application>')


class World(unittest.TestCase):
    """A fake PC with Steam (two libraries), Epic, GOG, Ubisoft Connect, Riot Client and the
    Xbox app, and seven games."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        t = self.tmp
        make_file(t / "Steam" / "steam.exe")
        self.steam, self.lib2 = t / "Steam", t / "SteamLibrary"
        apps = self.steam / "steamapps"
        (apps).mkdir(parents=True)
        (apps / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t\t"apps"\n\t\t{\n'
            '\t\t\t"1245620"\t\t"1"\n\t\t}\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
            % (str(self.steam).replace("\\", "\\\\"), str(self.lib2).replace("\\", "\\\\")))
        (apps / "appmanifest_1245620.acf").write_text(acf(1245620, "ELDEN RING", "ELDEN RING"))
        (apps / "appmanifest_228980.acf").write_text(
            acf(228980, "Steamworks Common Redistributables", "Steamworks Shared"))
        (apps / "appmanifest_999.acf").write_text(acf(999, "Half Downloaded", "half", 1026))
        er = apps / "common" / "ELDEN RING" / "Game"
        make_file(er / "eldenring.exe", 5000)
        make_file(er / "start_protected_game.exe", 3000)
        make_file(er / "unins000.exe", 9000)
        make_file(er / "EasyAntiCheat" / "EasyAntiCheat_EOS_Setup.exe", 9000)
        apps2 = self.lib2 / "steamapps"
        apps2.mkdir(parents=True)
        (apps2 / "appmanifest_570.acf").write_text(acf(570, "Dota 2", "dota 2 beta"))
        make_file(apps2 / "common" / "dota 2 beta" / "game" / "bin" / "win64" / "dota2.exe", 4000)
        make_file(apps2 / "common" / "dota 2 beta" / "game" / "bin" / "win64" / "vconsole2.exe", 50)
        cache = self.steam / "appcache" / "librarycache"
        make_file(cache / "1245620_library_600x900.jpg")             # old layout
        make_file(cache / "570" / "a1b2c3" / "library_600x900.jpg")   # new layout
        make_file(cache / "570" / "d4e5f6" / "logo.png")

        self.programdata = t / "ProgramData"
        manifests = self.programdata / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        manifests.mkdir(parents=True)
        make_file(t / "Epic" / "AlanWake2" / "AlanWake2.exe")
        make_file(t / "Epic" / "Launcher" / "Portal" / "Binaries" / "Win64" / "EpicGamesLauncher.exe")
        (manifests / "A.item").write_text(json.dumps({
            "DisplayName": "Alan Wake 2", "AppName": "Dill", "CatalogNamespace": "dc9d2e",
            "CatalogItemId": "4a5f0e", "InstallLocation": str(t / "Epic" / "AlanWake2"),
            "LaunchExecutable": "AlanWake2.exe", "AppCategories": ["public", "games"]}))
        (manifests / "B.item").write_text(json.dumps({
            "DisplayName": "Half Installed", "AppName": "Half", "CatalogNamespace": "x",
            "CatalogItemId": "y", "bIsIncompleteInstall": True}))
        (manifests / "C.item").write_text(json.dumps({
            "DisplayName": "Bad", "AppName": "a&calc", "CatalogNamespace": "x",
            "CatalogItemId": "y"}))

        witcher = make_file(t / "GOG" / "Witcher 3" / "bin" / "x64" / "witcher3.exe", 700)
        make_file(t / "GOG" / "Witcher 3" / "goggame-1207664643.ico")
        make_file(t / "GOG" / "Galaxy" / "GalaxyClient.exe")
        acu = t / "Ubisoft" / "Assassin's Creed Unity"
        make_file(acu / "ACU.exe", 900)
        make_file(t / "Ubisoft" / "Launcher" / "UbisoftConnect.exe")

        # Riot Client and VALORANT, as they were on the LOQ on 25 Dec 2026
        self.riot = make_file(t / "Riot Games" / "Riot Client" / "RiotClientServices.exe")
        self.valorant = t / "Riot Games" / "VALORANT" / "live"
        make_file(self.valorant / "VALORANT.exe", 100)
        make_file(self.valorant / "ShooterGame" / "Binaries" / "Win64"
                  / "VALORANT-Win64-Shipping.exe", 8000)
        self.riot_logo = make_file(self.programdata / "Riot Games" / "Metadata" / "valorant.live"
                                   / "valorant.live.ico")
        self.riot_file = self.programdata / "Riot Games" / "RiotClientInstalls.json"
        self.riot_file.write_text(json.dumps({
            "associated_client": {self.valorant.as_posix() + "/": self.riot.as_posix()},
            "rc_default": self.riot.as_posix(), "rc_live": self.riot.as_posix()}))

        # the Xbox app, one of its games, a game's add-on, and what an add-on leaves behind
        self.xbox = t / "WindowsApps" / XBOX_APP
        make_file(self.xbox / "assets" / "Xbox_AppList.scale-200.png", 20)
        make_file(self.xbox / "assets" / "Xbox_AppList.targetsize-256.png", 60)
        make_file(self.xbox / "assets" / "Xbox_AppList.targetsize-256_contrast-black.png", 90)
        make_file(self.xbox / "assets" / "Xbox_MedTile.scale-200.png", 21)
        (self.xbox / "AppxManifest.xml").write_text(manifest(
            "Microsoft.GamingApp",
            entry("Microsoft.Xbox.App", "XBOX", r"assets\Xbox_MedTile.png", r"assets\Xbox_AppList.png"),
            entry("Microsoft.Xbox.WidgetsApp", "Widgets", extra='AppListEntry="none"')))
        self.halo = t / "XboxGames" / "Halo Infinite" / "Content"
        make_file(self.halo / "HaloInfinite.exe", 600)
        make_file(self.halo / "GameLaunchHelper.exe", 900)
        make_file(self.halo / "Logo.png", 50)
        make_file(self.halo / "Small.png", 5)
        (self.halo / "appxmanifest.xml").write_text(manifest(
            "Microsoft.254428597CFE2", entry("HaloInfinite", "ms-resource:Title"),
            title="ms-resource:Title"))
        skins = t / "XboxGames" / "Halo Skins" / "Content"
        make_file(skins / "x.pak")
        (skins / "appxmanifest.xml").write_text(manifest("38985CA0.HaloSkins", title="Skins"))
        xbox = {}
        for i, (package, root) in enumerate((
                (HALO, self.halo), (ADD_ON, skins), (STUB, t / "WindowsApps" / STUB))):
            xbox[("HKLM", fr"{XBOX_GAMES}\{{{i}}}\x", "Package")] = package
            xbox[("HKLM", fr"{XBOX_GAMES}\{{{i}}}\x", "Root")] = "\\\\?\\" + str(root) + "\\"
        gog = r"SOFTWARE\WOW6432Node\GOG.com\Games"
        ubi = r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"
        self.reg = FakeRegistry(
            values={**xbox, **{
                        ("HKCU", fr"{UNINSTALL}\Riot Game {game}", what): value
                        for game, about in {
                            "valorant.live": ("VALORANT", self.valorant.as_posix(),
                                              self.riot_logo.as_posix()),
                            "Riot_Client.": ("Riot Client ", self.riot.parent.as_posix(), "")}.items()
                        for what, value in zip(("DisplayName", "InstallLocation", "DisplayIcon"),
                                               about)},
                    ("HKCU", fr"{PACKAGES}\{XBOX_APP}", "PackageRootFolder"): str(self.xbox),
                    ("HKLM", UNINSTALL_32 + r"\{E}", "DisplayName"): "Epic Games Launcher",
                    ("HKLM", UNINSTALL_32 + r"\{E}", "InstallLocation"): str(t / "Epic") + "\\",
                    ("HKLM", UNINSTALL_32 + r"\Uplay", "DisplayName"): "Ubisoft Connect",
                    ("HKLM", UNINSTALL_32 + r"\Uplay", "InstallLocation"):
                        str(t / "Ubisoft" / "Launcher") + "\\",
                    ("HKLM", r"SOFTWARE\WOW6432Node\GOG.com\GalaxyClient\paths", "client"):
                        str(t / "GOG" / "Galaxy"),
                    ("HKCU", r"Software\Valve\Steam", "SteamPath"): str(self.steam),
                    ("HKLM", gog + r"\1207664643", "gameName"): "The Witcher 3",
                    ("HKLM", gog + r"\1207664643", "exe"): str(witcher),
                    ("HKLM", gog + r"\1207664643", "path"): str(witcher.parent.parent.parent),
                    ("HKLM", ubi + r"\720", "InstallDir"): str(acu) + "/"},
            keys={("HKLM", gog): ["1207664643"], ("HKLM", ubi): ["720"],
                  ("HKCU", UNINSTALL): ["Farhand", "Riot Game Riot_Client.",
                                        "Riot Game valorant.live"],
                  ("HKLM", UNINSTALL_32): ["7-Zip", "{E}", "Uplay"],
                  ("HKCU", PACKAGES): ["Microsoft.GamingServices_1.0_x64__8wekyb3d8bbwe", XBOX_APP],
                  ("HKLM", XBOX_GAMES): ["{0}", "{1}", "{2}"],
                  **{("HKLM", fr"{XBOX_GAMES}\{{{i}}}"): ["x"] for i in range(3)}})
        self.env = {"ProgramData": str(self.programdata)}


class TestScanners(World):
    def test_vdf(self):
        data = lib.parse_vdf('"a"\n{\n "path" "C:\\\\Games\\\\Steam"\n "q" "say \\"hi\\""\n'
                             ' "b" { "c" "1" }\n}')
        self.assertEqual(data, {"a": {"path": "C:\\Games\\Steam", "q": 'say "hi"',
                                      "b": {"c": "1"}}})

    def test_steam(self):
        games = {g["name"]: g for g in lib.steam_games(self.reg, self.env)}
        self.assertEqual(set(games), {"ELDEN RING", "Dota 2"})     # no tools, no half installs
        er = games["ELDEN RING"]
        self.assertEqual(er["exes"], ["eldenring.exe"])           # not the EAC starter
        self.assertEqual(er["launch"], "steam://rungameid/1245620")
        self.assertEqual(games["Dota 2"]["exes"], ["dota2.exe", "vconsole2.exe"])
        self.assertTrue(games["Dota 2"]["logo"].endswith("logo.png"))
        self.assertTrue(er["logo"].endswith("1245620_library_600x900.jpg"))      # it has none

    def test_epic(self):
        games = lib.epic_games(self.reg, self.env)
        self.assertEqual([g["name"] for g in games], ["Alan Wake 2"])
        self.assertEqual(games[0]["launch"], "com.epicgames.launcher://apps/dc9d2e%3A4a5f0e%3A"
                                             "Dill?action=launch&silent=true")
        self.assertEqual(games[0]["exes"], ["alanwake2.exe"])
        self.assertTrue(games[0]["logo"].endswith("AlanWake2.exe"))     # the program's own icon

    def test_gog_and_ubisoft(self):
        gog = lib.gog_games(self.reg, self.env)[0]
        self.assertEqual((gog["name"], gog["exes"]), ("The Witcher 3", ["witcher3.exe"]))
        self.assertTrue(gog["launch"].endswith("witcher3.exe"))
        self.assertTrue(gog["logo"].endswith("goggame-1207664643.ico"))
        ubi = lib.ubisoft_games(self.reg, self.env)[0]
        self.assertEqual((ubi["name"], ubi["exes"], ubi["launch"]),
                         ("Assassin's Creed Unity", ["acu.exe"], "uplay://launch/720/0"))
        self.assertTrue(ubi["logo"].endswith("ACU.exe"))

    def test_riot(self):
        """Every game of Riot's has an entry of its own; so has Riot Client, which is no game."""
        games = lib.riot_games(self.reg, self.env)
        self.assertEqual(games, [{
            "key": "riot:valorant.live", "name": "VALORANT", "source": "riot",
            "folder": str(self.valorant), "launch": "riot:valorant.live",
            "exes": ["valorant-win64-shipping.exe", "valorant.exe"], "logo": str(self.riot_logo)}])
        self.riot_logo.unlink()
        self.assertTrue(lib.riot_games(self.reg, self.env)[0]["logo"].endswith("-Shipping.exe"))

    def test_riot_entries_that_are_no_game(self):
        for entry_, folder in (("Riot Game valorant.live", "C:/nothere"),      # left behind
                               ("Riot Game valorant.live --x", self.valorant.as_posix()),
                               ("Riot Game VALORANT", self.valorant.as_posix()),
                               ("Not a Riot Game valorant.live", self.valorant.as_posix())):
            key = fr"{UNINSTALL}\{entry_}"
            reg = FakeRegistry({("HKCU", key, "DisplayName"): "VALORANT",
                                ("HKCU", key, "InstallLocation"): folder},
                               {("HKCU", UNINSTALL): [entry_]})
            self.assertEqual(lib.riot_games(reg, self.env), [], entry_)

    def test_xbox(self):
        """A game, but neither its add-on nor what an add-on has left behind."""
        games = lib.xbox_games(self.reg, self.env)
        self.assertEqual(games, [{
            "key": "xbox:Microsoft.254428597CFE2_8wekyb3d8bbwe", "name": "Halo Infinite",
            "source": "xbox", "folder": str(self.halo), "exes": ["haloinfinite.exe"],
            "launch": r"shell:AppsFolder\Microsoft.254428597CFE2_8wekyb3d8bbwe!HaloInfinite",
            "logo": str(self.halo / "Logo.png")}])
        (self.halo / "appxmanifest.xml").write_text(manifest(
            "Microsoft.254428597CFE2", entry("HaloInfinite", "Halo: Infinite")))
        self.assertEqual(lib.xbox_games(self.reg, self.env)[0]["name"], "Halo: Infinite")

    def test_xbox_descriptions_that_cannot_be_used(self):
        about = self.halo / "appxmanifest.xml"
        halo = manifest("X", entry("HaloInfinite", "Halo"))
        for text in ("", "not xml", "<Package/>", f"{halo}<!--{'x' * lib.MAX_ABOUT}-->",
                     manifest("X", entry("Halo!Infinite", "Halo")),
                     manifest("X", entry("HaloInfinite", "Halo", extra='AppListEntry="none"'))):
            about.write_text(text)
            self.assertEqual(lib.xbox_games(self.reg, self.env), [], text[:60])
        outside = make_file(self.tmp / "Steam" / "steam.png")
        about.write_text(manifest("X", entry("HaloInfinite", "Halo", r"..\..\..\Steam\steam.png",
                                             str(outside))))
        self.assertTrue(lib.xbox_games(self.reg, self.env)[0]["logo"].endswith("HaloInfinite.exe"))

    def test_nothing_installed(self):
        empty, env = FakeRegistry(), {"ProgramData": str(self.tmp / "none")}
        for _, scanner in lib.SCANNERS:
            self.assertEqual(scanner(empty, env), [])
        self.assertEqual(lib.installed_launchers(empty, env), [])


class TestLaunchers(World):
    def test_all_that_are_installed(self):
        found = lib.installed_launchers(self.reg, self.env)
        self.assertEqual([(x["key"], x["name"], Path(x["logo"]).name) for x in found], [
            ("riot", "Riot Client", "RiotClientServices.exe"), ("steam", "Steam", "steam.exe"),
            ("epic", "Epic Games", "EpicGamesLauncher.exe"), ("gog", "GOG Galaxy", "GalaxyClient.exe"),
            ("ubisoft", "Ubisoft Connect", "UbisoftConnect.exe"),
            ("xbox", "Xbox", "Xbox_AppList.targetsize-256.png")])

    def test_what_a_removed_launcher_leaves_behind_is_none(self):
        """Steam was removed from the LOQ, but its folder is still in the registry."""
        (self.steam / "steam.exe").unlink()
        self.riot.unlink()
        self.assertEqual([x["key"] for x in lib.installed_launchers(self.reg, self.env)],
                         ["epic", "gog", "ubisoft", "xbox"])

    def test_one_that_cannot_be_read_does_not_hide_the_others(self):
        self.reg.values[("HKLM", r"SOFTWARE\WOW6432Node\GOG.com\GalaxyClient\paths", "client")] = 7
        self.riot_file.write_text("half a fi")
        self.assertEqual([x["key"] for x in lib.installed_launchers(self.reg, self.env)],
                         ["steam", "epic", "ubisoft", "xbox"])

    def test_an_unexpected_error_in_one_does_not_hide_the_others(self):
        def broken(_reg, _env):
            raise OSError("in use")
        with patch.dict(lib.LAUNCHERS, {"steam": ("Steam", broken)}):
            self.assertEqual([x["key"] for x in lib.installed_launchers(self.reg, self.env)],
                             ["riot", "epic", "gog", "ubisoft", "xbox"])

    def test_opening_one(self):
        started = []
        for key in ("riot", "xbox"):
            lib.open_launcher(key, started.append, self.reg, self.env)
        self.assertEqual(started, [
            lib.Start(str(self.riot), "", str(self.riot.parent)),
            lib.Start(r"shell:AppsFolder\Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App")])
        self.riot.unlink()                                             # removed since the last look
        for key in ("riot", "origin"):
            with self.assertRaisesRegex(ValueError, "not installed"):
                lib.open_launcher(key, started.append, self.reg, self.env)
        self.assertEqual(len(started), 2)


class TestLaunching(World):
    def start(self, target):
        started = []
        lib.launch({"name": "x", "launch": target}, started.append, self.env)
        return started[0]

    def test_only_checked_targets_start(self):
        for target in ["steam://rungameid/570", "uplay://launch/720/0",
                       "goggalaxy://openGameView/12",
                       "com.epicgames.launcher://apps/a%3Ab%3Ac?action=launch&silent=true",
                       r"shell:AppsFolder\Microsoft.254428597CFE2_8wekyb3d8bbwe!HaloInfinite"]:
            self.assertEqual(self.start(target), lib.Start(target))
        exe = str(self.tmp / "GOG" / "Witcher 3" / "bin" / "x64" / "witcher3.exe")
        self.assertEqual(self.start(exe), lib.Start(exe, "", str(Path(exe).parent)))
        for bad in ["steam://rungameid/570;calc", "steam://rungameid/570/../../x",
                    "steam://rungameid/570\n", "http://example.com/game.exe",
                    "file:///C:/Windows/System32/cmd.exe",
                    "C:\\nothere\\game.exe", "game.exe", "cmd /c calc", None, 7,
                    "com.epicgames.launcher://apps/a%3Ab%3Ac?action=launch&silent=true&x=1",
                    r"shell:AppsFolder\x", "shell:startup", r"shell:AppsFolder\..\calc.exe",
                    r"shell:AppsFolder\Microsoft.254428597CFE2_8wekyb3d8bbwe!Halo\..\x",
                    r"shell:::{645FF040-5081-101B-9F08-00AA002F954E}"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.start(bad)

    def test_a_riot_game_starts_like_its_own_shortcut(self):
        self.assertEqual(self.start("riot:valorant.live"), lib.Start(
            str(self.riot), "--launch-product=valorant --launch-patchline=live",
            str(self.riot.parent)))
        for bad in ("riot:valorant", "riot:valorant.live --x", "riot:valorant.live\n", "riot:.live",
                    'riot:valorant.live"', "riot:valorant.live.x", "riot:" + "x" * 50 + ".live"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.start(bad)

    def test_riot_client_is_looked_up_at_every_start(self):
        """Its place comes from Riot's own file, never from ours, and nothing else is started."""
        other = make_file(self.tmp / "Moved" / "RiotClientServices.exe")
        calc = make_file(self.tmp / "calc.exe")
        for places, expected in (({"rc_default": str(other)}, other),
                                 ({"rc_default": str(calc), "rc_live": str(other)}, other),
                                 ({"rc_default": str(calc)}, None),
                                 ({"rc_default": "RiotClientServices.exe"}, None),
                                 ({"rc_default": r"\\server\x\RiotClientServices.exe"}, None),
                                 ({"rc_default": ["x"]}, None), ([], None), (None, None)):
            self.riot_file.write_text(json.dumps(places))
            with self.subTest(places=places):
                if expected:
                    self.assertEqual(self.start("riot:valorant.live").target, str(expected))
                else:
                    with self.assertRaisesRegex(ValueError, "Riot Client"):
                        self.start("riot:valorant.live")
        self.riot_file.unlink()
        with self.assertRaisesRegex(ValueError, "Riot Client"):
            self.start("riot:valorant.live")

    def test_files_on_other_computers_are_not_even_looked_for(self):
        """Looking for one would already sign in there, or wait for a computer that is off."""
        asked = []
        self.riot_file.write_text(json.dumps({"rc_default": r"\\server\x\RiotClientServices.exe",
                                              "rc_live": "//server/x/RiotClientServices.exe"}))
        with patch.object(lib.os.path, "isfile", side_effect=lambda p: asked.append(str(p))):
            self.assertIsNone(lib.riot_client(self.env))
        self.assertEqual(asked, [])
        self.assertIsNone(lib.manual_game({"exe": r"\\server\x\Game.exe"})["logo"])

    def test_games_on_other_computers_are_not_opened(self):
        """The launchers' files say where a game is, and other programs can write into some of
        them. A game that is still known by its number can be started by its launcher."""
        far, asked = r"\\server\x", []
        (self.steam / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders" { "1" { "path" "%s" } }' % far.replace("\\", "\\\\"))
        epic = self.programdata / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests" / "A.item"
        about = json.loads(epic.read_text())
        epic.write_text(json.dumps({**about, "InstallLocation": far}))
        epic.with_name("D.item").write_text(json.dumps(
            {**about, "AppName": "Far", "InstallLocation": far, "LaunchExecutable": ""}))
        for (hive, path, name), value in list(self.reg.values.items()):
            if name in ("InstallLocation", "DisplayIcon", "InstallDir", "path", "Root"):
                self.reg.values[hive, path, name] = far
            elif name == "exe":
                self.reg.values[hive, path, name] = far + r"\witcher3.exe"

        def watched(real):
            def ask(path, *more, **options):
                if str(path).startswith(("\\\\server", "//server")):
                    asked.append(f"{real.__name__} {path}")
                    raise OSError(53, "The network path was not found")
                return real(path, *more, **options)
            return ask
        places = [(lib.os.path, n) for n in ("isfile", "isdir", "exists", "realpath")]
        places += [(lib.os, n) for n in ("stat", "lstat", "scandir", "listdir")]
        with contextlib.ExitStack() as stack:
            for owner, name in (*places, (builtins, "open"), (io, "open")):
                stack.enter_context(patch.object(owner, name, watched(getattr(owner, name))))
            library = lib.Library(self.tmp / "user", self.reg, self.env)
            library.scan()
            self.reg.values["HKCU", r"Software\Valve\Steam", "SteamPath"] = far
            self.assertIsNone(lib.steam_root(self.reg))
        self.assertEqual(asked, [])
        self.assertEqual(library.problems, [])
        self.assertEqual({g["key"]: g["launch"][:20] for g in library.games}, {
            "steam:1245620": "steam://rungameid/12", "epic:Dill": "com.epicgames.launch",
            "epic:Far": "com.epicgames.launch", "gog:1207664643": "goggalaxy://openGame",
            "ubisoft:720": "uplay://launch/720/0"})

    def test_what_windows_is_told(self):
        with patch.object(lib.os, "startfile", create=True) as startfile:
            lib.launch({"launch": "steam://rungameid/570"}, env=self.env)
            startfile.assert_called_once_with("steam://rungameid/570")
            lib.launch({"launch": "riot:valorant.live"}, env=self.env)
            startfile.assert_called_with(
                str(self.riot), arguments="--launch-product=valorant --launch-patchline=live",
                cwd=str(self.riot.parent))


class TestLibraryFile(World):
    def setUp(self):
        super().setUp()
        self.now = time.time() + 30 * 86400            # the games were installed a month ago
        self.library = self.open()

    def open(self):
        return lib.Library(self.tmp / "user", self.reg, self.env, clock=lambda: self.now)

    @staticmethod
    def shown(library):
        return [g["name"] for g in library.summary()["games"]]

    def uninstall_valorant(self):
        self.reg.keys[("HKCU", UNINSTALL)].remove("Riot Game valorant.live")

    def test_scan_add_hide_and_reload(self):
        library = self.library
        names = [g["name"] for g in library.scan()]
        self.assertEqual(names, ["Alan Wake 2", "Assassin's Creed Unity", "Dota 2", "ELDEN RING",
                                 "Halo Infinite", "The Witcher 3", "VALORANT"])
        tool = make_file(self.tmp / "Emu" / "Dolphin.exe", 10)
        added = library.add(str(tool), "Dolphin")
        self.assertEqual((added["source"], added["exes"]), ("manual", ["dolphin.exe"]))
        library.hide("steam:570")
        again = self.open()
        self.assertIn("Dolphin", self.shown(again))
        self.assertNotIn("Dota 2", self.shown(again))
        self.assertEqual(again.summary()["hidden"], 1)
        with self.assertRaises(ValueError):
            again.add(str(self.tmp / "nothere.exe"))

    def test_launchers_are_looked_up_and_not_kept(self):
        self.assertEqual(self.library.summary()["launchers"], [])
        self.library.scan()
        self.assertEqual([x["key"] for x in self.library.summary()["launchers"]],
                         ["riot", "steam", "epic", "gog", "ubisoft", "xbox"])
        self.assertNotIn("Riot Client", self.library.path.read_text(encoding="utf-8"))
        self.assertEqual(self.open().summary()["launchers"], [])

    def test_a_look_in_between_searches_only_what_is_new(self):
        """The app looks every few minutes, which must not keep the disk busy."""
        self.library.scan()
        before = self.library.games
        with patch.object(lib, "search", side_effect=lib.search) as search:
            def searched():
                folders = sorted(Path(c.args[0]).name for c in search.call_args_list)
                search.reset_mock()
                return folders
            self.library.scan(afresh=False)
            self.assertEqual((searched(), self.library.games), ([], before))

            (self.steam / "steamapps" / "appmanifest_7.acf").write_text(
                acf(7, "New Game", "New Game"))
            make_file(self.steam / "steamapps" / "common" / "New Game" / "new.exe")
            self.library.scan(afresh=False)
            self.assertEqual(searched(), ["New Game"])
            self.assertIn("New Game", self.shown(self.open()))

            unity = self.tmp / "Ubisoft" / "Assassin's Creed Unity"
            (unity / "ACU.exe").rename(unity / "Unity.exe")               # its icon was the logo
            self.library.scan(afresh=False)
            self.assertEqual(searched(), ["Assassin's Creed Unity"])
            self.assertEqual({g["name"]: g for g in self.library.games}
                             ["Assassin's Creed Unity"]["exes"], ["unity.exe"])

            self.library.scan()                                                # "Rescan"
            every = searched()
            self.assertIn("live", every)
            self.now = time.time()                  # just installed: more may still be coming
            self.library.scan(afresh=False)
            self.assertEqual(searched(), every)

    def test_a_look_is_saved_only_if_something_changed(self):
        self.library.scan()
        self.library.path.unlink()
        self.library.scan(afresh=False)
        self.assertFalse(self.library.path.exists())
        self.uninstall_valorant()
        self.library.scan(afresh=False)
        self.assertIn("Dota 2", self.shown(self.open()))
        self.assertNotIn("VALORANT", self.shown(self.open()))

    def test_a_launcher_that_cannot_be_read_now_keeps_its_games(self):
        self.library.scan()

        def broken(*_):
            raise OSError("in use")
        scanners = [(s, broken if s == "steam" else look) for s, look in lib.SCANNERS]
        self.uninstall_valorant()
        with patch.object(lib, "SCANNERS", scanners):
            self.library.scan(afresh=False)
        self.assertIn("Dota 2", self.shown(self.library))
        self.assertNotIn("VALORANT", self.shown(self.library))
        self.assertEqual(self.library.summary()["problems"], ["Steam: in use"])

    def test_a_found_game_that_was_added_by_hand_before(self):
        """Up to 0.13, VALORANT had to be added by hand. It is still one game, not two."""
        exe = str(self.valorant / "VALORANT.exe")
        riot, self.reg.keys[("HKCU", UNINSTALL)] = self.reg.keys[("HKCU", UNINSTALL)], []
        self.library.scan()
        self.assertEqual(self.library.add(exe)["source"], "manual")
        self.reg.keys[("HKCU", UNINSTALL)] = riot
        self.library.scan(afresh=False)
        self.assertEqual([g["key"] for g in self.library.games if g["name"] == "VALORANT"],
                         ["riot:valorant.live"])

    def test_adding_a_found_game_shows_it_again(self):
        self.library.scan()
        self.library.hide("riot:valorant.live")
        self.assertNotIn("VALORANT", self.shown(self.library))
        game = self.library.add(str(self.valorant / "VALORANT.exe").replace("live", "LIVE"))
        self.assertEqual((game["key"], self.library.manual), ("riot:valorant.live", []))
        self.assertIn("VALORANT", self.shown(self.library))
        # another program in its folder, say one that starts it with a mod, is one of its own
        mod = make_file(self.valorant / "ModLoader.exe", 1)
        self.assertEqual(self.library.add(str(mod))["source"], "manual")
        self.library.scan()
        self.assertIn("ModLoader", self.shown(self.library))

    def test_a_game_added_by_hand_is_taken_out_for_good(self):
        self.library.scan()
        game = self.library.add(str(make_file(self.tmp / "Emu" / "Dolphin.exe")))
        self.library.hide(game["key"])
        self.library.unhide_all()
        for library in (self.library, self.open()):
            self.assertNotIn("Dolphin", self.shown(library))
            self.assertEqual(library.summary()["hidden"], 0)

    def test_the_overlay_s_look_is_kept(self):
        self.assertEqual((self.library.overlay_size, self.library.overlay_corner),
                         ("line", "top-right"))
        self.library.set_overlay_look("fps", "bottom-left")
        again = self.open().summary()
        self.assertEqual((again["overlay_size"], again["overlay_corner"]), ("fps", "bottom-left"))
        self.library.set_overlay_look("huge", "middle")
        self.assertEqual((self.library.overlay_size, self.library.overlay_corner),
                         ("line", "top-right"))

    def test_tampered_file_is_cleaned(self):
        user = self.tmp / "user2"
        user.mkdir()
        (user / lib.LIBRARY_FILE).write_text(json.dumps({
            "games": [{"key": "steam:1", "name": "Ok", "source": "steam",
                       "launch": "steam://rungameid/1", "exes": ["ok.exe", "evil.bat", 5],
                       "logo": r"\\server\x\logo.png"},
                      {"key": "x", "name": "Bad", "source": "nowhere", "launch": "x"}, "junk"],
            "manual": [{"exe": "notaprogram.txt"}, {"exe": "C:\\Games\\real.exe"}],
            "hidden": ["steam:2", 7], "overlay_auto": "yes", "overlay_size": ["fps"],
            "overlay_corner": "middle"}))
        library = lib.Library(user, FakeRegistry(), {})
        self.assertEqual([(g["name"], g["exes"], g["logo"]) for g in library.games],
                         [("Ok", ["ok.exe"], None)])
        self.assertEqual(len(library.manual), 1)
        self.assertEqual(library.hidden, {"steam:2"})
        self.assertFalse(library.overlay_auto)
        self.assertEqual((library.overlay_size, library.overlay_corner), ("line", "top-right"))

    def test_a_file_from_before_0_14(self):
        """It has the games' covers, no logos. The first look fills them in."""
        self.library.scan()
        data = json.loads(self.library.path.read_text(encoding="utf-8"))
        for game in data["games"]:
            game["cover"] = game.pop("logo")
        del data["overlay_size"], data["overlay_corner"]
        self.library.path.write_text(json.dumps(data))
        old = self.open()
        self.assertEqual({g["logo"] for g in old.games}, {None})
        old.scan(afresh=False)
        self.assertNotIn(None, {g["logo"] for g in old.games})
        self.assertEqual(old.summary()["overlay_size"], "line")

    def test_wrong_kinds_of_values_do_not_stop_the_app(self):
        game = {"key": "steam:1", "name": "x", "source": "steam", "launch": "steam://rungameid/1"}
        for data in ({"games": 5}, {"manual": 5}, {"hidden": 5}, {"games": [{**game, "exes": 5}]},
                     {"games": [{**game, "logo": 5}]}, {"games": {"a": 1}}, [1], None):
            self.library.path.parent.mkdir(exist_ok=True)
            self.library.path.write_text(json.dumps(data))
            with self.subTest(data=data):
                self.assertEqual(self.open().summary()["hidden"], 0)


if __name__ == "__main__":
    unittest.main()
