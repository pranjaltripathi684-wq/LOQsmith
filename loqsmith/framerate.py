# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Frame rate of the program in front, measured by Intel's PresentMon.

Windows reports every frame a program presents through its event tracing (ETW), which only
administrators may listen to. The service therefore runs PresentMon (Intel, MIT licence),
reads the frame times it prints and keeps the last 20 seconds for each program. Nothing is
injected into the game, so there is nothing for an anti-cheat to object to.

Why running a third-party program as SYSTEM is safe here:
  * one pinned release: its SHA-256 is checked before every start, and so is that only
    administrators can change the file or its folder
  * the command line is fixed below; nothing a client sends is ever part of it. A client
    only says which program's result it wants to see
  * its output is treated as untrusted text: bounded lines, checked numbers, bounded memory
  * it runs only while someone asks, inside a job object that ends it with the service

Service-side code: standard library only. scripts/install_service.ps1 reads URL and SHA256
from this module, so they are written down in one place.
"""
import collections
import hashlib
import math
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import integrity

VERSION = "2.6.1"
URL = ("https://github.com/GameTechDev/PresentMon/releases/download/v2.6.1/"
       "PresentMon-2.6.1-x64.exe")
SIZE = 980_320
SHA256 = "809c339627136cb618b1c702a330045614d90bed42a9a4c74f0d817d8142845a"

SESSION = "LOQsmith_FPS"
# --no_track_display is left out on purpose: PresentMon sees Vulkan and OpenGL games only
# through the display tracking it would switch off.
ARGS = ("--output_stdout", "--session_name", SESSION, "--stop_existing_session",
        "--no_track_gpu", "--no_track_input", "--exclude", "dwm.exe")
# C:\Program Files\LOQsmith\tools\PresentMon.exe for the installed service
EXE = Path(__file__).resolve().parent.parent / "tools" / "PresentMon.exe"

IDLE_STOP_S = 30.0        # stop this long after the last request. While a game uses the whole
                          # processor, the app has needed up to 26 s for one round
RETRY_S = 30.0            # after a failure, wait this long before trying again
STARTING_S = 5.0          # how long "starting" is a fair answer
CLEANUP_PAUSES_S = (0.5, 2.0, 5.0)     # its session could not be ended: try again after these
STALE_S = 3.0             # no frame for this long: the program is not drawing
FPS_WINDOW_MS = 1000.0
LOW_WINDOW_MS = 20_000.0
LOW_MIN_FRAMES = 100      # fewer frames have no meaningful slowest 1%
GRAPH_WINDOW_MS, GRAPH_POINTS = 10_000.0, 100
MAX_FRAMES = 20_000       # per swap chain: 20 s at 1000 FPS
MAX_CHAINS = 256
MAX_LINE = 4096
COLUMNS = ("ProcessID", "SwapChainAddress", "PresentRuntime", "MsBetweenPresents")


# ---- reading PresentMon's output ---------------------------------------------------------

class CsvReader:
    """Turns PresentMon's lines into (application, pid, swap chain, runtime, ms)."""

    def __init__(self):
        self.header: list[str] | None = None
        self.message = ""            # what it printed besides frames (see _note)

    def _note(self, line: str) -> None:
        """Keep the first error; a warning (e.g. "an old session was replaced") only
        until there is one."""
        if not self.message.startswith("error"):
            self.message = _printable(line)

    def feed(self, raw: bytes):
        line = raw.decode("latin-1").strip("\r\n")
        if not line:
            return None
        if self.header is None:
            names = line.split(",")
            if names[0] == "Application":
                missing = [c for c in COLUMNS if c not in names]
                if missing:
                    raise ValueError(f"PresentMon's output has no {', '.join(missing)} column")
                self.header = names
            else:
                self._note(line)
            return None
        parts = line.split(",")
        # Application is the first column, unquoted, and may contain commas itself
        extra = len(parts) - len(self.header)
        if extra < 0:
            self._note(line)
            return None
        row = dict(zip(self.header[1:], parts[extra + 1:]))
        try:
            pid, ms = int(row["ProcessID"]), float(row["MsBetweenPresents"])
        except ValueError:           # "NA", or a message in between
            return None
        if not math.isfinite(ms) or ms <= 0:
            return None              # a chain's first frame has nothing to compare with
        return (",".join(parts[:extra + 1])[:260], pid, row["SwapChainAddress"][:32],
                row["PresentRuntime"][:32], ms)


