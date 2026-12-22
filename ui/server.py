"""The local server behind the account screen. Standard library only.

It answers this computer and nobody else: it listens on 127.0.0.1, turns away
any request that names another host or comes from another site, and takes an
event only with the token written into the page of this run. It serves a fixed
list of files, and a path is only ever looked up in that list.

Nothing is logged but the type and place of a fault.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import socket
import socketserver
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from ui.session import Session, report

HOST = "127.0.0.1"
PORT = 8765
#: How many ports after the asked one are tried before the system picks.
PORT_TRIES = 20
#: The most a set of files may be (200 MB, as an email's attachments), in base64.
MAX_BODY = 4 * (200 * 1024 * 1024) // 3 + 1024 * 1024

FOLDER = Path(__file__).resolve().parent / "workspace"
# Named here and not asked of the system: a Windows registry can answer
# text/plain for .js, and the browser then refuses to run it.
_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
          ".woff2": "font/woff2"}
STATIC = {f"/static/{name}": (FOLDER / name, _TYPES[Path(name).suffix]) for name in (
    "workspace.js", "workspace.css", "host.js",
    "fonts/radio-canada-latin-400-normal.woff2", "fonts/radio-canada-latin-600-normal.woff2",
    "fonts/radio-canada-latin-700-normal.woff2")}

HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: blob:; font-src 'self' data:; "
        "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}


class Server(socketserver.ThreadingMixIn, HTTPServer):
    """One session, its token, and the port they answer on."""

    daemon_threads = True
    block_on_close = False
    # On Windows this option lets two programs share one port. There a second
    # launch must find the port taken; elsewhere it only skips a short wait.
    allow_reuse_address = os.name != "nt"

    def __init__(self, session: Session, port: int = 0) -> None:
        self.session = session
        self.token = secrets.token_urlsafe(32)
        super().__init__((HOST, port), Handler)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer's own: that looks this computer's name up, which can take seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = HOST, self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_port}/"

    @property
    def hosts(self) -> tuple[str, str]:
        return f"{HOST}:{self.server_port}", f"localhost:{self.server_port}"

    def handle_error(self, request: Any, client_address: Any) -> None:
        error = sys.exception() if hasattr(sys, "exception") else sys.exc_info()[1]
        if error is not None and not isinstance(error, (ConnectionError, TimeoutError)):
            report(error)


def open_server(session: Session, port: int = PORT) -> Server:
    """A server on the asked port, or the next free one."""
    last = min(port + PORT_TRIES, 65536)
    for candidate in ([0] if port == 0 else [*range(port, last), 0]):
        try:
            return Server(session, candidate)
        except OSError:
            if candidate == 0:
                raise
    raise OSError("no free port")  # pragma: no cover - the loop ends at port 0


class Handler(BaseHTTPRequestHandler):
    server: Server
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "LossLift", ""
    disable_nagle_algorithm = True
    timeout = 60

    def log_message(self, format: str, *args: Any) -> None:
        """Nothing: a request line is not worth the risk of what might be in it."""

    # -- answers

    def _send(self, status: int, data: bytes, kind: str, *, keep: bool = False) -> None:
        self.send_response(status)
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400" if keep else "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        # In one write with the headers: two small ones can wait on each other.
        self._headers_buffer.append(b"\r\n")
        head = b"".join(self._headers_buffer)
        self._headers_buffer = []
        self.wfile.write(head if self.command == "HEAD" else head + data)

    def _json(self, status: int, answer: dict[str, Any]) -> None:
        # Escaped to ASCII, so no text a file or a person gave can fail to encode.
        self._send(status, json.dumps(answer).encode("ascii"),
                   "application/json; charset=utf-8")

    def _refuse(self, status: int, message: str) -> None:
        # A small request is read to its end, or closing on it could cut the
        # answer off. A large one is not worth reading to say no to.
        length = self.headers.get("Content-Length") or ""
        if length.isascii() and length.isdigit() and len(length) < 8:
            self.rfile.read(min(int(length), 1024 * 1024))
        self.close_connection = True
        self._json(status, {"message": message})

    # -- who is asking

    def _from_here(self) -> bool:
        """The request names this server, and no other site sent it."""
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in self.server.hosts:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() not in {f"http://{h}" for h in self.server.hosts}:
            return False
        return True

    # -- requests

    def do_GET(self) -> None:
        if not self._from_here():
            return self._refuse(HTTPStatus.MISDIRECTED_REQUEST,
                                "LossLift answers this computer only.")
        if self.path == "/" or self.path.startswith("/?"):
            page = (FOLDER / "index.html").read_text(encoding="utf-8")
            page = page.replace("{{token}}", self.server.token).replace("{{limit}}", str(MAX_BODY))
            return self._send(HTTPStatus.OK, page.encode("utf-8"), "text/html; charset=utf-8")
        if self.path == "/favicon.ico":
            return self._send(HTTPStatus.OK, b"", "image/x-icon", keep=True)
        found = STATIC.get(self.path)
        if found is None:
            return self._refuse(HTTPStatus.NOT_FOUND, "There is nothing here.")
        path, kind = found
        return self._send(HTTPStatus.OK, path.read_bytes(), kind, keep=path.suffix == ".woff2")

    do_HEAD = do_GET

    def do_POST(self) -> None:
        if not self._from_here():
            return self._refuse(HTTPStatus.MISDIRECTED_REQUEST,
                                "LossLift answers this computer only.")
        if self.path != "/event":
            return self._refuse(HTTPStatus.NOT_FOUND, "There is nothing here.")
        token = (self.headers.get("X-LossLift-Token") or "").encode("utf-8", "replace")
        if not hmac.compare_digest(token, self.server.token.encode("ascii")):
            return self._refuse(HTTPStatus.FORBIDDEN, "This page is from an earlier run. "
                                                      "Reload it.")
        length = self.headers.get("Content-Length") or ""
        if self.headers.get("Transfer-Encoding") or not (length.isascii() and length.isdigit()):
            return self._refuse(HTTPStatus.LENGTH_REQUIRED, "That request was not understood.")
        if len(length) > 12 or int(length) > MAX_BODY:
            return self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                                "Those files are too large to open together. Open fewer at once.")
        body = self.rfile.read(int(length))
        if len(body) < int(length):
            self.close_connection = True
            return None  # the page went away while sending
        try:
            event = json.loads(body)
        except (ValueError, RecursionError):
            return self._json(HTTPStatus.BAD_REQUEST,
                              {"message": "That request was not understood."})
        return self._json(HTTPStatus.OK, self.server.session.handle(event))
