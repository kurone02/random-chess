"""Build the frontend and the C++ part if they changed, then serve the game from one address.

    uv run start.py          play
    uv run start.py --dev    rebuild and restart whenever a file changes, except in cpp/
    uv run start.py --build  only build
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
CPP = ROOT / "cpp"


def newest(*paths: Path) -> float:
    files = [file for path in paths for file in ([path] if path.is_file() else path.rglob("*")) if file.is_file()]
    return max((file.stat().st_mtime for file in files), default=0)


def prepare_frontend(npm: str) -> None:
    lock = FRONTEND / "package-lock.json"
    installed = FRONTEND / "node_modules" / ".package-lock.json"
    if not installed.exists() or installed.stat().st_mtime < lock.stat().st_mtime:
        print("Installing frontend packages...")
        subprocess.run([npm, "ci", "--no-fund", "--no-audit"], cwd=FRONTEND, check=True)
        installed.touch()

    built = FRONTEND / "dist" / "index.html"
    sources = (FRONTEND / "src", FRONTEND / "public", FRONTEND / "index.html", FRONTEND / "vite.config.js", lock)
    if not built.exists() or built.stat().st_mtime < newest(*sources):
        print("Building the frontend...")
        subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)


def prepare_cpp() -> None:
    build = CPP / "build"
    built = build / f"rules{EXTENSION_SUFFIXES[0]}"  # Python only loads modules that were built for its version.
    if built.exists() and built.stat().st_mtime >= newest(*CPP.glob("*.?pp"), CPP / "CMakeLists.txt"):
        return
    cmake = shutil.which("cmake")
    if cmake is None:
        sys.exit("CMake was not found. Install it and a C++20 compiler, then try again.")
    print("Building the C++ part...")
    subprocess.run([cmake, "-S", CPP, "-B", build, f"-DPython_EXECUTABLE={sys.executable}"], check=True)
    subprocess.run([cmake, "--build", build, "--parallel"], check=True)
    built.touch()  # It may not have been affected by what changed.


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Random Chess.")
    parser.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to let other devices connect")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--dev", action="store_true", help="rebuild and restart on changes")
    parser.add_argument("--build", action="store_true", help="only build, for a server that is started another way")
    args = parser.parse_args()

    npm = shutil.which("npm")
    if npm is None:
        sys.exit("npm was not found. Install Node.js 22 or newer, then try again.")
    try:
        prepare_cpp()
        prepare_frontend(npm)
    except subprocess.CalledProcessError as error:
        sys.exit(f"Building failed (exit code {error.returncode}). See the output above.")
    if args.build:
        return

    watcher = subprocess.Popen([npm, "run", "watch"], cwd=FRONTEND) if args.dev else None
    try:
        uvicorn.run(
            "backend.app:app",
            host=args.host,
            port=args.port,
            reload=args.dev,
            reload_dirs=[str(ROOT / "backend")] if args.dev else None,
        )
    finally:
        if watcher:
            watcher.terminate()


if __name__ == "__main__":
    main()
