# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (c) 2026 Janith Disanayake and contributors
"""Build a native Local RAG desktop app for the current operating system.

PyInstaller cannot cross-compile, so run this once per OS (the GitHub Actions
workflow does that on Windows, macOS and Linux runners).

Output:
  macOS          dist/LocalRAG.app          -> dist/LocalRAG-macos.dmg (installer)
                                               dist/LocalRAG-macos.zip (portable)
  Windows/Linux  dist/LocalRAG/             -> dist/LocalRAG-<os>.zip

Put the built app inside any folder: it indexes that folder's documents.

macOS signing and notarization (optional, used by the release workflow):
  MACOS_CODESIGN_IDENTITY  "Developer ID Application: ..." certificate in the
                           keychain. Signs every binary with the hardened
                           runtime. Without it the app is only ad-hoc signed
                           and Gatekeeper blocks it after download.
  APPLE_API_KEY_PATH       App Store Connect API key (.p8) used by notarytool;
  APPLE_API_KEY_ID         with all three set, the signed app is notarized
  APPLE_API_ISSUER_ID      and the ticket stapled before the final ZIP.
"""

import json
import os
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP_NAME = "LocalRAG"
MACOS_ENTITLEMENTS = ROOT / "packaging" / "macos" / "entitlements.plist"
WEB_DIST = ROOT / "web" / "dist"  # the new interface's built page (#61)
DMG_VOLUME_NAME = "Local RAG"
NOTARY_ENV = ("APPLE_API_KEY_PATH", "APPLE_API_KEY_ID", "APPLE_API_ISSUER_ID")

# app.py is started by Streamlit at runtime, so PyInstaller can't see its
# imports; list our own modules explicitly.
HIDDEN_IMPORTS = [
    "app",
    "config",
    "providers",
    "chat",
    "graph",
    "indexer",
    "ingest",
    "s3vectors_sync",
    "vectorstore",
    "interface",
    "interface.api",
    "interface.conversations",
    "interface.launcher_link",
    "interface.native",
    "interface.server",
    "python_multipart",  # FastAPI imports it only when a route takes files
]

# Packages that load code or data dynamically (plugins, entry points, static
# web assets) and need everything collected, not just what imports reference.
COLLECT_ALL = [
    "streamlit",
    "uvicorn",
    "chromadb",
    "langchain_chroma",
    "langchain_aws",
    "langgraph",
    "onnxruntime",
    "tokenizers",
    "webview",
    "pptx",
]

# Packages that only need their dist-info metadata (read via importlib.metadata).
COPY_METADATA = ["opentelemetry-sdk", "opentelemetry-api"]


def pyinstaller_command(system, codesign_identity=None):
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name",
        APP_NAME,
        "--add-data",
        f"{ROOT / 'app.py'}{os.pathsep}.",
    ]
    if (WEB_DIST / "index.html").is_file():
        command += ["--add-data", f"{WEB_DIST}{os.pathsep}web/dist"]
    for module in HIDDEN_IMPORTS:
        command += ["--hidden-import", module]
    for package in COLLECT_ALL:
        command += ["--collect-all", package]
    for package in COPY_METADATA:
        command += ["--copy-metadata", package]
    if system == "Darwin":
        command += ["--osx-bundle-identifier", "io.github.janithdisanayake.localrag"]
        if codesign_identity:
            # PyInstaller signs every bundled binary and then the .app with
            # this identity, the hardened runtime and a secure timestamp:
            # all three are required for notarization.
            command += [
                "--codesign-identity",
                codesign_identity,
                "--osx-entitlements-file",
                str(MACOS_ENTITLEMENTS),
            ]
    command.append(str(ROOT / "launcher.py"))
    return command


def zip_folder(source, archive_path):
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in source.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(source.parent))


def ditto_zip(bundle, archive_path):
    # ditto keeps the symlinks and code signature inside the .app intact;
    # a plain zipfile would break them.
    archive_path.unlink(missing_ok=True)
    subprocess.run(
        ["ditto", "-c", "-k", "--keepParent", str(bundle), str(archive_path)],
        check=True,
    )


