# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Allows `python -m loqsmith.gui` / `pythonw -m loqsmith.gui`.

pythonw has no console, so a failed start would be invisible. Any startup error is
written to %LOCALAPPDATA%\\LOQsmith\\tray.log and shown in a Windows message box.
"""
import datetime
import os
import sys
import traceback
from pathlib import Path

LOG = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "LOQsmith" / "tray.log"


def _report(text: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"\n[{datetime.datetime.now().isoformat(timespec='seconds')}]\n{text}\n")
    except OSError:
        pass
    if sys.stderr is not None:
        print(text, file=sys.stderr)
    if sys.platform == "win32":
        import ctypes
        msg = text if len(text) < 1500 else text[-1500:]
        ctypes.windll.user32.MessageBoxW(None, f"{msg}\n\nLog: {LOG}",
                                         "LOQsmith could not start", 0x10)


try:
    from loqsmith.gui.app import main
except ImportError as e:
    hint = ("PySide6 is not installed. In the LOQsmith folder run:\n"
            "  pip install -r requirements.txt\n\n" if "PySide6" in str(e) else "")
    _report(hint + traceback.format_exc())
    sys.exit(1)

try:
    sys.exit(main())
except SystemExit:
    raise
except Exception:  # noqa: BLE001
    _report(traceback.format_exc())
    sys.exit(1)