def _printable(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)[:200].strip()


# ---- numbers -----------------------------------------------------------------------------

class Chain:
    """Frame times of one swap chain (one window's stream of frames), last 20 s."""

    def __init__(self, app: str, pid: int, runtime: str):
        self.app, self.pid, self.runtime = app, pid, runtime
        self.frames: collections.deque = collections.deque()
        self.total = 0.0
        self.seen = 0.0

    def add(self, ms: float, now: float) -> None:
        self.seen = now
        if ms > STALE_S * 1000:      # a pause (loading, minimised), not a slow frame
            self.frames.clear()
            self.total = 0.0
            return
        self.frames.append(ms)
        self.total += ms
        while (len(self.frames) > MAX_FRAMES
               or self.total - self.frames[0] >= LOW_WINDOW_MS):
            self.total -= self.frames.popleft()


def fps_of(frames, window_ms: float = FPS_WINDOW_MS) -> float | None:
    """Average over the last second *of frame time*. PresentMon's rows arrive in bursts,
    so counting what arrived in the last second would jump up and down."""
    n, total = 0, 0.0
    for ms in reversed(frames):
        n, total = n + 1, total + ms
        if total >= window_ms:
            break
    return n * 1000.0 / total if total else None


def low1_of(frames) -> float | None:
    """1% low: 1000 / the 99th-percentile frame time (nearest rank)."""
    if len(frames) < LOW_MIN_FRAMES:
        return None
    ordered = sorted(frames)
    return 1000.0 / ordered[math.ceil(0.99 * len(ordered)) - 1]


def graph_of(frames) -> list[float]:
    """Slowest frame time in each tenth of a second, oldest first. Taking the slowest
    keeps a single stutter visible, which an average would hide."""
    step = GRAPH_WINDOW_MS / GRAPH_POINTS
    out: list[float] = []
    at = 0.0                         # how long ago (in frame time) this frame ended
    for ms in reversed(frames):
        if at >= GRAPH_WINDOW_MS:
            break
        last = min(int((at + ms) / step), GRAPH_POINTS - 1)
        while len(out) <= last:
            out.append(0.0)
        for i in range(int(at / step), last + 1):
            out[i] = max(out[i], ms)
        at += ms
    return [round(v, 1) for v in reversed(out)]


# ---- Windows parts -------------------------------------------------------------------------