def notary_credentials(environ=os.environ):
    """Return notarytool's API-key arguments, or None if not configured."""
    values = [environ.get(name, "").strip() for name in NOTARY_ENV]
    if not any(values):
        return None
    if not all(values):
        missing = [name for name, value in zip(NOTARY_ENV, values) if not value]
        raise RuntimeError(f"Notarization needs these too: {', '.join(missing)}")
    key_path, key_id, issuer_id = values
    return ["--key", key_path, "--key-id", key_id, "--issuer", issuer_id]


def notarize(submission_path, staple_path, credentials):
    """Send a signed app (zipped) or disk image to Apple and staple the ticket."""
    result = subprocess.run(
        [
            "xcrun", "notarytool", "submit", str(submission_path), *credentials,
            "--wait", "--output-format", "json",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    submission = json.loads(result.stdout)
    print(f"Notarization {submission.get('id')}: {submission.get('status')}")
    if submission.get("status") != "Accepted":
        # Apple's log lists each file it rejected and why.
        subprocess.run(
            ["xcrun", "notarytool", "log", submission["id"], *credentials],
            check=False,
        )
        raise RuntimeError(f"Apple did not notarize the app: {submission.get('status')}")
    subprocess.run(["xcrun", "stapler", "staple", str(staple_path)], check=True)


def verify_macos_app(bundle, notarized):
    subprocess.run(
        ["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(bundle)],
        check=True,
    )
    if notarized:
        # The same check Gatekeeper runs when a downloaded app is opened.
        subprocess.run(
            ["spctl", "--assess", "--type", "execute", "--verbose=2", str(bundle)],
            check=True,
        )


def build_dmg(bundle, dmg_path, codesign_identity=None):
    """Make the drag-to-Applications installer disk image."""
    staging = bundle.parent / "dmg"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    subprocess.run(["ditto", str(bundle), str(staging / bundle.name)], check=True)
    (staging / "Applications").symlink_to("/Applications")
    dmg_path.unlink(missing_ok=True)
    subprocess.run(
        [
            "hdiutil", "create", "-volname", DMG_VOLUME_NAME, "-srcfolder", str(staging),
            "-fs", "HFS+", "-format", "UDZO", "-ov", str(dmg_path),
        ],
        check=True,
    )
    shutil.rmtree(staging)
    if codesign_identity:
        subprocess.run(
            ["codesign", "--sign", codesign_identity, "--timestamp", str(dmg_path)],
            check=True,
        )


def main():
    system = platform.system()
    suffix = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}.get(system)
    if suffix is None:
        raise RuntimeError(f"Unsupported operating system: {system}")

    codesign_identity = None
    credentials = None
    if system == "Darwin":
        codesign_identity = os.environ.get("MACOS_CODESIGN_IDENTITY", "").strip() or None
        credentials = notary_credentials()
        if credentials and not codesign_identity:
            raise RuntimeError("Notarization needs MACOS_CODESIGN_IDENTITY as well")

    subprocess.run(
        pyinstaller_command(system, codesign_identity), cwd=ROOT, check=True
    )

    output_dir = ROOT / "dist"
    archive_path = output_dir / f"{APP_NAME}-{suffix}.zip"
    archive_path.unlink(missing_ok=True)

    if system == "Darwin":
        bundle = output_dir / f"{APP_NAME}.app"
        if credentials:
            ditto_zip(bundle, archive_path)
            notarize(archive_path, bundle, credentials)
        if codesign_identity:
            verify_macos_app(bundle, notarized=bool(credentials))
        # Zip again after stapling so the ticket ships inside the app.
        ditto_zip(bundle, archive_path)

        dmg_path = output_dir / f"{APP_NAME}-{suffix}.dmg"
        build_dmg(bundle, dmg_path, codesign_identity)
        if credentials:
            notarize(dmg_path, dmg_path, credentials)
            subprocess.run(
                ["spctl", "--assess", "--type", "open", "--context",
                 "context:primary-signature", "--verbose=2", str(dmg_path)],
                check=True,
            )
        print(f"Built installer: {dmg_path}")
        built = bundle
    else:
        built = output_dir / APP_NAME
        zip_folder(built, archive_path)

    print(f"Built app: {built}")
    print(f"Built archive: {archive_path}")


if __name__ == "__main__":
    main()
