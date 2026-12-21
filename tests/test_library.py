# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Game library: launcher scanning, program-name guesses, launching, the library file."""
import json
import tempfile
import unittest
from pathlib import Path

from loqsmith import library as lib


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


class World(unittest.TestCase):
    """A fake PC with Steam (two libraries), Epic, GOG and Ubisoft Connect."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        t = self.tmp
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

        self.programdata = t / "ProgramData"
        manifests = self.programdata / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
        manifests.mkdir(parents=True)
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
        acu = t / "Ubisoft" / "Assassin's Creed Unity"
        make_file(acu / "ACU.exe", 900)
        gog = r"SOFTWARE\WOW6432Node\GOG.com\Games"
        ubi = r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"
        self.reg = FakeRegistry(
            values={("HKCU", r"Software\Valve\Steam", "SteamPath"): str(self.steam),
                    ("HKLM", gog + r"\1207664643", "gameName"): "The Witcher 3",
                    ("HKLM", gog + r"\1207664643", "exe"): str(witcher),
                    ("HKLM", gog + r"\1207664643", "path"): str(witcher.parent.parent.parent),
                    ("HKLM", ubi + r"\720", "InstallDir"): str(acu) + "/"},
            keys={("HKLM", gog): ["1207664643"], ("HKLM", ubi): ["720"]})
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
        self.assertTrue(er["cover"].endswith("1245620_library_600x900.jpg"))
        self.assertEqual(games["Dota 2"]["exes"], ["dota2.exe", "vconsole2.exe"])
        self.assertTrue(games["Dota 2"]["cover"].endswith("library_600x900.jpg"))

    def test_epic(self):
        games = lib.epic_games(self.reg, self.env)
        self.assertEqual([g["name"] for g in games], ["Alan Wake 2"])
        self.assertEqual(games[0]["launch"], "com.epicgames.launcher://apps/dc9d2e%3A4a5f0e%3A"
                                             "Dill?action=launch&silent=true")
        self.assertEqual(games[0]["exes"], ["alanwake2.exe"])

    def test_gog_and_ubisoft(self):
        gog = lib.gog_games(self.reg, self.env)[0]
        self.assertEqual((gog["name"], gog["exes"]), ("The Witcher 3", ["witcher3.exe"]))
        self.assertTrue(gog["launch"].endswith("witcher3.exe"))
        ubi = lib.ubisoft_games(self.reg, self.env)[0]
        self.assertEqual((ubi["name"], ubi["exes"], ubi["launch"]),
                         ("Assassin's Creed Unity", ["acu.exe"], "uplay://launch/720/0"))

    def test_nothing_installed(self):
        empty = FakeRegistry()
        for _, scanner in lib.SCANNERS:
            self.assertEqual(scanner(empty, {"ProgramData": str(self.tmp / "none")}), [])


class TestLaunching(World):
    def test_only_checked_targets_start(self):
        started = []
        ok = ["steam://rungameid/570", "uplay://launch/720/0", "goggalaxy://openGameView/12",
              "com.epicgames.launcher://apps/a%3Ab%3Ac?action=launch&silent=true"]
        for target in ok:
            lib.launch({"name": "x", "launch": target}, lambda t, cwd: started.append((t, cwd)))
        self.assertEqual([t for t, _ in started], ok)
        exe = str(self.tmp / "GOG" / "Witcher 3" / "bin" / "x64" / "witcher3.exe")
        lib.launch({"name": "x", "launch": exe}, lambda t, cwd: started.append((t, cwd)))
        self.assertEqual(started[-1], (exe, str(Path(exe).parent)))
        for bad in ["steam://rungameid/570;calc", "steam://rungameid/570/../../x",
                    "http://example.com/game.exe", "file:///C:/Windows/System32/cmd.exe",
                    "C:\\nothere\\game.exe", "game.exe", "cmd /c calc",
                    "com.epicgames.launcher://apps/a%3Ab%3Ac?action=launch&silent=true&x=1"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lib.launch({"name": "x", "launch": bad}, lambda t, cwd: started.append(t))
        self.assertEqual(len(started), 5)


class TestLibraryFile(World):
    def test_scan_add_hide_and_reload(self):
        library = lib.Library(self.tmp / "user", self.reg, self.env)
        names = [g["name"] for g in library.scan()]
        self.assertEqual(names, ["Alan Wake 2", "Assassin's Creed Unity", "Dota 2", "ELDEN RING",
                                 "The Witcher 3"])
        tool = make_file(self.tmp / "Emu" / "Dolphin.exe", 10)
        added = library.add(str(tool), "Dolphin")
        self.assertEqual((added["source"], added["exes"]), ("manual", ["dolphin.exe"]))
        library.hide("steam:570")
        again = lib.Library(self.tmp / "user", self.reg, self.env)
        shown = [g["name"] for g in again.summary()["games"]]
        self.assertIn("Dolphin", shown)
        self.assertNotIn("Dota 2", shown)
        self.assertEqual(again.summary()["hidden"], 1)
        with self.assertRaises(ValueError):
            again.add(str(self.tmp / "nothere.exe"))

    def test_tampered_file_is_cleaned(self):
        user = self.tmp / "user2"
        user.mkdir()
        (user / lib.LIBRARY_FILE).write_text(json.dumps({
            "games": [{"key": "steam:1", "name": "Ok", "source": "steam",
                       "launch": "steam://rungameid/1", "exes": ["ok.exe", "evil.bat", 5]},
                      {"key": "x", "name": "Bad", "source": "nowhere", "launch": "x"}, "junk"],
            "manual": [{"exe": "notaprogram.txt"}, {"exe": "C:\\Games\\real.exe"}],
            "hidden": ["steam:2", 7], "overlay_auto": "yes"}))
        library = lib.Library(user, FakeRegistry(), {})
        self.assertEqual([(g["name"], g["exes"]) for g in library.games], [("Ok", ["ok.exe"])])
        self.assertEqual(len(library.manual), 1)
        self.assertEqual(library.hidden, {"steam:2"})
        self.assertFalse(library.overlay_auto)


if __name__ == "__main__":
    unittest.main()
