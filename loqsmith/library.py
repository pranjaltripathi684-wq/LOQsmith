# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Game library: installed games from Steam, Epic Games, GOG and Ubisoft Connect, plus
games you add yourself.

Everything here is read-only and runs as the user. It reads the launchers' own files and
registry entries (none of which need admin) and never changes them. Starting a game goes
through its launcher, the same way a desktop shortcut does, and only for launch targets
that pass a strict check: a launcher link with a numeric or plain ID, or a program file
that exists.

Each game also gets a best guess at the program names it runs as, so a game profile (an
automation rule) can be made in one click. The guess comes from the launcher when it says
(Epic, GOG) or from the largest programs in the game folder otherwise, and can be edited.
"""
import datetime
import hashlib
import json
import os
import re
from pathlib import Path

SOURCES = {"steam": "Steam", "epic": "Epic Games", "gog": "GOG",
           "ubisoft": "Ubisoft Connect", "manual": "Added by you"}
LIBRARY_FILE = "library.json"
MAX_MANUAL = 200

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
_TOKEN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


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


def guess_exes(folder, limit: int = 2) -> list[str]:
    """Most likely program names of a game: the largest .exe files in its folder that are
    not installers, crash reporters, anti-cheat or the like."""
    if not folder:
        return []
    root = Path(folder)
    if not root.is_dir():
        return []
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
                found.append((size, name.lower()))
        if seen > _WALK_FILES:
            break
    names: list[str] = []
    for _, name in sorted(found, reverse=True):
        if name not in names:
            names.append(name)
    return names[:limit]


def _game(key, name, source, folder, exes, launch, cover=None) -> dict:
    return {"key": key, "name": str(name).strip(), "source": source,
            "folder": str(folder) if folder else None, "exes": list(exes),
            "launch": launch, "cover": str(cover) if cover else None}


# ---- launchers ----------------------------------------------------------------------------

def steam_root(reg) -> Path | None:
    for hive, path, name in (("HKCU", r"Software\Valve\Steam", "SteamPath"),
                             ("HKLM", r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        value = reg.value(hive, path, name)
        if isinstance(value, str) and value and Path(value).is_dir():
            return Path(value)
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


def steam_games(reg, env) -> list[dict]:
    root = steam_root(reg)
    if root is None:
        return []
    libraries = [root]
    vdf = root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        folders = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace"))
        for entry in (folders.get("libraryfolders") or {}).values():
            if isinstance(entry, dict) and entry.get("path"):
                libraries.append(Path(entry["path"]))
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
            games.append(_game(f"steam:{appid}", name, "steam", folder, guess_exes(folder),
                               f"steam://rungameid/{appid}", steam_cover(root, appid)))
    return games


def epic_games(reg, env) -> list[dict]:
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
        exes = [Path(exe).name.lower()] if isinstance(exe, str) and exe.lower().endswith(".exe") \
            else guess_exes(location)
        games.append(_game(f"epic:{app}", name, "epic", location, exes,
                           f"com.epicgames.launcher://apps/{ns}%3A{item_id}%3A{app}"
                           "?action=launch&silent=true"))
    return games


def gog_games(reg, env) -> list[dict]:
    base = r"SOFTWARE\WOW6432Node\GOG.com\Games"
    games = []
    for gid in reg.subkeys("HKLM", base):
        key = f"{base}\\{gid}"
        name, exe = reg.value("HKLM", key, "gameName"), reg.value("HKLM", key, "exe")
        folder = reg.value("HKLM", key, "path")
        if not gid.isdigit() or not isinstance(name, str) or not name:
            continue
        has_exe = isinstance(exe, str) and exe.lower().endswith(".exe") and Path(exe).is_file()
        games.append(_game(f"gog:{gid}", name, "gog", folder,
                           [Path(exe).name.lower()] if has_exe else guess_exes(folder),
                           exe if has_exe else f"goggalaxy://openGameView/{gid}"))
    return games


def ubisoft_games(reg, env) -> list[dict]:
    base = r"SOFTWARE\WOW6432Node\Ubisoft\Launcher\Installs"
    games = []
    for uid in reg.subkeys("HKLM", base):
        folder = reg.value("HKLM", f"{base}\\{uid}", "InstallDir")
        if not uid.isdigit() or not isinstance(folder, str) or not folder.strip("/\\ "):
            continue
        name = Path(folder.rstrip("/\\")).name
        games.append(_game(f"ubisoft:{uid}", name, "ubisoft", folder, guess_exes(folder),
                           f"uplay://launch/{uid}/0"))
    return games


def manual_game(entry: dict) -> dict | None:
    exe = entry.get("exe") if isinstance(entry, dict) else None
    if not isinstance(exe, str) or not exe.lower().endswith(".exe"):
        return None
    name = entry.get("name") if isinstance(entry.get("name"), str) and entry["name"].strip() \
        else Path(exe).stem
    digest = hashlib.sha1(exe.lower().encode("utf-8")).hexdigest()[:10]
    return _game(f"manual:{digest}", name[:80], "manual", Path(exe).parent,
                 [Path(exe).name.lower()], exe)


SCANNERS = (("Steam", steam_games), ("Epic Games", epic_games), ("GOG", gog_games),
            ("Ubisoft Connect", ubisoft_games))


# ---- starting a game ------------------------------------------------------------------

def launch_target(game: dict) -> str:
    """The launch link or program, if it is safe to hand to Windows; else ValueError."""
    target = game.get("launch") if isinstance(game, dict) else None
    if not isinstance(target, str):
        raise ValueError("this game has no launch target")
    if any(rx.match(target) for rx in (_STEAM_LINK, _EPIC_LINK, _UPLAY_LINK, _GOG_LINK)):
        return target
    path = Path(target)
    if target.lower().endswith(".exe") and path.is_absolute() and path.is_file():
        return str(path)
    raise ValueError(f"{game.get('name', 'This game')} cannot be started from LOQsmith")


def _startfile(target: str, cwd: str | None = None) -> None:
    if cwd:
        os.startfile(target, cwd=cwd)          # noqa: S606 - checked by launch_target
    else:
        os.startfile(target)                   # noqa: S606


def launch(game: dict, starter=None) -> str:
    target = launch_target(game)
    is_program = target.lower().endswith(".exe")
    (starter or _startfile)(target, cwd=str(Path(target).parent) if is_program else None)
    return target


# ---- the library file -------------------------------------------------------------------

def _clean_game(g) -> dict | None:
    """A cached game read back from the user's file; anything malformed is dropped."""
    if not isinstance(g, dict):
        return None
    if not all(isinstance(g.get(k), str) and g.get(k) for k in ("key", "name", "source",
                                                                  "launch")):
        return None
    if g["source"] not in SOURCES:
        return None
    exes = [e for e in g.get("exes") or [] if isinstance(e, str) and e.lower().endswith(".exe")]
    return _game(g["key"][:120], g["name"][:120], g["source"],
                 g.get("folder") if isinstance(g.get("folder"), str) else None, exes[:5],
                 g["launch"][:400], g.get("cover") if isinstance(g.get("cover"), str) else None)


