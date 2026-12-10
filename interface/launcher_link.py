# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""How the server process asks the window process to choose a folder.

Only the window process can show the native folder picker, and only it can
restart the server on another folder. The page may be in a browser, so it asks
the server, and the server asks the launcher over this link: a connection on
127.0.0.1 that both ends must prove they hold the launch token for.

The launcher calls ``listen`` and passes the port to the server in
``PORT_ENV``. Without a window (``--browser``) there is no link.
"""

import json
import sys
import threading
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener

TOKEN_ENV = "LOCALRAG_API_TOKEN"
PORT_ENV = "LOCALRAG_LAUNCHER_PORT"
CHOOSE_FOLDER = b"choose-folder"
MAX_MESSAGE = 64 * 1024


def listen(token, on_choose_folder):
    """Answer requests on a background thread; returns the port to connect to.

    ``on_choose_folder(reply)`` must call ``reply(path_or_None)`` once. It can
    go on working (restarting the server) after that.
    """
    listener = Listener(("127.0.0.1", 0), authkey=token.encode())

    def serve():
        while True:
            try:
                with listener.accept() as connection:
                    if connection.recv_bytes(MAX_MESSAGE) != CHOOSE_FOLDER:
                        continue
                    on_choose_folder(lambda path: connection.send_bytes(
                        json.dumps({"path": str(path) if path else None}).encode()
                    ))
            except (AuthenticationError, EOFError, OSError):
                continue  # not our server, or it went away; keep answering
            except Exception as error:  # the picker failed; the next try may not
                print(f"Could not choose a folder: {error}", file=sys.stderr)

    threading.Thread(target=serve, daemon=True).start()
    return listener.address[1]


def choose_folder(port, token):
    """Ask the launcher for a folder. Returns its path, or None if cancelled."""
    with Client(("127.0.0.1", port), authkey=token.encode()) as connection:
        connection.send_bytes(CHOOSE_FOLDER)
        return json.loads(connection.recv_bytes(MAX_MESSAGE))["path"]
