import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import launcher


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

    def test_storage_dirs_are_portable_beside_a_writable_folder(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ):
            data_dir, documents_dir = launcher.storage_dirs(Path(directory))

            self.assertEqual(data_dir, Path(directory) / "data")
            self.assertEqual(documents_dir, Path(directory) / "documents")

    def test_storage_dirs_use_user_folders_for_macos_bundle(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch("platformdirs.user_data_dir", return_value="/users/me/appdata"), patch(
            "platformdirs.user_documents_dir", return_value="/users/me/docs"
        ):
            data_dir, documents_dir = launcher.storage_dirs(
                Path(directory) / "LocalRAG.app"
            )

            self.assertEqual(data_dir, Path("/users/me/appdata"))
            self.assertEqual(documents_dir, Path("/users/me/docs") / "LocalRAG")

    def test_storage_dirs_fall_back_when_folder_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {}, clear=True
        ), patch.object(launcher, "is_writable", return_value=False), patch(
            "platformdirs.user_data_dir", return_value="/users/me/appdata"
        ), patch("platformdirs.user_documents_dir", return_value="/users/me/docs"):
            data_dir, _ = launcher.storage_dirs(Path(directory))

            self.assertEqual(data_dir, Path("/users/me/appdata"))

    def test_storage_dirs_respect_environment_overrides(self):
        overrides = {
            "LOCAL_RAG_DATA_DIR": "/custom/data",
            "LOCAL_RAG_DOCUMENTS_DIR": "/custom/docs",
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, overrides, clear=True
        ):
            self.assertEqual(
                launcher.storage_dirs(Path(directory)),
                (Path("/custom/data"), Path("/custom/docs")),
            )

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


if __name__ == "__main__":
    unittest.main()