class Job:  # pragma: no cover - Windows only
    """A job object that ends its processes when its last handle closes, so PresentMon
    never outlives the service, not even if the service is killed."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimits),
                        ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                ctypes.c_void_p, wintypes.DWORD]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        self._error = lambda: ctypes.WinError(ctypes.get_last_error())
        self._handle = k32.CreateJobObjectW(None, None)
        if not self._handle:
            raise self._error()
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(self._handle, 9,  # JobObjectExtendedLimitInformation
                                           ctypes.byref(limits), ctypes.sizeof(limits)):
            err = self._error()
            self.close()
            raise err

    def assign(self, process_handle: int) -> None:
        if not self._k32.AssignProcessToJobObject(self._handle, process_handle):
            raise self._error()

    def close(self) -> None:
        if self._handle:
            self._k32.CloseHandle(self._handle)
            self._handle = None


class Running:  # pragma: no cover - Windows only
    """PresentMon with its output on a pipe, inside a job object."""

    def __init__(self, exe: Path):
        self._job = Job()
        try:
            self._proc = subprocess.Popen(
                [str(exe), *ARGS], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, cwd=str(exe.parent), close_fds=True,
                creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                self._job.assign(int(self._proc._handle))
            except OSError:
                self._proc.kill()
                raise
        except OSError:
            self._job.close()
            raise

    def lines(self):
        with self._proc.stdout as out:           # closed when it ends or nobody reads on
            while line := out.readline(MAX_LINE):
                yield line

    def end(self) -> int | None:
        """Kill it if it still runs; its exit code."""
        self._proc.kill()
        try:
            return self._proc.wait(5)
        except subprocess.TimeoutExpired:
            return None
        finally:
            self._job.close()


def stop_session(name: str = SESSION) -> bool:
    """End the ETW session that a killed PresentMon leaves running. False: there is none.

    This asks Windows itself. Up to 0.13.1, logman.exe was started for it and given up after
    15 s: on a busy PC that was too short once, and the session ran on for over an hour."""
    if sys.platform != "win32":
        return False
    code = _end_session(name)
    if code in (0, 234):             # ERROR_MORE_DATA: ended, with more to tell than fits
        return True
    if code == 4201:                 # ERROR_WMI_INSTANCE_NOT_FOUND
        return False
    import ctypes
    raise ctypes.WinError(code)


def _end_session(name: str) -> int:  # pragma: no cover - Windows only
    """ControlTrace(EVENT_TRACE_CONTROL_STOP) and the error code it returns."""
    import ctypes
    from ctypes import wintypes

    class Properties(ctypes.Structure):      # EVENT_TRACE_PROPERTIES, then room for two names
        _fields_ = [("Size", wintypes.DWORD), ("_unused", wintypes.DWORD * 25),
                    ("_thread", wintypes.HANDLE), ("LogFileNameOffset", wintypes.DWORD),
                    ("LoggerNameOffset", wintypes.DWORD), ("LoggerName", wintypes.WCHAR * 1024),
                    ("LogFileName", wintypes.WCHAR * 1024)]

    properties = Properties(Size=ctypes.sizeof(Properties),
                            LoggerNameOffset=Properties.LoggerName.offset,
                            LogFileNameOffset=Properties.LogFileName.offset)
    control = ctypes.WinDLL("advapi32").ControlTraceW
    control.argtypes = [ctypes.c_uint64, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG]
    control.restype = wintypes.ULONG
    return control(0, name, ctypes.byref(properties), 1)


# ---- the monitor -----------------------------------------------------------------------------

def problem_with(exe: Path = EXE, auditor=integrity.audit, sha256: str = SHA256):
    """None if PresentMon may be started, else (short reason, full sentence)."""
    again = "Run the LOQsmith installer again to get it back."
    try:
        with open(exe, "rb") as f:
            data = f.read(SIZE + 1)  # never read more than the real file has
    except FileNotFoundError:
        return "not installed", f"PresentMon is not installed. {again}"
    except OSError as e:
        return "not readable", f"PresentMon could not be read: {e}"
    if hashlib.sha256(data).hexdigest() != sha256:
        return "wrong file", ("PresentMon.exe is not the pinned release, so it was not "
                              f"started. {again}")
    found = auditor([exe.parent, exe])
    if found["protected"] is not True:
        return "not protected", ("PresentMon.exe was not started, because someone other than "
                                 f"an administrator could change it. {again}")
    return None


def _thread(target, name: str) -> None:
    threading.Thread(target=target, name=name, daemon=True).start()


class FpsMonitor:
    """Runs PresentMon while someone asks for a frame rate, and answers from its output.

    `_state` is "idle", "running" or "stopping". While it is stopping, requests are
    answered with "starting": a new PresentMon must not start before the old session is
    cleaned up, or the clean-up would end the new session (both have the same name).
    """

    def __init__(self, exe: Path = EXE, check=None, launch=Running, cleanup=stop_session,
                 clock=time.monotonic, spawn=_thread, log=None):
        self.exe = exe
        self._check = check or (lambda: problem_with(self.exe))
        self._launch, self._cleanup = launch, cleanup
        self._clock, self._spawn = clock, spawn
        self._log = log or (lambda msg: None)
        self._lock = threading.RLock()
        self._state = "idle"
        self._proc = None
        self._chains: dict[tuple[int, str], Chain] = {}
        self._asked = self._started = 0.0
        self._failure: tuple[str, str] | None = None
        self._retry_at = 0.0

    # ---- answers ------------------------------------------------------------------

    def ready(self) -> dict:
        """For ping: could a frame rate be measured?"""
        problem = self._check()
        return {"ready": problem is None, "detail": problem[1] if problem
                else f"PresentMon {VERSION} is ready"}

    def query(self, pid: int, exe: str) -> dict:
        """The result for process `pid`, or else for the busiest process of the same
        program (browsers draw in a helper process). Starts PresentMon if needed."""
        with self._lock:
            now = self._asked = self._clock()
            if self._state == "idle":
                self._start(now)
            if self._state == "idle":
                short, detail = self._failure
                return {"status": "off", "reason": short, "detail": detail}
            chain = self._pick(pid, exe.lower(), now)
            if chain is None:
                if self._state == "stopping" or now - self._started < STARTING_S:
                    return {"status": "waiting", "detail": "PresentMon is starting"}
                return {"status": "waiting", "detail": f"{exe} is not drawing any frames"}
            fps, low1 = fps_of(chain.frames), low1_of(chain.frames)
            return {"status": "ok", "fps": round(fps, 1),
                    "low1": None if low1 is None else round(low1, 1),
                    "frames": graph_of(chain.frames), "pid": chain.pid, "exe": chain.app,
                    "runtime": chain.runtime}

    def _pick(self, pid: int, exe: str, now: float) -> Chain | None:
        live = [c for c in self._chains.values() if c.frames and now - c.seen <= STALE_S]
        found = ([c for c in live if c.pid == pid]
                 or [c for c in live if c.app.lower() == exe])
        return max(found, key=lambda c: fps_of(c.frames), default=None)

    # ---- life cycle ------------------------------------------------------------------

    def _start(self, now: float) -> None:
        if self._failure and now < self._retry_at:
            return
        try:
            problem = self._check()
            proc = None if problem else self._launch(self.exe)
        except Exception as e:  # noqa: BLE001 - e.g. blocked by an antivirus
            problem = "could not start", f"PresentMon could not be started: {e}"
        if problem:
            self._fail(problem, now)
            return
        self._failure, self._proc, self._state = None, proc, "running"
        self._started = now
        self._chains.clear()
        self._log("PresentMon started")
        self._spawn(lambda: self._read(proc), "presentmon-reader")
        self._spawn(lambda: self._watch_idle(proc), "presentmon-idle")

    def _fail(self, problem: tuple[str, str], now: float) -> None:
        self._failure, self._retry_at = problem, now + RETRY_S
        self._log(f"FPS counter off: {problem[1]}")

    def _read(self, proc) -> None:
        reader = CsvReader()
        why = None
        try:
            for raw in proc.lines():
                row = reader.feed(raw)
                if row and not self._add(proc, row):
                    return                       # stopped meanwhile
        except Exception as e:  # noqa: BLE001 - never let odd output kill the service
            why = str(e)
        self._stop(proc, why=why or reader.message or "it stopped by itself")

    def _add(self, proc, row) -> bool:
        app, pid, address, runtime, ms = row
        with self._lock:
            if self._proc is not proc:
                return False
            now, key = self._clock(), (pid, address)
            chain = self._chains.get(key)
            if chain is None or chain.app != app:
                if len(self._chains) >= MAX_CHAINS:
                    del self._chains[min(self._chains, key=lambda k: self._chains[k].seen)]
                chain = self._chains[key] = Chain(app, pid, runtime)
            chain.add(ms, now)
            return True

    def _watch_idle(self, proc) -> None:
        while self._proc is proc:
            if not self.stop_if_idle():
                time.sleep(1.0)

    def stop_if_idle(self) -> bool:
        with self._lock:
            proc = self._proc
            idle = proc is not None and self._clock() - self._asked >= IDLE_STOP_S
        if idle:
            self._stop(proc)
        return idle

    def _stop(self, proc, why: str | None = None) -> None:
        """End `proc` and its ETW session. `why`: it failed, rather than being stopped."""
        with self._lock:
            if self._proc is not proc or proc is None:
                return                           # someone else is stopping it already
            self._proc, self._state = None, "stopping"
            self._chains.clear()
        code = None
        try:
            code = proc.end()
        except Exception as e:  # noqa: BLE001
            self._log(f"PresentMon could not be stopped: {e}")
        self._finish_cleanup()
        if why is None:
            self._log("PresentMon stopped (nobody is asking for a frame rate)")
        with self._lock:
            if why is not None:
                self._fail(("PresentMon stopped",
                            f"PresentMon stopped (exit code {code}): {why}"), self._clock())
            self._state = "idle"

    def _finish_cleanup(self) -> None:
        """A session that stays keeps Windows reporting every frame until PresentMon or the
        PC starts again, so don't give up at the first try."""
        for pause in (*CLEANUP_PAUSES_S, None):
            try:
                self._cleanup()
                return
            except Exception as e:  # noqa: BLE001 - a leftover session is untidy, not fatal
                if pause is None:
                    self._log(f"could not end the ETW session {SESSION}: {e}")
                else:
                    time.sleep(pause)

    def clean_leftovers(self) -> None:
        """At service start: end the session a killed service may have left behind."""
        with self._lock:
            if self._state != "idle":
                return
            self._state = "stopping"

        def work():
            self._finish_cleanup()
            with self._lock:
                self._state = "idle"
        self._spawn(work, "presentmon-cleanup")
