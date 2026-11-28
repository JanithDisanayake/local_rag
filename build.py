"""Build a native Local RAG desktop app for the current operating system.

PyInstaller cannot cross-compile, so run this once per OS (the GitHub Actions
workflow does that on Windows, macOS and Linux runners).

Output:
  macOS          dist/LocalRAG.app          -> dist/LocalRAG-macos.zip
  Windows/Linux  dist/LocalRAG/ (portable)  -> dist/LocalRAG-<os>.zip
"""

import os
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP_NAME = "LocalRAG"

# app.py is started by Streamlit at runtime, so PyInstaller can't see its
# imports; list our own modules explicitly.
HIDDEN_IMPORTS = [
    "app",
    "config",
    "bedrock",
    "chat",
    "graph",
    "indexer",
    "ingest",
    "s3vectors_sync",
    "vectorstore",
]

# Packages that load code or data dynamically (plugins, entry points, static
# web assets) and need everything collected, not just what imports reference.
COLLECT_ALL = [
    "streamlit",
    "chromadb",
    "langchain_chroma",
    "langchain_aws",
    "langgraph",
    "onnxruntime",
    "tokenizers",
    "webview",
]

# Packages that only need their dist-info metadata (read via importlib.metadata).
COPY_METADATA = ["opentelemetry-sdk", "opentelemetry-api"]


def pyinstaller_command(system):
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
    for module in HIDDEN_IMPORTS:
        command += ["--hidden-import", module]
    for package in COLLECT_ALL:
        command += ["--collect-all", package]
    for package in COPY_METADATA:
        command += ["--copy-metadata", package]
    if system == "Darwin":
        command += ["--osx-bundle-identifier", "io.github.janithdisanayake.localrag"]
    command.append(str(ROOT / "launcher.py"))
    return command


def zip_folder(source, archive_path):
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in source.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(source.parent))


def main():
    system = platform.system()
    suffix = {"Darwin": "macos", "Windows": "windows", "Linux": "linux"}.get(system)
    if suffix is None:
        raise RuntimeError(f"Unsupported operating system: {system}")

    subprocess.run(pyinstaller_command(system), cwd=ROOT, check=True)

    output_dir = ROOT / "dist"
    archive_path = output_dir / f"{APP_NAME}-{suffix}.zip"
    archive_path.unlink(missing_ok=True)

    if system == "Darwin":
        bundle = output_dir / f"{APP_NAME}.app"
        # ditto keeps the symlinks and code signature inside the .app intact;
        # a plain zipfile would break them.
        subprocess.run(
            ["ditto", "-c", "-k", "--keepParent", str(bundle), str(archive_path)],
            check=True,
        )
        built = bundle
    else:
        built = output_dir / APP_NAME
        for runtime_dir in ("documents", "data"):
            path = built / runtime_dir
            if path.exists():
                shutil.rmtree(path)
            path.mkdir(parents=True)
            (path / ".gitkeep").touch()
        shutil.copy2(ROOT / ".env.example", built / "data" / ".env.example")
        zip_folder(built, archive_path)

    print(f"Built app: {built}")
    print(f"Built archive: {archive_path}")


if __name__ == "__main__":
    main()
