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

With ``LOCALRAG_UI=web`` the server process runs Local RAG's own interface
(``interface/server.py``) instead of Streamlit; everything else is the same.
"""

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from interface import launcher_link, native

APP_NAME = "LocalRAG"
WINDOW_TITLE = "Local RAG"
SERVER_FLAG = "--server"
STARTUP_TIMEOUT_SECONDS = 180  # first start of a fresh bundle can be slow
UI_ENV = "LOCALRAG_UI"  # "web" for the new interface, until it replaces Streamlit
STREAMLIT_HEALTH = "/_stcore/health"
WEB_HEALTH = "/api/health"
REPLY_SECONDS = 0.5  # lets the page hear about a new folder before the restart


def uses_web_ui():
    return os.environ.get(UI_ENV, "").strip().lower() == "web"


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


def storage_dirs(app_dir=None, documents_dir=None):
    """Return ``(data_dir, documents_dir)``.

    ``documents_dir`` is the folder chosen in the app (installed mode). By
    default the documents are the folder the app was placed in: the folder holding
    ``LocalRAG/`` (Windows, Linux) or ``LocalRAG.app`` (macOS), or holding the
    source checkout. Each such folder gets its own database in a hidden
    ``.localrag/`` folder inside it, so moving the folder keeps its index. A
    source checkout keeps its database in its own ``data/`` folder instead.
    If the folder isn't writable, the database goes to the user's app-data
    folder, one per indexed folder. ``LOCAL_RAG_DATA_DIR`` and
    ``LOCAL_RAG_DOCUMENTS_DIR`` override either choice.
    """
    app_dir = Path(app_dir or application_dir())
    documents_dir = Path(documents_dir) if documents_dir else app_dir.parent
    if not is_frozen() and documents_dir == app_dir.parent:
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


def install_roots():
    """Folders apps are installed into, rather than placed next to documents."""
    roots = [Path("/Applications")]
    try:
        roots.append(Path.home() / "Applications")
    except RuntimeError:  # no home directory (e.g. HOME/USERPROFILE unset)
        pass
    if sys.platform == "win32":
        for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            if os.environ.get(name):
                roots.append(Path(os.environ[name]))
        if os.environ.get("LOCALAPPDATA"):
            roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    return roots


def is_installed(app_dir):
    """True when the app is installed, not placed inside a documents folder.

    That is the case in Applications (or Program Files), when it runs straight
    from the mounted installer disk image, and when macOS runs a downloaded
    copy from a temporary location (App Translocation). The folder around the
    app then isn't the user's documents, so the user picks one instead.
    """
    if not is_frozen():
        return False
    app_dir = Path(app_dir)
    if is_translocated(app_dir):
        return True
    parent = app_dir.parent
    if any(parent == root for root in install_roots()):
        return True
    # Opened from the read-only .dmg before being dragged anywhere.
    return parent.as_posix().startswith("/Volumes/") and not os.access(parent, os.W_OK)


def user_config_dir():
    import platformdirs

    return Path(
        os.environ.get("LOCAL_RAG_CONFIG_DIR")
        or platformdirs.user_config_dir(APP_NAME, appauthor=False)
    )


def folder_settings_path():
    return user_config_dir() / "folder.json"


def saved_documents_dir():
    """The folder last chosen in the installed app, if it still exists."""
    try:
        data = json.loads(folder_settings_path().read_text(encoding="utf-8"))
        folder = Path(data["documents_dir"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return folder if folder.is_dir() else None


def save_documents_dir(folder):
    path = folder_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"documents_dir": str(folder)}, indent=2), encoding="utf-8"
    )


def initial_documents_dir(app_dir, folder_argument=None):
    """Folder to open at start, or None when the user has to choose one."""
    if folder_argument:
        return Path(folder_argument).expanduser().resolve()
    if os.environ.get("LOCAL_RAG_DOCUMENTS_DIR"):
        return Path(os.environ["LOCAL_RAG_DOCUMENTS_DIR"])
    if is_installed(app_dir):
        return saved_documents_dir()
    return Path(app_dir).parent


def window_title(documents_dir):
    if not documents_dir:
        return WINDOW_TITLE
    name = Path(documents_dir).name or str(documents_dir)
    return f"{WINDOW_TITLE} \u2014 {name}"


def open_folder(path):
    """Open a folder in Finder, Explorer or the Linux file manager."""
    native.open_path(path)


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

    if uses_web_ui():
        from interface import server

        return server.run(port)

    from streamlit.web import bootstrap

    options = streamlit_options(port)
    bootstrap.load_config_options(flag_options=options)
    bootstrap.run(str(app_script_path()), False, [], options)
    return None


def start_server(port, log_path, env=None):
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
        env=env if env is not None else os.environ.copy(),
        creationflags=creationflags,
    )


def wait_until_ready(url, process, timeout=STARTUP_TIMEOUT_SECONDS, health=STREAMLIT_HEALTH):
    """Wait for the server's health check. Returns False if the server died."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"{url}{health}", timeout=2) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


