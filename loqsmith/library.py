# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Game library: the launchers on this PC and their installed games (Riot Games, Steam, Epic
Games, GOG, Ubisoft Connect and Xbox), plus games you add yourself.

Everything here is read-only and runs as the user. It reads the launchers' own files and
registry entries (none of which need admin) and never changes them. Starting a game goes
through its launcher, the same way a desktop shortcut does, and only for launch targets
that pass a strict check: a launcher link with a numeric or plain ID, a Riot game by its two
short names, an app of Microsoft's Store by its full name, or a program file that exists.
Where a launcher is, is looked up at every start and never taken from LOQsmith's own file.

Each game also gets a best guess at the program names it runs as, so a game profile (an
automation rule) can be made in one click. The guess comes from the launcher when it says
(Epic, GOG) or from the largest programs in the game folder otherwise, and can be edited.
Its logo is a picture that the launcher has put on this PC, or the icon of its program:
nothing is downloaded.
"""
import glob
import hashlib
import json
import os
import re
import time
from pathlib import Path, PureWindowsPath
from typing import NamedTuple
from xml.etree import ElementTree

SOURCES = {"riot": "Riot Games", "steam": "Steam", "epic": "Epic Games", "gog": "GOG",
           "ubisoft": "Ubisoft Connect", "xbox": "Xbox", "manual": "Added by you"}
OVERLAY_SIZES = {"line": "One line", "fps": "FPS only", "full": "Full"}   # the first: standard
OVERLAY_CORNERS = {"top-right": "Top right", "top-left": "Top left",
                   "bottom-right": "Bottom right", "bottom-left": "Bottom left"}
LIBRARY_FILE = "library.json"
MAX_MANUAL = 200
NEW_GAME_S = 3 * 86400          # a game's folder that is younger may still be downloading
MAX_ABOUT = 1_000_000           # bytes of an app's own description; the Xbox app's has 87,000

# Steam entries that are runtimes or tools, not games
STEAM_TOOLS = {"228980", "1070560", "1391110", "1628350", "250820", "1826330", "1493710",
               "2180100", "2348590", "2805730", "3658110"}
# programs in a game folder that are never the game itself
_NOT_GAME_EXE = re.compile(
    r"unins|setup|install|redist|vc_?redist|dxsetup|directx|crash|report|prereq|"
    r"easyanticheat|eac_|battleye|beservice|dotnet|python|updater|update|helper|cefprocess|"
    r"webhelper|uploader|benchmark|editor|server|vulkaninfo|7z|touchup|ue4prereq|"
    r"unitycrashhandler|launcherpatcher|notification|overlay|start_protected_game",
    re.IGNORECASE)
_SKIP_DIRS = {"_commonredist", "redist", "redistributable", "redistributables", "directx",
              "dotnet", "easyanticheat", "battleye", "engine", "__installer", "prereqs",
              "vcredist", "_redist", "support", "installers", "crashreportclient"}
_WALK_DEPTH, _WALK_FILES = 4, 6000

_STEAM_LINK = re.compile(r"^steam://rungameid/\d{1,10}$")
_EPIC_LINK = re.compile(r"^com\.epicgames\.launcher://apps/[A-Za-z0-9._-]{1,64}%3A"
                        r"[A-Za-z0-9._-]{1,64}%3A[A-Za-z0-9._-]{1,64}"
                        r"\?action=launch&silent=true$")
_UPLAY_LINK = re.compile(r"^uplay://launch/\d{1,10}/0$")
_GOG_LINK = re.compile(r"^goggalaxy://openGameView/\d{1,20}$")
_STORE_LINK = re.compile(r"shell:AppsFolder\\[A-Za-z0-9.-]{3,50}_[0-9a-hjkmnp-tv-z]{13}"
                         r"![A-Za-z0-9.-]{1,64}")
_RIOT_GAME = re.compile(r"riot:([a-z0-9_]{1,40})\.([a-z0-9_]{1,40})")       # product, patch line
_TOKEN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# where Windows lists what is installed
_UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
_UNINSTALL_32 = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
_STORE_APPS = (r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion"
               r"\AppModel\Repository\Packages")
_XBOX_GAMES = r"SOFTWARE\Microsoft\GamingServices\PackageRepository\Root"
_RIOT_ENTRY = re.compile(r"Riot Game ([a-z0-9_]{1,40}\.[a-z0-9_]{1,40})")   # not Riot Client's own
# name_version_processor_resource_publisher; name and publisher together are its family
_PACKAGE = re.compile(r"([A-Za-z0-9.-]{3,50})_[0-9.]+_[A-Za-z0-9]+_[A-Za-z0-9.-]*"
                      r"_([0-9a-hjkmnp-tv-z]{13})")
_FOR_LIGHT_OR_CONTRAST = re.compile(r"contrast-|theme-light|lightunplated", re.IGNORECASE)


# ---- reading the registry ----------------------------------------------------------------

class WinRegistry:
    """Read-only registry access. Anything missing or unreadable reads as 'not there'."""

    @staticmethod
    def _hive(name):
        import winreg
        return {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[name]

    def value(self, hive: str, path: str, name: str):
        try:
            import winreg
            with winreg.OpenKey(self._hive(hive), path) as key:
                value, _ = winreg.QueryValueEx(key, name)
        except (OSError, ImportError):
            return None
        return value if isinstance(value, (str, int)) else None

    def subkeys(self, hive: str, path: str) -> list[str]:
        try:
            import winreg
            names = []
            with winreg.OpenKey(self._hive(hive), path) as key:
                i = 0
                while True:
                    try:
                        names.append(winreg.EnumKey(key, i))
                    except OSError:
                        break
                    i += 1
            return names
        except (OSError, ImportError):
            return []


# ---- helpers ------------------------------------------------------------------------------

def parse_vdf(text: str) -> dict:
    """Valve's KeyValues text format: "key" "value" pairs and "key" { ... } blocks."""
    root: dict = {}
    stack, key = [root], None
    for quoted, brace in re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text):
        if brace == "{":
            child: dict = {}
            if key is not None:
                stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        else:
            value = re.sub(r"\\(.)", r"\1", quoted)
            if key is None:
                key = value
            else:
                stack[-1][key] = value
                key = None
    return root


