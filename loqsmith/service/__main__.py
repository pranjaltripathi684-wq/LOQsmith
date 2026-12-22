# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""LOQsmith service: the only part of LOQsmith that runs with admin rights.

Started at boot as SYSTEM by the scheduled task that the installer creates. It owns the
firmware connection, answers the app over a named pipe, and runs the Custom-mode
thermal watchdog continuously, whether or not any app is open.

    python -m loqsmith.service            (normally started by the scheduled task)
"""
import logging
import os
import sys
import threading
import time
from pathlib import Path

STATE_DIR = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "LOQsmith"

WATCHDOG_INTERVAL_S = 2.0


def _setup_logging() -> logging.Logger:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=STATE_DIR / "service.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    return logging.getLogger("loqsmith.service")


def _watchdog_loop(hw, log) -> None:
    from .. import journal
    error = None
    while True:
        try:
            with journal.attributed("LOQsmith service watchdog"):
                msg = hw.watchdog_tick()
            if error is not None:
                error = None
                log.info("the watchdog works again")
            if msg:
                log.warning("watchdog reverted Custom mode: %s", msg)
        except Exception as e:  # noqa: BLE001 - the watchdog must keep running
            # On a PC without Lenovo's firmware every round fails: log it once, not every 2 s.
            if str(e) != error:
                error = str(e)
                log.error("watchdog error: %s", error)
        time.sleep(WATCHDOG_INTERVAL_S)


def build(log, hardware_factory=None, runtime=None, frames=None):
    """Wire the service: Hardware on one dedicated firmware thread, plus the dispatcher.
    All firmware (COM/WMI) access happens on that thread; the pipe thread and the
    watchdog thread only hand work to it. See comthread.py for why."""
    from .. import __version__
    from ..comthread import ThreadConfined
    from ..ops import Hardware
    from .protocol import Dispatcher
    hw = ThreadConfined((hardware_factory or Hardware)())
    return hw, Dispatcher(hw, __version__, log=log.warning, runtime=runtime, frames=frames)


def _report_runtime(log, runtime: dict) -> None:
    where = f"Python {runtime['python']} at {runtime['path']}"
    if runtime["protected"]:
        log.info("%s: only administrators can change the service's code or Python", where)
    elif runtime["protected"] is False:
        for path, who in runtime["weak"].items():
            log.warning("%s: %s can be changed by %s, who could then run code as SYSTEM. "
                        "Run the LOQsmith installer again.", where, path, ", ".join(who))
    else:
        log.warning("%s: could not check who can change the service's files: %s",
                    where, runtime["error"])


def main() -> int:
    # Before any loqsmith module that reads it is imported (run_service.py imports only
    # this module first): the service keeps its journal/snapshot in ProgramData.
    os.environ["LOQSMITH_STATE_DIR"] = str(STATE_DIR)
    log = _setup_logging()
    if sys.platform != "win32":
        print("The LOQsmith service runs on Windows only.", file=sys.stderr)
        return 1
    from .. import __version__, framerate, integrity, safety
    from .pipe import PipeServer

    if not safety.is_admin():
        log.error("refusing to start: the service must run as SYSTEM or Administrator")
        return 1
    # Warn (in the log and in ping) rather than refuse to start: without the service
    # there is no thermal watchdog either. The installer shows the result in colour.
    state_files = [STATE_DIR / f for f in ("snapshot.json", "fan_format.json", "journal.jsonl",
                                           "vantage_paused.json")]
    tools = [framerate.EXE.parent, framerate.EXE]
    runtime = integrity.check_runtime(
        extra=[STATE_DIR, *[f for f in state_files + tools if f.exists()]])
    _report_runtime(log, runtime)
    frames = framerate.FpsMonitor(log=log.info)
    frames.clean_leftovers()
    hw, dispatcher = build(log, runtime=runtime, frames=frames)
    threading.Thread(target=_watchdog_loop, args=(hw, log), daemon=True,
                     name="watchdog").start()
    log.info("LOQsmith service %s starting (state: %s)", __version__, STATE_DIR)
    try:
        PipeServer(dispatcher.handle, log=log.info).serve_forever()
    except Exception as e:  # noqa: BLE001
        log.exception("service stopped: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