class Library:
    def __init__(self, folder: Path | None = None, reg=None, env=None):
        if folder is None:
            from .automation import user_dir
            folder = user_dir()
        self.path = Path(folder) / LIBRARY_FILE
        self.reg = reg or WinRegistry()
        self.env = env if env is not None else os.environ
        self.manual: list[dict] = []
        self.hidden: set[str] = set()
        self.games: list[dict] = []
        self.scanned: str | None = None
        self.overlay_auto = False
        self.problems: list[str] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        self.manual = [m for m in data.get("manual") or []
                       if manual_game(m) is not None][:MAX_MANUAL]
        self.hidden = {h for h in data.get("hidden") or [] if isinstance(h, str)}
        self.games = [g for g in map(_clean_game, data.get("games") or []) if g]
        self.scanned = data.get("scanned") if isinstance(data.get("scanned"), str) else None
        self.overlay_auto = data.get("overlay_auto") is True

    def save(self) -> None:
        from .automation import _write_json
        _write_json(self.path, {"version": 1, "scanned": self.scanned,
                                "overlay_auto": self.overlay_auto, "manual": self.manual,
                                "hidden": sorted(self.hidden), "games": self.games})

    def scan(self) -> list[dict]:
        games, self.problems = [], []
        for label, scanner in SCANNERS:
            try:
                games += scanner(self.reg, self.env)
            except Exception as e:  # noqa: BLE001 - one broken launcher never hides the rest
                self.problems.append(f"{label}: {e}")
        games += [g for g in map(manual_game, self.manual) if g]
        unique = {g["key"]: g for g in games}
        self.games = sorted(unique.values(), key=lambda g: g["name"].casefold())
        self.scanned = datetime.datetime.now().isoformat(timespec="seconds")
        self.save()
        return self.games

    def add(self, exe: str, name: str | None = None) -> dict:
        path = Path(exe)
        if not exe.lower().endswith(".exe") or not path.is_file():
            raise ValueError("pick a program (.exe) that exists")
        if len(self.manual) >= MAX_MANUAL:
            raise ValueError(f"at most {MAX_MANUAL} games can be added by hand")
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
        self.hidden.add(key)
        self.manual = [m for m in self.manual if manual_game(m)["key"] != key]
        self.save()

    def unhide_all(self) -> None:
        self.hidden.clear()
        self.save()

    def summary(self) -> dict:
        return {"games": [g for g in self.games if g["key"] not in self.hidden],
                "hidden": len(self.hidden & {g["key"] for g in self.games}),
                "scanned": self.scanned, "problems": list(self.problems),
                "overlay_auto": self.overlay_auto}