def _on_this_pc(value) -> Path | None:
    """A full path on one of this PC's drives. Not one on another computer: only looking for
    such a file would already sign in there, or wait for a computer that is off."""
    if not isinstance(value, (str, Path)) or not str(value):
        return None
    path = Path(value)
    return path if path.is_absolute() and not str(path).startswith(("\\\\", "//")) else None


def _file(value, name: str | None = None) -> Path | None:
    """A file on this PC, if it is there. name: what it has to be called."""
    path = _on_this_pc(value)
    right = path is not None and (name is None or path.name.lower() == name.lower())
    return path if right and os.path.isfile(path) else None


def _folder(value) -> Path | None:
    path = _on_this_pc(value)
    return path if path is not None and os.path.isdir(path) else None


def search(folder, limit: int = 2) -> tuple[list[str], str | None]:
    """The names a game most likely runs as: those of the largest .exe files in its folder that
    are not installers, crash reporters, anti-cheat or the like. And the largest one itself,
    for its icon."""
    root = _folder(folder)
    if root is None:
        return [], None
    found, seen = [], 0
    base_depth = len(root.parts)
    for here, dirs, files in os.walk(root):
        depth = len(Path(here).parts) - base_depth
        dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS] if depth < _WALK_DEPTH else []
        for name in files:
            seen += 1
            if name.lower().endswith(".exe") and not _NOT_GAME_EXE.search(name):
                try:
                    size = (Path(here) / name).stat().st_size
                except OSError:
                    continue
                found.append((size, name.lower(), os.path.join(here, name)))
        if seen > _WALK_FILES:
            break
    found.sort(reverse=True)
    names = list(dict.fromkeys(name for _, name, _ in found))
    return names[:limit], found[0][2] if found else None


def _game(key, name, source, folder, exes, launch, logo=None) -> dict:
    """logo: a picture, or a program that has the logo as its icon."""
    return {"key": key, "name": str(name).strip(), "source": source,
            "folder": str(Path(folder)) if folder else None, "exes": list(exes),
            "launch": launch, "logo": str(logo) if logo else None}


# ---- the launchers' games ------------------------------------------------------------------
# find: how to look for a game's programs in its folder; see Library.scan

