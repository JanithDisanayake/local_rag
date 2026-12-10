# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import launcher
from interface import launcher_link


class LauncherTests(unittest.TestCase):
    def test_application_dir_uses_executable_folder_when_bundled(self):
        executable = "/tmp/local-rag/local-rag"
        with patch.object(sys, "frozen", True, create=True), patch.object(
            sys, "executable", executable
        ):
            self.assertEqual(
                launcher.application_dir(), Path(executable).parent.resolve()
            )

    def test_application_dir_uses_macos_app_bundle_root(self):
        executable = "/tmp/LocalRAG.app/Contents/MacOS/LocalRAG"
        with patch.object(sys, "frozen", True, create=True), patch.object(
            sys, "executable", executable
        ):
            self.assertEqual(
                launcher.application_dir(), Path("/tmp/LocalRAG.app").resolve()
            )

    def test_application_dir_uses_launcher_folder_from_source(self):
        with patch.object(sys, "frozen", False, create=True):
            self.assertEqual(
                launcher.application_dir(), Path(launcher.__file__).parent
            )

    def test_app_script_path_finds_bundled_script(self):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            app_path = app_dir / "app.py"
            app_dir.mkdir(parents=True, exist_ok=True)
            app_path.touch()

            self.assertEqual(launcher.app_script_path(app_dir), app_path)

    def test_app_script_path_finds_macos_bundle_resource(self):
        with tempfile.TemporaryDirectory() as directory:
            contents = Path(directory) / "LocalRAG.app" / "Contents"
            (contents / "Frameworks").mkdir(parents=True)
            (contents / "Resources").mkdir()
            app_path = contents / "Resources" / "app.py"
            app_path.touch()

            self.assertEqual(launcher.app_script_path(contents / "Frameworks"), app_path)

    def test_app_script_path_finds_pyinstaller_internal_script(self):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            internal_dir = app_dir / "_internal"
            internal_dir.mkdir(parents=True)
            app_path = internal_dir / "app.py"
            app_path.touch()

            self.assertEqual(launcher.app_script_path(app_dir), app_path)

    def test_bundled_app_indexes_its_parent_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(sys, "frozen", True, create=True):
            folder = Path(directory)
            data_dir, documents_dir = launcher.storage_dirs(folder / "LocalRAG")

            self.assertEqual(documents_dir, folder)
            self.assertEqual(data_dir, folder / ".localrag")

    def test_macos_bundle_indexes_folder_holding_the_app(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(sys, "frozen", True, create=True):
            folder = Path(directory)
            data_dir, documents_dir = launcher.storage_dirs(folder / "LocalRAG.app")

            self.assertEqual(documents_dir, folder)
            self.assertEqual(data_dir, folder / ".localrag")

    def test_source_checkout_keeps_data_in_its_own_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(sys, "frozen", False, create=True):
            checkout = Path(directory) / ".local_rag"
            data_dir, documents_dir = launcher.storage_dirs(checkout)

            self.assertEqual(documents_dir, Path(directory))
            self.assertEqual(data_dir, checkout / "data")

    def test_read_only_folder_keeps_data_in_user_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(sys, "frozen", True, create=True), patch.object(
            launcher, "is_writable", return_value=False
        ), patch("platformdirs.user_data_dir", return_value="/users/me/appdata"):
            folder = Path(directory) / "Reports"
            data_dir, documents_dir = launcher.storage_dirs(folder / "LocalRAG")

            self.assertEqual(documents_dir, folder)
            self.assertEqual(data_dir.parent, Path("/users/me/appdata"))
            self.assertTrue(data_dir.name.startswith("Reports-"))

    def test_storage_dirs_respect_environment_overrides(self):
        overrides = {
            "LOCAL_RAG_DATA_DIR": "/custom/data",
            "LOCAL_RAG_DOCUMENTS_DIR": "/custom/docs",
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, overrides, clear=True
        ):
            self.assertEqual(
                launcher.storage_dirs(Path(directory) / "LocalRAG"),
                (Path("/custom/data"), Path("/custom/docs")),
            )

    def test_detects_macos_app_translocation(self):
        self.assertTrue(launcher.is_translocated(
            Path("/private/var/folders/x/AppTranslocation/ABC/d/LocalRAG.app")
        ))
        self.assertFalse(launcher.is_translocated(Path("/Users/me/Reports/LocalRAG.app")))

    def test_chosen_folder_keeps_its_data_inside_it(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(sys, "frozen", True, create=True):
            chosen = Path(directory) / "Reports"
            data_dir, documents_dir = launcher.storage_dirs(
                Path("/Applications/LocalRAG.app"), chosen
            )

            self.assertEqual(documents_dir, chosen)
            self.assertEqual(data_dir, chosen / ".localrag")

    def test_app_in_applications_is_installed(self):
        with patch.object(sys, "frozen", True, create=True):
            self.assertTrue(launcher.is_installed(Path("/Applications/LocalRAG.app")))
            self.assertTrue(
                launcher.is_installed(Path.home() / "Applications" / "LocalRAG.app")
            )
            self.assertTrue(launcher.is_installed(
                Path("/private/var/folders/x/AppTranslocation/ABC/d/LocalRAG.app")
            ))

    def test_app_copied_into_a_folder_is_portable(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            sys, "frozen", True, create=True
        ):
            self.assertFalse(launcher.is_installed(Path(directory) / "LocalRAG.app"))

    def test_source_checkout_is_never_installed(self):
        with patch.object(sys, "frozen", False, create=True):
            self.assertFalse(launcher.is_installed(Path("/Applications/LocalRAG.app")))

    def test_installed_app_opens_the_remembered_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"LOCAL_RAG_CONFIG_DIR": directory}, clear=True
        ), patch.object(sys, "frozen", True, create=True):
            app = Path("/Applications/LocalRAG.app")
            self.assertIsNone(launcher.initial_documents_dir(app))

            folder = Path(directory) / "Reports"
            folder.mkdir()
            launcher.save_documents_dir(folder)
            self.assertEqual(launcher.initial_documents_dir(app), folder)

            folder.rmdir()  # a deleted folder asks again
            self.assertIsNone(launcher.initial_documents_dir(app))

    def test_portable_app_opens_its_parent_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(sys, "frozen", True, create=True):
            folder = Path(directory)
            self.assertEqual(
                launcher.initial_documents_dir(folder / "LocalRAG.app"), folder
            )

    def test_folder_argument_wins(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(
                launcher.initial_documents_dir(
                    Path("/Applications/LocalRAG.app"), directory
                ),
                Path(directory).resolve(),
            )

    def test_install_roots_work_without_a_home_directory(self):
        with patch.object(launcher.Path, "home", side_effect=RuntimeError):
            self.assertEqual(launcher.install_roots()[0], Path("/Applications"))

    def test_window_title_names_the_folder(self):
        self.assertEqual(
            launcher.window_title(Path("/Users/me/Reports")), "Local RAG — Reports"
        )
        self.assertEqual(launcher.window_title(None), "Local RAG")

    def test_server_command_reruns_bundled_executable(self):
        with patch.object(sys, "frozen", True, create=True), patch.object(
            sys, "executable", "/apps/LocalRAG"
        ):
            self.assertEqual(
                launcher.server_command(8501), ["/apps/LocalRAG", "--server", "8501"]
            )

    def test_server_command_runs_launcher_script_from_source(self):
        with patch.object(sys, "frozen", False, create=True):
            command = launcher.server_command(8501)

        self.assertEqual(command[0], sys.executable)
        self.assertEqual(Path(command[1]).name, "launcher.py")
        self.assertEqual(command[2:], ["--server", "8501"])


class SessionTests(unittest.TestCase):
    """What the server process is started with, for each interface."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        patcher = patch.object(launcher, "start_server")
        self.start_server = patcher.start()
        self.start_server.return_value.poll.return_value = 0  # nothing to stop
        self.addCleanup(patcher.stop)

    def session(self, **environ):
        patcher = patch.dict(os.environ, environ, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        return launcher.Session(self.root / "app")

    def started_env(self):
        return self.start_server.call_args.args[2]

    def test_streamlit_is_the_default_and_gets_no_token(self):
        session = self.session()
        session.start(self.root / "Reports")

        self.assertFalse(session.web_ui)
        self.assertEqual(session.page_url, session.url)
        self.assertNotIn(launcher_link.TOKEN_ENV, self.started_env())
        with patch.object(launcher, "wait_until_ready") as wait:
            session.wait_until_ready()
        self.assertEqual(wait.call_args.kwargs["health"], "/_stcore/health")

    def test_web_ui_gets_a_new_token_each_launch(self):
        first, second = self.session(LOCALRAG_UI="web"), self.session(LOCALRAG_UI="web")
        first.start(self.root / "Reports")

        self.assertNotEqual(first.token, second.token)
        self.assertEqual(self.started_env()[launcher_link.TOKEN_ENV], first.token)
        self.assertEqual(first.page_url, f"{first.url}/?token={first.token}")
        with patch.object(launcher, "wait_until_ready") as wait:
            first.wait_until_ready()
        self.assertEqual(wait.call_args.kwargs["health"], "/api/health")

    def test_web_ui_keeps_its_address_when_the_folder_changes(self):
        session = self.session(LOCALRAG_UI="web")
        session.start(self.root / "Reports")
        address = session.page_url
        session.start(self.root / "Contracts")

        self.assertEqual(session.page_url, address)
        self.assertEqual(session.documents_dir, self.root / "Contracts")

    def test_browser_mode_opens_the_address_with_the_token(self):
        session = self.session(LOCALRAG_UI="web")
        session.start(self.root / "Reports")
        with patch.object(launcher, "wait_until_ready", return_value=True), patch.object(
            launcher.webbrowser, "open"
        ) as opened, patch("builtins.print"):
            launcher.run_in_browser(session)

        opened.assert_called_once_with(session.page_url)

    def test_server_process_runs_the_chosen_interface(self):
        with patch.dict(os.environ, {"LOCALRAG_UI": "web"}), patch.object(
            launcher.sys, "stdin", None
        ), patch("interface.server.run") as run:
            launcher.run_server(8501)

        run.assert_called_once_with(8501)


class LauncherLinkTests(unittest.TestCase):
    def test_server_gets_the_folder_the_window_chose(self):
        answers = [Path("/docs/Reports"), None]
        port = launcher_link.listen("secret", lambda reply: reply(answers.pop(0)))

        self.assertEqual(
            launcher_link.choose_folder(port, "secret"), str(Path("/docs/Reports"))
        )
        self.assertIsNone(launcher_link.choose_folder(port, "secret"))

    def test_refuses_a_wrong_token_and_keeps_answering(self):
        choose = MagicMock(side_effect=lambda reply: reply(None))
        port = launcher_link.listen("secret", choose)

        with self.assertRaises(launcher_link.AuthenticationError):
            launcher_link.choose_folder(port, "guess")
        choose.assert_not_called()
        self.assertIsNone(launcher_link.choose_folder(port, "secret"))

    def test_a_failing_picker_does_not_stop_the_link(self):
        choose = MagicMock(side_effect=[RuntimeError("no window"), None])
        port = launcher_link.listen("secret", choose)

        with patch("builtins.print"):
            for _ in range(2):
                with self.assertRaises((EOFError, OSError)):
                    launcher_link.choose_folder(port, "secret")
        self.assertEqual(choose.call_count, 2)


if __name__ == "__main__":
    unittest.main()