def stop_server(process):
    if process is None or process.poll() is not None:
        return
    try:
        if process.stdin:
            process.stdin.close()
        process.terminate()
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.kill()


class Session:
    """The server for one documents folder; restarted to switch folders.

    The new interface keeps its port and token across a switch, so a browser
    tab that is open on it still works after a reload.
    """

    def __init__(self, app_dir):
        self.app_dir = Path(app_dir)
        self.process = None
        self.url = None
        self.data_dir = None
        self.documents_dir = None
        self.log_path = None
        self.web_ui = uses_web_ui()
        self.token = secrets.token_urlsafe(32) if self.web_ui else None
        self.port = None
        self.link_port = None  # where the server asks for the folder picker

    @property
    def page_url(self):
        """The address to open, in the window or a browser."""
        if self.url and self.token:
            return f"{self.url}/?token={self.token}"
        return self.url

    def wait_until_ready(self):
        health = WEB_HEALTH if self.web_ui else STREAMLIT_HEALTH
        return wait_until_ready(self.url, self.process, health=health)

    def start(self, documents_dir):
        self.stop()
        self.data_dir, self.documents_dir = storage_dirs(self.app_dir, documents_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.documents_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["LOCAL_RAG_APP_DIR"] = str(self.app_dir)
        env["LOCAL_RAG_DATA_DIR"] = str(self.data_dir)
        env["LOCAL_RAG_DOCUMENTS_DIR"] = str(self.documents_dir)
        if self.web_ui:
            env[launcher_link.TOKEN_ENV] = self.token
            if self.link_port:
                env[launcher_link.PORT_ENV] = str(self.link_port)
        if self.port is None or not self.web_ui:
            self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log_path = self.data_dir / "server.log"
        self.process = start_server(self.port, self.log_path, env)

    def stop(self):
        stop_server(self.process)
        self.process = None


# --- Window ------------------------------------------------------------------

PAGE_STYLE = """<style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
font:15px -apple-system,Segoe UI,Roboto,sans-serif;background:#fff;color:#333;
text-align:center;padding:0 2rem;box-sizing:border-box}
@media (prefers-color-scheme:dark){body{background:#0e1117;color:#ddd}}
</style>"""

LOADING_HTML = """<!doctype html><html><head><meta charset="utf-8">""" + PAGE_STYLE + """
</head><body><p>Starting Local RAG&hellip;</p></body></html>"""

CHOOSE_HTML = """<!doctype html><html><head><meta charset="utf-8">""" + PAGE_STYLE + """
</head><body><div><h2>Choose a folder to chat with</h2>
<p>Local RAG indexes the documents in one folder. You can switch later from
the <b>Local RAG &rarr; Choose folder&hellip;</b> menu.</p></div></body></html>"""

NO_FOLDER_HTML = """<!doctype html><html><head><meta charset="utf-8">""" + PAGE_STYLE + """
</head><body><div><h2>No folder chosen</h2>
<p>Use <b>Local RAG &rarr; Choose folder&hellip;</b> to pick the folder with
your documents.</p></div></body></html>"""

ERROR_HTML = """<!doctype html><html><head><meta charset="utf-8"><style>
body{{margin:2rem;font:15px -apple-system,Segoe UI,Roboto,sans-serif}}
code{{word-break:break-all}}</style></head><body>
<h2>Local RAG could not start</h2>
<p>The server stopped before it was ready. Details are in the log file:</p>
<p><code>{log}</code></p></body></html>"""


def ask_for_folder(window, start_dir=None):
    """Show the native folder picker. Returns a Path, or None if cancelled."""
    import webview

    folder_dialog = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
    if folder_dialog is None:
        folder_dialog = webview.FOLDER_DIALOG
    start_dir = Path(start_dir) if start_dir else Path.home() / "Documents"
    if not start_dir.is_dir():
        start_dir = Path.home()
    result = window.create_file_dialog(folder_dialog, directory=str(start_dir))
    if not result:
        return None
    chosen = result if isinstance(result, str) else result[0]
    return Path(chosen)


def run_window(session, documents_dir, remember_choice):
    try:
        import webview
        from webview.menu import Menu, MenuAction
    except ImportError:
        if documents_dir is None:
            print("Choose a folder with --folder PATH.", file=sys.stderr)
            return None
        session.start(documents_dir)
        return run_in_browser(session)

    window = webview.create_window(
        window_title(documents_dir),
        html=LOADING_HTML if documents_dir else CHOOSE_HTML,
        width=1200,
        height=820,
        min_size=(720, 520),
    )
    switching = threading.Lock()

    def open_documents(folder):
        with switching:
            window.load_html(LOADING_HTML)
            session.start(folder)
            window.set_title(window_title(session.documents_dir))
            if session.wait_until_ready():
                window.load_url(session.page_url)
            else:
                window.load_html(ERROR_HTML.format(log=session.log_path))

    def choose_folder():
        folder = ask_for_folder(window, session.documents_dir)
        if folder is None:
            if session.process is None:
                window.load_html(NO_FOLDER_HTML)
            return
        use_folder(folder)

    def use_folder(folder):
        if remember_choice:
            save_documents_dir(folder)
        if folder != session.documents_dir:
            open_documents(folder)

    def choose_folder_for_page(reply):
        window.show()  # the page may be in a browser, in front of the window
        folder = ask_for_folder(window, session.documents_dir)
        reply(folder)
        if folder:
            time.sleep(REPLY_SECONDS)
            use_folder(folder)

    def on_start():
        if session.web_ui:
            session.link_port = launcher_link.listen(session.token, choose_folder_for_page)
        if documents_dir is None:
            choose_folder()
        else:
            open_documents(documents_dir)

    def in_background(action):
        # Menu actions must not block the UI thread while the server starts.
        return lambda: threading.Thread(target=action, daemon=True).start()

    def open_current(attribute):
        def action():
            folder = getattr(session, attribute)
            if folder:
                open_folder(folder)
        return action

    def open_in_browser():
        if session.url:
            webbrowser.open(session.page_url)

    menu = [
        Menu(
            "Local RAG",
            [
                MenuAction("Choose folder…", in_background(choose_folder)),
                MenuAction("Show folder in Finder" if sys.platform == "darwin"
                           else "Open indexed folder", open_current("documents_dir")),
                MenuAction("Open data folder", open_current("data_dir")),
                MenuAction("Open in browser", open_in_browser),
            ],
        )
    ]
    try:
        webview.start(on_start, menu=menu)
    except Exception as error:  # no usable GUI backend (e.g. missing Qt/GTK libs)
        print(f"Native window unavailable ({error}); using the browser.", file=sys.stderr)
        if session.process is None:
            if documents_dir is None:
                print("Choose a folder with --folder PATH.", file=sys.stderr)
                return None
            session.start(documents_dir)
        run_in_browser(session)
    return None


def run_in_browser(session):
    if not session.wait_until_ready():
        print(f"Local RAG could not start. See {session.log_path}", file=sys.stderr)
        return
    print(f"Local RAG is running at {session.page_url} for {session.documents_dir}"
          " - press Ctrl+C to stop.")
    webbrowser.open(session.page_url)
    try:
        session.process.wait()
    except KeyboardInterrupt:
        pass


def folder_argument(argv):
    if "--folder" in argv:
        index = argv.index("--folder")
        if index + 1 < len(argv):
            return argv[index + 1]
    return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [SERVER_FLAG]:
        return run_server(int(argv[1]))

    app_dir = application_dir()
    installed = is_installed(app_dir)
    documents_dir = initial_documents_dir(app_dir, folder_argument(argv))
    session = Session(app_dir)
    try:
        if "--browser" in argv:
            if documents_dir is None:
                print("Choose a folder with --folder PATH.", file=sys.stderr)
                return None
            session.start(documents_dir)
            run_in_browser(session)
        else:
            run_window(session, documents_dir, remember_choice=installed)
    finally:
        session.stop()
    return None


if __name__ == "__main__":
    main()
