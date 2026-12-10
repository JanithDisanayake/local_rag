# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import build

IDENTITY = "Developer ID Application: Example (TEAM123456)"


class PyInstallerCommandTests(unittest.TestCase):
    def test_macos_build_is_ad_hoc_signed_without_identity(self):
        command = build.pyinstaller_command("Darwin")
        self.assertNotIn("--codesign-identity", command)
        self.assertIn("--osx-bundle-identifier", command)

    def test_macos_build_signs_with_identity_and_entitlements(self):
        command = build.pyinstaller_command("Darwin", IDENTITY)
        self.assertEqual(
            command[command.index("--codesign-identity") + 1], IDENTITY
        )
        entitlements = Path(command[command.index("--osx-entitlements-file") + 1])
        self.assertTrue(entitlements.is_file())

    def test_identity_is_ignored_off_macos(self):
        command = build.pyinstaller_command("Windows", IDENTITY)
        self.assertNotIn("--codesign-identity", command)
        self.assertNotIn("--osx-bundle-identifier", command)

    def test_bundles_the_new_interface_server(self):
        command = build.pyinstaller_command("Linux")
        for module in ("interface.server", "interface.api", "uvicorn"):
            self.assertIn(module, command)

    def test_bundles_the_built_page_once_there_is_one(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            build, "WEB_DIST", Path(directory)
        ):
            added = f"{directory}{os.pathsep}web/dist"
            self.assertNotIn(added, build.pyinstaller_command("Linux"))
            (Path(directory) / "index.html").touch()
            self.assertIn(added, build.pyinstaller_command("Linux"))


class NotaryCredentialsTests(unittest.TestCase):
    def test_none_when_not_configured(self):
        self.assertIsNone(build.notary_credentials({}))

    def test_all_three_values_become_notarytool_arguments(self):
        environ = {
            "APPLE_API_KEY_PATH": "/tmp/key.p8",
            "APPLE_API_KEY_ID": "ABC123",
            "APPLE_API_ISSUER_ID": "issuer-uuid",
        }
        self.assertEqual(
            build.notary_credentials(environ),
            ["--key", "/tmp/key.p8", "--key-id", "ABC123", "--issuer", "issuer-uuid"],
        )

    def test_partial_configuration_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "APPLE_API_ISSUER_ID"):
            build.notary_credentials(
                {"APPLE_API_KEY_PATH": "/tmp/key.p8", "APPLE_API_KEY_ID": "ABC123"}
            )


class NotarizeTests(unittest.TestCase):
    def run_notarize(self, status):
        calls = []

        def fake_run(args, **kwargs):
            calls.append(args)
            stdout = json.dumps({"id": "sub-1", "status": status})
            return subprocess.CompletedProcess(args, 0, stdout=stdout)

        with patch.object(build.subprocess, "run", side_effect=fake_run), patch.object(
            build.Path, "unlink"
        ):
            build.notarize(Path("LocalRAG.zip"), Path("LocalRAG.app"), ["--key", "k"])
        return calls

    def test_accepted_app_is_stapled(self):
        calls = self.run_notarize("Accepted")
        self.assertEqual(calls[-1], ["xcrun", "stapler", "staple", "LocalRAG.app"])

    def test_rejected_app_fails_and_fetches_the_log(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid"):
            self.run_notarize("Invalid")


if __name__ == "__main__":
    unittest.main()
