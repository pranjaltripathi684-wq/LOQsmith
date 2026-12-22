# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Started by the setup program to install, update or remove this version of LOQsmith:
runtime\\python.exe -I -B run_setup.py install|uninstall|selftest  (see loqsmith/installer.py)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from loqsmith.installer import main  # noqa: E402

sys.exit(main())
