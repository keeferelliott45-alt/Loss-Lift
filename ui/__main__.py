"""``python -m ui``: the account screen, on this computer only.

    python -m ui [--port 8765] [--no-browser] [--sample]
"""

from __future__ import annotations

import argparse
import importlib.util
import signal
import sys
import threading
import webbrowser
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ui.session import Session

#: What demo/requirements.txt installs, and the name each is imported by.
NEEDED = {"pymupdf": "pymupdf", "pdfplumber": "pdfplumber", "pydantic": "pydantic",
          "openpyxl": "openpyxl", "numpy": "numpy", "pillow": "PIL"}


def _port(text: str) -> int:
    value = int(text)
    if not 0 <= value <= 65535:
        raise ValueError
    return value


def _get_ready(session: Session) -> None:
    """While the page opens: load the reader, clear what a crash left, draw the sample."""
    from ui.session import report

    try:
        import core.history_export  # noqa: F401
        import core.pipeline  # noqa: F401
        import core.workspace  # noqa: F401
        from core.ingest import sweep_orphaned_staging

        sweep_orphaned_staging()
        session.prepare()
    except Exception as error:  # noqa: BLE001 - the first event says it if it matters
        report(error)


def _interrupt(*_: object) -> None:
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ui", description="LossLift's account screen.")
    parser.add_argument("--port", type=_port, default=None, help="the port to try first (8765)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    parser.add_argument("--sample", action="store_true", help="open the synthetic sample at once")
    options = parser.parse_args(argv)

    if sys.version_info < (3, 11):
        print("LossLift needs Python 3.11 or newer.", file=sys.stderr)
        return 1
    missing = [name for name, module in NEEDED.items()
               if importlib.util.find_spec(module) is None]
    if missing:
        print(f"LossLift needs {', '.join(missing)}. Install with:\n"
              "    python -m pip install -r demo/requirements.txt", file=sys.stderr)
        return 1

    from ui.server import PORT, open_server
    from ui.session import Session

    session = Session()
    asked = PORT if options.port is None else options.port
    server = open_server(session, asked)
    for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    try:
        if asked and server.server_port != asked:
            print(f"Port {asked} is in use, so this one is on {server.server_port}.")
        print(f"LossLift is open at {server.url} - press Ctrl+C here to close it.", flush=True)
        threading.Thread(target=_get_ready, args=(session,), daemon=True).start()
        if options.sample:
            session.handle({"type": "sample"})
        if not options.no_browser:
            threading.Thread(target=_open, args=(server.url,), daemon=True).start()
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        gone = _end(session)
    print("LossLift is closed. " + (
        "Its copies of your files are deleted." if gone else
        "A temporary copy of a file may be left; it is deleted when LossLift is next started, "
        "a day from now or later."), flush=True)
    return 0


def _end(session: Session) -> bool:
    try:
        return session.end()
    except KeyboardInterrupt:  # pressed again while a file was being finished
        return False


def _open(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001 - the address is on the screen
        pass


if __name__ == "__main__":
    raise SystemExit(main())
