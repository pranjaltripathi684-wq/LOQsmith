# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Starts the tray app from a LOQsmith package:  runtime\\pythonw.exe -I run_app.py

-I (isolated mode) ignores PYTHON* variables, the user's own packages and the current
folder, so only the package's own files are loaded. This is the only start file that adds
qt\\ (PySide6) to the import path: the service starts through run_service.py and never sees it.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "qt")]

import loqsmith.gui.__main__  # noqa: E402,F401 - runs the app and reports a failed start
