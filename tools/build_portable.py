"""Build clean distribution archives. Run with --help for offline build options."""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
NAME = "Bluesky Automation Tool"
PYTHON = "3.13.17"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip"
PYTHON_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"

# Never archive a checkout, .venv or installed copy wholesale. Account files,
# local history, uploaded logos, logs and other work stay on the build machine.
APP_FILES = (
    ".env.example", "LICENSE", "README.md", "SECURITY.md", "CONTRIBUTING.md", "requirements.txt",
    "app.py", "automation.py", "config.py", "db.py", "feeds.py", "logos.py",
    "netsafe.py", "outbox.py", "post_text.py", "publisher.py", "similarity.py",
    "starter.py", "starter_sources.json", "topics.py", "worker.py",
    "static/dashboard.js", "static/style.css",
    "templates/components.html", "templates/compose.html", "templates/feed_editor.html",
    "templates/feeds.html", "templates/index.html", "templates/overview.html",
    "templates/reposts.html", "templates/settings.html",
)
SOURCE_FILES = (
    ".dockerignore", ".gitattributes", ".gitignore",
    "Dockerfile", "docker-compose.yml", "install_autostart.ps1", "run_bot.ps1",
    "start.ps1", "start.sh", "tools/build_portable.py",
    "tests/test_app.py", "tests/test_attribution.py", "tests/test_automation.py",
    "tests/test_fetch.py", "tests/test_publisher.py", "tests/test_similarity.py",
    "tests/test_starter.py", "tests/test_topics.py", "tests/test_worker.py",
)

START = r"""@echo off
setlocal
title Bluesky Automation Tool
cd /d "%~dp0"
"runtime\python.exe" -B -X utf8 -u app.py --open
if errorlevel 1 pause
"""
GUIDE = """Bluesky Automation Tool for Windows x64

1. Extract the entire ZIP to a writable folder on your PC.
2. Double-click Start.cmd and keep the window open. If your browser stays
   closed, open the dashboard address shown in that window.
3. Try Compose to save a draft, or RSS & Atom to preview a public feed.
   Both work without a Bluesky account.
4. When you are ready, use Connect account on Overview with a Bluesky app
   password. Leave your main password private. Each automation starts paused.

Close the window to stop the app. Scheduled posts that become overdue while
the app is closed will be sent when it opens again.

Your .env file and instance folder contain private data. Back them up securely.
Share the original ZIP, never your configured copy. See README.md for upgrades,
server setup and publishing rules. The runtime folder includes Python and the
application dependencies and their license files.
"""


def write_app(archive: ZipFile, *, source: bool) -> None:
    for relative in APP_FILES + (SOURCE_FILES if source else ()):
        path = ROOT / relative
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"Expected a regular project file at {path}")
        if relative.endswith(".sh"):
            archive.writestr(f"{NAME}/{relative}", path.read_bytes().replace(b"\r\n", b"\n"))
        else:
            archive.write(path, f"{NAME}/{relative}")


def prepare_runtime(root: Path, python_zip: Path | None, wheels: Path | None) -> Path:
    if python_zip is None:
        python_zip = root / "python.zip"
        with urllib.request.urlopen(PYTHON_URL, timeout=90) as response:
            python_zip.write_bytes(response.read())
    if hashlib.sha256(python_zip.read_bytes()).hexdigest() != PYTHON_SHA256:
        raise ValueError("Python archive does not match the published SHA-256 digest.")
    runtime = root / "runtime"
    with ZipFile(python_zip) as embedded:
        embedded.extractall(runtime)
    (runtime / "python313._pth").write_text(
        "python313.zip\n.\npackages\n..\n", encoding="ascii"
    )
    subprocess.run([
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
        "--target", str(runtime / "packages"), "--only-binary=:all:", "--no-compile",
        "--platform", "win_amd64", "--python-version", "3.13", "--implementation", "cp",
        *(["--no-index", "--find-links", str(wheels)] if wheels else []),
        "-r", str(ROOT / "requirements.txt"),
    ], check=True)
    return runtime


def build(output: Path, *, runtime: Path | None = None) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        write_app(archive, source=runtime is None)
        if runtime is not None:
            archive.writestr(f"{NAME}/Start.cmd", START.replace("\n", "\r\n"))
            archive.writestr(f"{NAME}/Start here.txt", GUIDE.replace("\n", "\r\n"))
            for file in sorted(runtime.rglob("*")):
                relative = file.relative_to(runtime)
                # Generated CLI wrappers refer to the builder's interpreter.
                if (not file.is_file() or "__pycache__" in relative.parts
                        or relative.parts[:2] in {("packages", "Scripts"), ("packages", "bin")}):
                    continue
                archive.write(file, f"{NAME}/runtime/{relative.as_posix()}")
    print(f"Created {output}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Directory for the ZIP files")
    parser.add_argument("--source-only", action="store_true", help="No downloads or bundled Python")
    parser.add_argument("--python-zip", type=Path, help=f"Local copy of {PYTHON_URL}")
    parser.add_argument("--wheels", type=Path, help="Use only wheels from this local directory")
    args = parser.parse_args()
    build(args.output / "Bluesky-Automation-Tool-source.zip")
    if not args.source_only:
        with tempfile.TemporaryDirectory() as folder:
            runtime = prepare_runtime(Path(folder), args.python_zip, args.wheels)
            build(args.output / "Bluesky-Automation-Tool-Windows-x64.zip", runtime=runtime)


if __name__ == "__main__":
    main()
