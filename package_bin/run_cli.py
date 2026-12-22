# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The loqsmith command in a LOQsmith package (see loqsmith.cmd and run_app.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from loqsmith.cli import main  # noqa: E402

main()
