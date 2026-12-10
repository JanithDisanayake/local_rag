# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""Open files and folders with the computer's own apps."""

import os
import subprocess
import sys


def open_path(path):
    """Open a file in its default app, or a folder in the file manager."""
    path = str(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - a path the app itself resolved
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal_path(path):
    """Show a file in Finder or Explorer; on Linux, open its folder."""
    path = str(path)
    if sys.platform == "win32":
        # Explorer wants the quotes around the path only, so no argument list.
        subprocess.Popen(f'explorer /select,"{path}"')
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