def riot_client(env) -> Path | None:
    """The program that starts every game of Riot's, where Riot's own file says it is."""
    places = Path(env.get("ProgramData") or r"C:\ProgramData") / "Riot Games"
    try:
        data = json.loads((places / "RiotClientInstalls.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    clients = [data.get("rc_default"), data.get("rc_live")] if isinstance(data, dict) else []
    return next(filter(None, (_file(c, "RiotClientServices.exe") for c in clients)), None)


def riot_games(reg, env, find=search) -> list[dict]:
    """Riot adds each of its games to Windows' list of installed programs, for the user who
    installed it: "Riot Game valorant.live"."""
    games = []
    for entry in reg.subkeys("HKCU", _UNINSTALL):
        match, key = _RIOT_ENTRY.fullmatch(entry), f"{_UNINSTALL}\\{entry}"
        if match is None:
            continue
        name = reg.value("HKCU", key, "DisplayName")
        folder = _folder(reg.value("HKCU", key, "InstallLocation"))
        if not isinstance(name, str) or not name.strip() or folder is None:
            continue
        exes, program = find(folder)
        games.append(_game(f"riot:{match[1]}", name, "riot", folder, exes, f"riot:{match[1]}",
                           _file(reg.value("HKCU", key, "DisplayIcon")) or program))
    return games


def steam_root(reg) -> Path | None:
    for hive, path, name in (("HKCU", r"Software\Valve\Steam", "SteamPath"),
                             ("HKLM", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        root = _folder(reg.value(hive, path, name))
        if root is not None:
            return root
    return None


def steam_cover(root: Path, appid: str) -> Path | None:
    cache = root / "appcache" / "librarycache"
    for p in (cache / f"{appid}_library_600x900.jpg", cache / appid / "library_600x900.jpg"):
        if p.is_file():
            return p
    folder = cache / appid
    if folder.is_dir():                       # newer Steam: per-game folder, hashed subfolders
        for pattern in ("**/library_600x900*.jpg", "**/library_capsule*.jpg", "**/header*.jpg"):
            hit = next(iter(sorted(folder.glob(pattern))), None)
            if hit:
                return hit
    header = cache / f"{appid}_header.jpg"
    return header if header.is_file() else None


def steam_logo(root: Path, appid: str) -> Path | None:
    """The game's name as Steam's own library shows it, else its cover."""
    cache = root / "appcache" / "librarycache"
    for p in (cache / f"{appid}_logo.png", cache / appid / "logo.png"):
        if p.is_file():
            return p
    hit = next(iter(sorted((cache / appid).glob("**/logo*.png"))), None)
    return hit or steam_cover(root, appid)


def steam_games(reg, env, find=search) -> list[dict]:
    root = steam_root(reg)
    if root is None:
        return []
    libraries = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        folders = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace"))
        for entry in (folders.get("libraryfolders") or {}).values():
            place = _folder(entry.get("path")) if isinstance(entry, dict) else None
            if place is not None:
                libraries.append(place)
    games, seen = [], set()
    for lib in libraries:
        try:
            lib_key = str(lib.resolve()).lower()
        except OSError:
            continue
        if lib_key in seen:
            continue
        seen.add(lib_key)
        for acf in sorted((lib / "steamapps").glob("appmanifest_*.acf")):
            try:
                state = parse_vdf(acf.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            app = state.get("AppState") or {}
            appid, name = str(app.get("appid", "")), app.get("name")
            if not appid.isdigit() or not name or not app.get("installdir"):
                continue
            try:
                if not int(app.get("StateFlags") or 0) & 4:      # not fully installed
                    continue
            except ValueError:
                continue
            low = name.lower()
            if (appid in STEAM_TOOLS or "redistributable" in low
                    or low.startswith(("proton", "steamworks common", "steam linux runtime",
                                       "steamvr"))):
                continue
            folder = lib / "steamapps" / "common" / app["installdir"]
            exes, program = find(folder)
            games.append(_game(f"steam:{appid}", name, "steam", folder, exes,
                               f"steam://rungameid/{appid}", steam_logo(root, appid) or program))
    return games


def epic_games(reg, env, find=search) -> list[dict]:
    base = Path(env.get("ProgramData") or r"C:\ProgramData")
    folder = base / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    games = []
    for item in sorted(folder.glob("*.item")) if folder.is_dir() else []:
        try:
            data = json.loads(item.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("bIsIncompleteInstall"):
            continue
        cats = data.get("AppCategories") or []
        if isinstance(cats, list) and cats and not {"games", "public"} & set(cats):
            continue
        name, app = data.get("DisplayName"), data.get("AppName")
        ns, item_id = data.get("CatalogNamespace"), data.get("CatalogItemId")
        if not name or not all(isinstance(t, str) and _TOKEN.match(t) for t in (app, ns, item_id)):
            continue
        location, exe = data.get("InstallLocation"), data.get("LaunchExecutable")
        location = location if isinstance(location, str) else ""
        if isinstance(exe, str) and exe.lower().endswith(".exe"):
            exes, program = [Path(exe).name.lower()], _file(Path(location) / exe)
        else:
            exes, program = find(location)
        games.append(_game(f"epic:{app}", name, "epic", location, exes,
                           f"com.epicgames.launcher://apps/{ns}%3A{item_id}%3A{app}"
                           "?action=launch&silent=true", program))
    return games


def gog_games(reg, env, find=search) -> list[dict]:
    base = r"SOFTWARE\WOW6432Node\GOG.com\Games"
    games = []
    for gid in reg.subkeys("HKLM", base):
        key = f"{base}\\{gid}"
        name, exe = reg.value("HKLM", key, "gameName"), reg.value("HKLM", key, "exe")
        folder = reg.value("HKLM", key, "path")
        folder = folder if isinstance(folder, str) else ""
        if not gid.isdigit() or not isinstance(name, str) or not name:
            continue
        has_exe = isinstance(exe, str) and exe.lower().endswith(".exe") and _file(exe) is not None
        exes, program = ([Path(exe).name.lower()], exe) if has_exe else find(folder)
        games.append(_game(f"gog:{gid}", name, "gog", folder, exes,
                           exe if has_exe else f"goggalaxy://openGameView/{gid}",
                           _file(Path(folder) / f"goggame-{gid}.ico") or program))
    return games


def ubisoft_games(reg, env, find=search) -> list[dict]:
    base = r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"
    games = []
    for uid in reg.subkeys("HKLM", base):
        folder = reg.value("HKLM", f"{base}\\{uid}", "InstallDir")
        if not uid.isdigit() or not isinstance(folder, str) or not folder.strip("/\\ "):
            continue
        name = Path(folder.rstrip("/\\")).name
        exes, program = find(folder)
        games.append(_game(f"ubisoft:{uid}", name, "ubisoft", folder, exes,
                           f"uplay://launch/{uid}/0", program))
    return games


class StoreApp(NamedTuple):
    """An app or game from Microsoft's Store."""
    family: str
    link: str                      # opens it, like its entry in the Start menu
    name: str
    folder: Path
    logo: Path | None


def _store_app(package, folder) -> StoreApp | None:
    """What an installed package says about itself. None if there is nothing to start: for an
    add-on, and for what is left of a game that was removed."""
    family = _PACKAGE.fullmatch(package) if isinstance(package, str) else None
    root = _folder(folder.removeprefix("\\\\?\\")) if isinstance(folder, str) else None
    about = _file(root / "AppxManifest.xml") if root else None
    if family is None or about is None:
        return None
    try:
        with open(about, "rb") as f:                  # half of a longer one is no XML
            tags = list(ElementTree.fromstring(f.read(MAX_ABOUT)).iter())
    except (OSError, ElementTree.ParseError):
        return None

    def named(name, where):
        return (e for e in where if e.tag.rsplit("}", 1)[-1] == name)
    for app in named("Application", tags):
        shown = next(named("VisualElements", app), None)
        link = f"shell:AppsFolder\\{family[1]}_{family[2]}!{app.get('Id')}"
        if shown is None or shown.get("AppListEntry") == "none" or not _STORE_LINK.fullmatch(link):
            continue
        name = shown.get("DisplayName") or "ms-resource:"
        if name.startswith("ms-resource:"):           # only says where the name would be
            name = (root.parent if root.name.lower() == "content" else root).name
        return StoreApp(f"{family[1]}_{family[2]}", link, name, root, _store_logo(
            root, shown.get("Square150x150Logo"), shown.get("Square44x44Logo")))
    return None


def _store_logo(root: Path, *names) -> Path | None:
    """The largest of these pictures. "logo.png" stands for every size of it that there is:
    logo.scale-200.png, logo.targetsize-256.png and so on."""
    found = []
    for name in names:
        plain = PureWindowsPath(name or "")
        if plain.suffix and not plain.anchor and ".." not in plain.parts:
            place = root.joinpath(*plain.parts)
            sizes = f"{glob.escape(plain.stem)}.*{glob.escape(plain.suffix)}"
            found += [p for p in (place, *place.parent.glob(sizes))
                      if p.is_file() and not _FOR_LIGHT_OR_CONTRAST.search(p.name)]
    return max(found, key=lambda p: p.stat().st_size, default=None)


def xbox_games(reg, env, find=search) -> list[dict]:
    """Windows keeps the list for the Xbox app. Only the system can write it."""
    games = []
    for group in reg.subkeys("HKLM", _XBOX_GAMES):
        for one in reg.subkeys("HKLM", f"{_XBOX_GAMES}\\{group}"):
            key = f"{_XBOX_GAMES}\\{group}\\{one}"
            app = _store_app(reg.value("HKLM", key, "Package"), reg.value("HKLM", key, "Root"))
            if app is not None:
                exes, program = find(app.folder)
                games.append(_game(f"xbox:{app.family}", app.name, "xbox", app.folder, exes,
                                   app.link, app.logo or program))
    return games


def xbox_app(reg) -> StoreApp | None:
    for package in reg.subkeys("HKCU", _STORE_APPS):
        if package.startswith("Microsoft.GamingApp_"):
            app = _store_app(package, reg.value("HKCU", f"{_STORE_APPS}\\{package}",
                                                "PackageRootFolder"))
            if app is not None:
                return app
    return None


def manual_game(entry: dict) -> dict | None:
    exe = entry.get("exe") if isinstance(entry, dict) else None
    if not isinstance(exe, str) or not exe.lower().endswith(".exe"):
        return None
    name = entry.get("name") if isinstance(entry.get("name"), str) and entry["name"].strip() \
        else Path(exe).stem
    digest = hashlib.sha1(exe.lower().encode("utf-8")).hexdigest()[:10]
    return _game(f"manual:{digest}", name[:80], "manual", Path(exe).parent,
                 [Path(exe).name.lower()], exe, _on_this_pc(exe))


def _found_with(exe: str, games) -> dict | None:
    """The game among these that this program starts, if it is one that a launcher knows."""
    path = Path(exe)
    return next((g for g in games if g["source"] != "manual" and g["folder"]
                 and path.name.lower() in g["exes"] and path.is_relative_to(g["folder"])), None)


SCANNERS = (("riot", riot_games), ("steam", steam_games), ("epic", epic_games),
            ("gog", gog_games), ("ubisoft", ubisoft_games), ("xbox", xbox_games))


# ---- starting a game or a launcher -----------------------------------------------------

class Start(NamedTuple):
    """What Windows is asked to open. Only launch_target and the launchers below make one."""
    target: str                    # a link or a program
    arguments: str = ""
    folder: str | None = None      # where a program starts


def _program(path: Path, arguments: str = "") -> Start:
    return Start(str(path), arguments, str(path.parent))


def launch_target(game: dict, env=None) -> Start:
    """The launch link or program, if it is safe to hand to Windows; else ValueError."""
    target = game.get("launch") if isinstance(game, dict) else None
    if not isinstance(target, str):
        raise ValueError("this game has no launch target")
    if any(rx.fullmatch(target) for rx in (_STEAM_LINK, _EPIC_LINK, _UPLAY_LINK, _GOG_LINK,
                                           _STORE_LINK)):
        return Start(target)
    riot = _RIOT_GAME.fullmatch(target)
    if riot is not None:
        client = riot_client(os.environ if env is None else env)
        if client is None:
            raise ValueError("Riot Client was not found on this PC")
        # exactly what Riot's own shortcut on the desktop does
        return _program(client, f"--launch-product={riot[1]} --launch-patchline={riot[2]}")
    path = Path(target)
    if target.lower().endswith(".exe") and path.is_absolute() and path.is_file():
        return _program(path)
    raise ValueError(f"{game.get('name', 'This game')} cannot be started from LOQsmith")


def _startfile(start: Start) -> None:
    more = {"arguments": start.arguments, "cwd": start.folder}
    os.startfile(start.target, **{k: v for k, v in more.items() if v})   # noqa: S606 - checked


def launch(game: dict, starter=None, env=None) -> None:
    (starter or _startfile)(launch_target(game, env))


def _install_folder(reg, name: str) -> str | None:
    """Where a program is, by its name in Windows' list of installed programs."""
    for hive, base in (("HKLM", _UNINSTALL_32), ("HKLM", _UNINSTALL), ("HKCU", _UNINSTALL)):
        for entry in reg.subkeys(hive, base):
            if reg.value(hive, f"{base}\\{entry}", "DisplayName") == name:
                folder = reg.value(hive, f"{base}\\{entry}", "InstallLocation")
                if isinstance(folder, str) and folder:
                    return folder
    return None


def _opens(folder, *programs) -> tuple[Start, str] | None:
    """How to open the first of these programs that is in the folder, and its logo."""
    path = next(filter(None, (_file(Path(folder) / p) for p in programs)), None) \
        if isinstance(folder, (str, Path)) and str(folder) else None
    return (_program(path), str(path)) if path else None


def _riot_launcher(reg, env):
    client = riot_client(env)
    return _opens(client.parent, client.name) if client else None


def _epic_launcher(reg, env):
    programs = [rf"Launcher\Portal\Binaries\{bits}\EpicGamesLauncher.exe"
                for bits in ("Win64", "Win32")]
    folders = [_install_folder(reg, "Epic Games Launcher")]
    folders += [Path(env[v]) / "Epic Games" for v in ("ProgramFiles(x86)", "ProgramFiles")
                if env.get(v)]
    return next(filter(None, (_opens(f, *programs) for f in folders)), None)


def _gog_launcher(reg, env):
    return _opens(reg.value("HKLM", r"SOFTWARE\WOW6432Node\GOG.com\GalaxyClient\paths",
                            "client"), "GalaxyClient.exe")


def _xbox_launcher(reg, env):
    app = xbox_app(reg)
    return (Start(app.link), str(app.logo) if app.logo else None) if app else None


LAUNCHERS = {
    "riot": ("Riot Client", _riot_launcher),
    "steam": ("Steam", lambda reg, env: _opens(steam_root(reg), "steam.exe")),
    "epic": ("Epic Games", _epic_launcher),
    "gog": ("GOG Galaxy", _gog_launcher),
    "ubisoft": ("Ubisoft Connect", lambda reg, env: _opens(
        _install_folder(reg, "Ubisoft Connect"), "UbisoftConnect.exe")),
    "xbox": ("Xbox", _xbox_launcher)}


def installed_launchers(reg, env) -> list[dict]:
    """The launchers on this PC, with their logos."""
    found = []
    for key, (name, look) in LAUNCHERS.items():
        try:
            opens = look(reg, env)
        except Exception:  # noqa: BLE001 - one broken launcher never hides the rest
            continue
        if opens is not None:
            found.append({"key": key, "name": name, "logo": opens[1]})
    return found


def open_launcher(key: str, starter=None, reg=None, env=None) -> None:
    """Looked up now, because it may be gone since the last look."""
    name, look = LAUNCHERS.get(key, ("This launcher", lambda *_: None))
    opens = look(reg or WinRegistry(), os.environ if env is None else env)
    if opens is None:
        raise ValueError(f"{name} is not installed any more")
    (starter or _startfile)(opens[0])


# ---- the library file -------------------------------------------------------------------

def _list(value) -> list:
    return value if isinstance(value, list) else []


def _choice(value, choices: dict) -> str:
    """One of the choices, or the first one."""
    return value if isinstance(value, str) and value in choices else next(iter(choices))


def _clean_game(g) -> dict | None:
    """A cached game read back from the user's file; anything malformed is dropped."""
    if not isinstance(g, dict):
        return None
    if not all(isinstance(g.get(k), str) and g.get(k) for k in ("key", "name", "source",
                                                                  "launch")):
        return None
    if g["source"] not in SOURCES:
        return None
    exes = [e for e in _list(g.get("exes")) if isinstance(e, str) and e.lower().endswith(".exe")]
    return _game(g["key"][:120], g["name"][:120], g["source"],
                 g.get("folder") if isinstance(g.get("folder"), str) else None, exes[:5],
                 g["launch"][:400], _on_this_pc(g.get("logo")))


class Library:
    """The found games, the ones added by hand, the hidden ones, and how the overlay looks.
    Launchers are not kept in the file: they are looked up anew."""

    def __init__(self, folder: Path | None = None, reg=None, env=None, clock=time.time):
        if folder is None:
            from .automation import user_dir
            folder = user_dir()
        self.path = Path(folder) / LIBRARY_FILE
        self.reg = reg or WinRegistry()
        self.env = env if env is not None else os.environ
        self._clock = clock
        self.manual: list[dict] = []
        self.hidden: set[str] = set()
        self.games: list[dict] = []
        self.launchers: list[dict] = []
        self.overlay_auto = False
        self.overlay_size = _choice(None, OVERLAY_SIZES)
        self.overlay_corner = _choice(None, OVERLAY_CORNERS)
        self.problems: list[str] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        self.manual = [m for m in _list(data.get("manual"))
                       if manual_game(m) is not None][:MAX_MANUAL]
        self.hidden = {h for h in _list(data.get("hidden")) if isinstance(h, str)}
        self.games = [g for g in map(_clean_game, _list(data.get("games"))) if g]
        self.overlay_auto = data.get("overlay_auto") is True
        self.overlay_size = _choice(data.get("overlay_size"), OVERLAY_SIZES)
        self.overlay_corner = _choice(data.get("overlay_corner"), OVERLAY_CORNERS)

    def save(self) -> None:
        from .journal import write_json
        write_json(self.path, {"version": 1, "overlay_auto": self.overlay_auto,
                               "overlay_size": self.overlay_size,
                               "overlay_corner": self.overlay_corner, "manual": self.manual,
                               "hidden": sorted(self.hidden), "games": self.games})

    def scan(self, afresh: bool = True) -> list[dict]:
        """Look for launchers and games. afresh: search the folder of every game. Otherwise
        only those of new games, so that the app can look every few minutes."""
        known = {} if afresh else {g["folder"]: (g["exes"], g["logo"]) for g in self.games}

        def find(folder):
            exes, logo = known.get(str(Path(folder)), ([], None))
            if exes and logo and os.path.isfile(logo) and not self._just_installed(folder):
                return exes, logo
            return search(folder)
        before, found, self.problems = self.games, {}, []
        for source, scanner in SCANNERS:
            try:
                games = scanner(self.reg, self.env, find)
            except Exception as e:  # noqa: BLE001 - one broken launcher never hides the rest
                self.problems.append(f"{SOURCES[source]}: {e}")
                games = [g for g in before if g["source"] == source]
            found.update((g["key"], g) for g in games)
        found.update((g["key"], g) for g in map(manual_game, self.manual)
                     if g and _found_with(g["launch"], list(found.values())) is None)
        self.games = sorted(found.values(), key=lambda g: g["name"].casefold())
        self.launchers = installed_launchers(self.reg, self.env)
        if afresh or self.games != before:
            self.save()
        return self.games

    def _just_installed(self, folder) -> bool:
        try:
            st = os.stat(folder)
        except OSError:
            return True
        return self._clock() - getattr(st, "st_birthtime", st.st_ctime) < NEW_GAME_S

    def add(self, exe: str, name: str | None = None) -> dict:
        """A program picked by the user. If it belongs to a game that was found by itself, that
        game is shown (again), not a second one."""
        path = Path(exe)
        if not exe.lower().endswith(".exe") or not path.is_file():
            raise ValueError("pick a program (.exe) that exists")
        if len(self.manual) >= MAX_MANUAL:
            raise ValueError(f"at most {MAX_MANUAL} games can be added by hand")
        game = _found_with(exe, self.games)
        if game is None:
            entry = {"name": (name or path.stem)[:80], "exe": str(path)}
            game = manual_game(entry)
            if all(manual_game(m)["key"] != game["key"] for m in self.manual):
                self.manual.append(entry)
        self.hidden.discard(game["key"])
        self.games = sorted({**{g["key"]: g for g in self.games}, game["key"]: game}.values(),
                            key=lambda g: g["name"].casefold())
        self.save()
        return game

    def hide(self, key: str) -> None:
        """Leave a found game out. One that was added by hand is taken out for good."""
        kept = [m for m in self.manual if manual_game(m)["key"] != key]
        if len(kept) < len(self.manual):
            self.manual = kept
            self.games = [g for g in self.games if g["key"] != key]
        else:
            self.hidden.add(key)
        self.save()

    def set_overlay_look(self, size: str, corner: str) -> None:
        self.overlay_size = _choice(size, OVERLAY_SIZES)
        self.overlay_corner = _choice(corner, OVERLAY_CORNERS)
        self.save()

    def unhide_all(self) -> None:
        self.hidden.clear()
        self.save()

    def summary(self) -> dict:
        return {"games": [g for g in self.games if g["key"] not in self.hidden],
                "hidden": len(self.hidden & {g["key"] for g in self.games}),
                "launchers": list(self.launchers), "problems": list(self.problems),
                "overlay_auto": self.overlay_auto, "overlay_size": self.overlay_size,
                "overlay_corner": self.overlay_corner}
