"""Entry point for the desktop app's bundled server (built with PyInstaller as a sidecar)."""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _exit_with(pid: int) -> None:
    """Stop when the app that started us goes away, so no orphan server is left running.

    The app passes its own PID because PyInstaller's one-file launcher sits between us
    and the app, so our direct parent is not the app.
    """

    def watch() -> None:
        while True:
            time.sleep(2)
            if not _pid_alive(pid):
                os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(prog="juice-server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--parent-pid", type=int, default=0, help="Exit when this process ends.")
    args = parser.parse_args()
    if args.parent_pid:
        _exit_with(args.parent_pid)

    from juice.server import serve

    serve(args.host, args.port, os.environ.get("JUICE_SERVER_TOKEN") or None)


if __name__ == "__main__":
    main()
