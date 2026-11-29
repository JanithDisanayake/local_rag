# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""Start Local RAG as a desktop app on Windows, macOS or Linux.

The launcher runs in two roles:

* Window (default): picks where documents and data live, starts the Streamlit
  server as a child process (a second copy of this program started with
  ``--server``), and shows it in a native window via pywebview. If no native
  webview is available it opens the system browser instead.
* Server (``--server PORT``): runs Streamlit. It exits when the window process
  goes away, so closing the window never leaves a server behind.

Streamlit and the native window both need the main thread, which is why they
run in separate processes.
"""

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "LocalRAG"
WINDOW_TITLE = "Local RAG"
SERVER_FLAG = "--server"
STARTUP_TIMEOUT_SECONDS = 180  # first start of a fresh bundle can be slow


# --- Where things live -------------------------------------------------------

def is_frozen():
    return bool(getattr(sys, "frozen", False))


def application_dir():
    """Return the directory that should move with the application."""
    if is_frozen():
        executable_dir = Path(sys.executable).resolve().parent
        if executable_dir.name == "MacOS" and executable_dir.parent.name == "Contents":
            return executable_dir.parent.parent
        return executable_dir
    return Path(__file__).resolve().parent


def is_macos_bundle(app_dir):
    return app_dir.suffix == ".app"


def bundled_resources_dir():
    """Directory holding files bundled with the app (app.py and friends)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def app_script_path(resources_dir=None):
    """Find the Streamlit script shipped with the source or the bundle."""
    resources_dir = Path(resources_dir or bundled_resources_dir())
    candidates = (
        resources_dir / "app.py",
        resources_dir / "_internal" / "app.py",
        resources_dir.parent / "Resources" / "app.py",
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"Application script not found in {resources_dir}")


def is_writable(directory):
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


DATA_FOLDER_NAME = ".localrag"


def is_translocated(app_dir):
    """True when macOS runs a downloaded app from a random read-only copy.

    Gatekeeper does this for a quarantined app opened where it was unzipped;
    the folder around that copy is not the user's folder.
    """
    return "/AppTranslocation/" in Path(app_dir).as_posix()


def storage_dirs(app_dir=None):
    """Return ``(data_dir, documents_dir)``.

    The documents are the folder the app was placed in: the folder holding
    ``LocalRAG/`` (Windows, Linux) or ``LocalRAG.app`` (macOS), or holding the
    source checkout. Each such folder gets its own database in a hidden
    ``.localrag/`` folder inside it, so moving the folder keeps its index. A
    source checkout keeps its database in its own ``data/`` folder instead.
    If the folder isn't writable, the database goes to the user's app-data
    folder, one per indexed folder. ``LOCAL_RAG_DATA_DIR`` and
    ``LOCAL_RAG_DOCUMENTS_DIR`` override either choice.
    """
    app_dir = Path(app_dir or application_dir())
    documents_dir = app_dir.parent
    if not is_frozen():
        data_dir = app_dir / "data"
    else:
        data_dir = documents_dir / DATA_FOLDER_NAME
    if not is_writable(data_dir):
        import hashlib

        import platformdirs

        folder_id = hashlib.sha256(str(documents_dir).encode("utf-8")).hexdigest()[:12]
        data_dir = (
            Path(platformdirs.user_data_dir(APP_NAME, appauthor=False))
            / f"{documents_dir.name or 'root'}-{folder_id}"
        )

    data_dir = Path(os.environ.get("LOCAL_RAG_DATA_DIR") or data_dir)
    documents_dir = Path(os.environ.get("LOCAL_RAG_DOCUMENTS_DIR") or documents_dir)
    return data_dir, documents_dir


def open_folder(path):
    """Open a folder in Finder, Explorer or the Linux file manager."""
    path = str(path)
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - local folder chosen by the app
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# --- Server process ----------------------------------------------------------

def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def server_command(port):
    """Command that starts this program in server mode."""
    if is_frozen():
        return [sys.executable, SERVER_FLAG, str(port)]
    return [sys.executable, str(Path(__file__).resolve()), SERVER_FLAG, str(port)]


def streamlit_options(port):
    return {
        "server.headless": True,
        "server.port": port,
        "server.address": "127.0.0.1",
        "server.fileWatcherType": "none",
        "browser.gatherUsageStats": False,
        "client.toolbarMode": "viewer",  # hides Streamlit's Deploy button
        "global.developmentMode": False,
    }


def exit_when_parent_exits():
    """Stop the server once the window process closes our stdin pipe."""
    def watch():
        try:
            sys.stdin.read()
        finally:
            os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def run_server(port):
    if sys.stdin is not None and not sys.stdin.isatty():
        exit_when_parent_exits()

    from streamlit.web import bootstrap

    options = streamlit_options(port)
    bootstrap.load_config_options(flag_options=options)
    bootstrap.run(str(app_script_path()), False, [], options)


