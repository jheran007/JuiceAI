"""Build the desktop app's Python sidecar with PyInstaller and drop it where Tauri expects it.

Usage (from the repo root):  uv run --with pyinstaller python packaging/build_sidecar.py
Output: desktop/src-tauri/binaries/juice-server-<rust target triple>[.exe]
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def target_triple() -> str:
    out = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit("Could not read the Rust host triple from `rustc -vV`.")


def main() -> None:
    work = ROOT / "build" / "sidecar"
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller",
            "--onefile", "--noconfirm", "--clean",
            "--name", "juice-server",
            "--distpath", str(work / "dist"),
            "--workpath", str(work / "build"),
            "--specpath", str(work),
            "--paths", str(ROOT / "src"),
            "--collect-submodules", "uvicorn",
            "--collect-submodules", "keyring.backends",
            "--copy-metadata", "keyring",
            str(ROOT / "packaging" / "juice_server.py"),
        ],
        check=True,
    )  # fmt: skip
    exe = ".exe" if sys.platform == "win32" else ""
    dest = ROOT / "desktop" / "src-tauri" / "binaries" / f"juice-server-{target_triple()}{exe}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(work / "dist" / f"juice-server{exe}", dest)
    print(f"Sidecar ready: {dest}")


if __name__ == "__main__":
    main()
