# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Entry point copied to C:\\Program Files\\LOQsmith by scripts/install_service.ps1.

Started as `pythonw -I run_service.py`: -I (isolated mode) ignores PYTHON* environment
variables and the user site-packages, and does not add the current directory to the
import path, so only code in this protected folder (and the interpreter's own
packages) is loaded.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from loqsmith.service.__main__ import main  # noqa: E402

sys.exit(main())