def start_server(port, log_path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "w", encoding="utf-8")  # noqa: SIM115 - lives with the process
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NO_WINDOW
    return subprocess.Popen(
        server_command(port),
        stdin=subprocess.PIPE,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        env=os.environ.copy(),
        creationflags=creationflags,
    )


def wait_until_ready(url, process, timeout=STARTUP_TIMEOUT_SECONDS):
    """Wait for Streamlit's health check. Returns False if the server died."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=2) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


def stop_server(process):
    if process.poll() is not None:
        return
    try:
        if process.stdin:
            process.stdin.close()
        process.terminate()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()


# --- Window ------------------------------------------------------------------

LOADING_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
font:15px -apple-system,Segoe UI,Roboto,sans-serif;background:#fff;color:#333}
@media (prefers-color-scheme:dark){body{background:#0e1117;color:#ddd}}
</style></head><body><p>Starting Local RAG&hellip;</p></body></html>"""

ERROR_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{{margin:2rem;font:15px -apple-system,Segoe UI,Roboto,sans-serif}}
code{{word-break:break-all}}</style></head><body>
<h2>Local RAG could not start</h2>
<p>The server stopped before it was ready. Details are in the log file:</p>
<p><code>{log}</code></p></body></html>"""


TRANSLOCATED_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{margin:2rem;font:15px -apple-system,Segoe UI,Roboto,sans-serif;line-height:1.5}
</style></head><body>
<h2>Move Local RAG into the folder you want to chat with</h2>
<p>Local RAG reads the documents in the folder it is in. macOS is running it
from a temporary read-only copy, so it can't see that folder.</p>
<p>Quit, then in Finder drag <b>LocalRAG.app</b> into your documents folder
and open it from there.</p></body></html>"""


def show_message(html):
    """Show a one-off message window (used before any server starts)."""
    try:
        import webview
    except ImportError:
        print("Move LocalRAG.app into the folder to index and open it from there.",
              file=sys.stderr)
        return
    webview.create_window(WINDOW_TITLE, html=html, width=640, height=360)
    webview.start()


def run_window(url, process, data_dir, documents_dir, log_path):
    try:
        import webview
        from webview.menu import Menu, MenuAction
    except ImportError:
        return run_in_browser(url, process, log_path)

    window = webview.create_window(
        WINDOW_TITLE, html=LOADING_HTML, width=1200, height=820, min_size=(720, 520)
    )

    def show_app():
        if wait_until_ready(url, process):
            window.load_url(url)
        else:
            window.load_html(ERROR_HTML.format(log=log_path))

    menu = [
        Menu(
            "Local RAG",
            [
                MenuAction("Open indexed folder", lambda: open_folder(documents_dir)),
                MenuAction("Open data folder", lambda: open_folder(data_dir)),
                MenuAction("Open in browser", lambda: webbrowser.open(url)),
            ],
        )
    ]
    try:
        webview.start(show_app, menu=menu)
    except Exception as error:  # no usable GUI backend (e.g. missing Qt/GTK libs)
        print(f"Native window unavailable ({error}); using the browser.", file=sys.stderr)
        run_in_browser(url, process, log_path)


def run_in_browser(url, process, log_path):
    if not wait_until_ready(url, process):
        print(f"Local RAG could not start. See {log_path}", file=sys.stderr)
        return
    print(f"Local RAG is running at {url} - press Ctrl+C to stop.")
    webbrowser.open(url)
    try:
        process.wait()
    except KeyboardInterrupt:
        pass


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [SERVER_FLAG]:
        return run_server(int(argv[1]))

    app_dir = application_dir()
    if is_translocated(app_dir):
        return show_message(TRANSLOCATED_HTML)

    data_dir, documents_dir = storage_dirs(app_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    documents_dir.mkdir(parents=True, exist_ok=True)
    os.environ["LOCAL_RAG_APP_DIR"] = str(app_dir)
    os.environ["LOCAL_RAG_DATA_DIR"] = str(data_dir)
    os.environ["LOCAL_RAG_DOCUMENTS_DIR"] = str(documents_dir)

    port = free_port()
    url = f"http://127.0.0.1:{port}"
    log_path = data_dir / "server.log"
    process = start_server(port, log_path)
    try:
        if "--browser" in argv:
            run_in_browser(url, process, log_path)
        else:
            run_window(url, process, data_dir, documents_dir, log_path)
    finally:
        stop_server(process)


if __name__ == "__main__":
    main()
