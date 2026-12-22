"""The local server, over real sockets: who it answers, what it serves, how it starts and ends."""

from __future__ import annotations

import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ui import server as web
from ui.server import HOST, STATIC, open_server
from ui.session import Session

ROOT = Path(__file__).resolve().parent.parent


class Desk:
    """A session that only repeats what it was asked."""

    def __init__(self) -> None:
        self.events: list = []

    def handle(self, event):
        self.events.append(event)
        if event == {"type": "boom"}:
            raise RuntimeError("Jane Roe 18,400.00")
        return {"screen": "intake", "says": "Überschuß", "cut": "\ud83d"}


@pytest.fixture
def running():
    server = open_server(Desk(), 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                     daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server, method="GET", path="/", body=None, headers=None, host=None):
    connection = http.client.HTTPConnection(HOST, server.server_port, timeout=10)
    connection.putrequest(method, path, skip_host=True)
    if host is not False:
        connection.putheader("Host", host or f"{HOST}:{server.server_port}")
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    if data is not None and "Content-Length" not in (headers or {}):
        connection.putheader("Content-Length", str(len(data)))
    for name, value in (headers or {}).items():
        connection.putheader(name, value)
    connection.endheaders(data)
    reply = connection.getresponse()
    found = reply.status, dict(reply.getheaders()), reply.read()
    connection.close()
    return found


def token(server) -> dict[str, str]:
    page = ask(server)[2].decode()
    return {"X-LossLift-Token": re.search(r'losslift-token" content="([^"]+)"', page)[1]}


def test_the_page_carries_the_token_and_the_security_headers(running):
    status, headers, page = ask(running)
    assert status == 200 and running.token in page.decode() and b"{{" not in page
    policy = headers["Content-Security-Policy"]
    assert policy.startswith("default-src 'self'; img-src 'self' data: blob:; "
                             "font-src 'self' data:; style-src 'self' 'unsafe-inline'")
    assert "script-src" not in policy and b"<script>" not in page
    assert headers["Cache-Control"] == "no-store" and headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert running.server_address[0] == "127.0.0.1"


def test_files_have_their_own_types_whatever_the_system_says(running, monkeypatch):
    monkeypatch.setattr("mimetypes.guess_type", lambda *a, **k: ("text/plain", None))
    for path in STATIC:
        status, headers, data = ask(running, path=path)
        assert status == 200 and data
        kind = {"js": "text/javascript", "ss": "text/css", "f2": "font/woff2"}[path[-2:]]
        assert headers["Content-Type"].startswith(kind)
    assert len(STATIC) == 6


@pytest.mark.parametrize("path", [
    "/static/../server.py", "/static/%2e%2e/server.py", "/static/workspace.test.mjs", "/static/",
    "/static/index.html", "/static//workspace.js", "/static/fonts/LICENSE", "/etc/passwd",
    "//evil.test/", "/static/..\\server.py", "/event", "http://evil.test/", "/static/host.js?x"])
def test_only_the_listed_files_are_served(running, path):
    status, _, body = ask(running, path=path)
    assert status == 404 and b"import" not in body


@pytest.mark.parametrize("host", ["evil.test", "evil.test:80", "127.0.0.1", "127.0.0.1:1",
                                  "127.0.0.1.evil.test", False])
def test_a_request_for_another_host_is_turned_away(running, host):
    status, _, body = ask(running, host=host)
    assert status in (400, 421) and running.token.encode() not in body
    assert ask(running, "POST", "/event", {"type": "hello"}, token(running), host)[0] in (400, 421)
    assert running.session.events == []


def test_localhost_is_this_computer_too(running):
    name = f"localhost:{running.server_port}"
    headers = {**token(running), "Origin": f"http://{name}"}
    assert ask(running, "POST", "/event", {"type": "hello"}, headers, name)[0] == 200


@pytest.mark.parametrize("origin", ["http://evil.test", "null", "https://127.0.0.1",
                                    "http://127.0.0.1:1"])
def test_another_site_cannot_send_an_event(running, origin):
    headers = {**token(running), "Origin": origin}
    assert ask(running, "POST", "/event", {"type": "hello"}, headers)[0] == 421
    assert running.session.events == []


@pytest.mark.parametrize("value", [None, "", "wrong", "ü"])
def test_an_event_needs_this_runs_token(running, value):
    headers = {} if value is None else {"X-LossLift-Token": value.encode("latin-1")}
    status, _, body = ask(running, "POST", "/event", {"type": "hello"}, headers)
    assert status == 403 and "earlier run" in json.loads(body)["message"]
    assert running.session.events == []


def test_an_event_is_answered_as_json_and_never_kept(running):
    status, headers, body = ask(running, "POST", "/event", {"type": "hello"}, token(running))
    assert status == 200 and json.loads(body)["says"] == "Überschuß"
    assert body.isascii(), "half a character in a file name must not end the connection"
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Type"] == "application/json; charset=utf-8"


def test_bodies_that_are_too_large_or_not_json_are_refused(running, monkeypatch):
    head = token(running)
    assert ask(running, "POST", "/event", b"{nope", head)[0] == 400
    assert ask(running, "POST", "/event", b"[" * 100_000, head)[0] == 400
    assert ask(running, "POST", "/event", b"{}", {**head, "Content-Length": "-2"})[0] == 411
    assert ask(running, "POST", "/event", None, head)[0] == 411
    monkeypatch.setattr(web, "MAX_BODY", 10)
    status, _, body = ask(running, "POST", "/event", {"type": "far too long"}, head)
    assert status == 413 and "too large" in json.loads(body)["message"]
    assert running.session.events == []


def test_a_fault_does_not_stop_the_server_or_print_a_claim(running, capfd):
    with pytest.raises((http.client.HTTPException, ConnectionError)):
        ask(running, "POST", "/event", {"type": "boom"}, token(running))
    assert ask(running)[0] == 200
    said = capfd.readouterr().err
    assert "RuntimeError" in said and "Roe" not in said
    ask(running, path="/?claimant=Roe")
    assert capfd.readouterr() == ("", "")


def test_a_busy_port_gives_the_next_free_one():
    with socket.socket() as taken:
        taken.bind((HOST, 0))
        taken.listen()
        port = taken.getsockname()[1]
        server = open_server(Desk(), port)
        try:
            assert server.server_port != port
        finally:
            server.server_close()


def test_two_tabs_share_one_real_session():
    session = Session(has_sample=lambda: False)
    server = open_server(session, 0)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                     daemon=True).start()
    try:
        head = token(server)
        answers = []

        def tab():
            for _ in range(20):
                answers.append(ask(server, "POST", "/event", {"type": "hello"}, head)[0])

        tabs = [threading.Thread(target=tab) for _ in range(4)]
        [t.start() for t in tabs]
        [t.join() for t in tabs]
        assert answers == [200] * 80
    finally:
        server.shutdown()
        server.server_close()


# --------------------------------------------------------------------------
# The command
# --------------------------------------------------------------------------

#: Runs ``python -m ui`` where the document screens' packages cannot be imported.
SLIM = """
import runpy, sys
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in {'streamlit', 'google', 'pandas', 'dotenv', 'pytest'}:
            raise ImportError('not in demo/requirements.txt: ' + name)
sys.meta_path.insert(0, Block())
sys.argv = ['ui', *sys.argv[1:]]
runpy.run_module('ui', run_name='__main__')
"""


def test_the_command_runs_with_only_its_own_requirements_and_ends_clean(tmp_path):
    def pins(name: str) -> set[str]:
        lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
        return {line for line in lines if line and not line.startswith("#")}

    from ui.__main__ import NEEDED

    assert {re.split("[>=]", pin)[0] for pin in pins("demo/requirements.txt")} == set(NEEDED)
    # The same pins as the full set, which gets the sample's two through pandas and pdfplumber.
    extra = pins("demo/requirements.txt") - pins("requirements.txt")
    assert {re.split("[>=]", pin)[0] for pin in extra} == {"numpy", "pillow"}

    environment = {**os.environ, "TMPDIR": str(tmp_path), "TEMP": str(tmp_path),
                   "PYTHONPATH": str(ROOT)}
    environment.pop("GEMINI_API_KEY", None)
    process = subprocess.Popen(
        [sys.executable, "-c", SLIM, "--no-browser", "--sample", "--port", "0"], cwd=ROOT,
        env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")
    try:
        line = process.stdout.readline()
        port = int(re.search(r"http://127\.0\.0\.1:(\d+)/", line)[1])
        address = type("Address", (), {"server_port": port})
        head = token(address)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            answer = json.loads(ask(address, "POST", "/event", {"type": "progress"}, head)[2])
            if answer["screen"] != "reading":
                break
            time.sleep(0.1)
        assert answer["screen"] == "account", answer
        assert [i["delta"] for i in answer["view"]["attention"] if i["kind"] == "mismatch"] \
            == ["50000.00"], "the scanned page was read, without the vision client"
        for kind in ("workbook", "summary"):
            saved = json.loads(ask(address, "POST", "/event", {"type": "export", "kind": kind},
                                   head)[2])
            assert saved["download"]["b64"]
        process.send_signal(signal.SIGINT if os.name != "nt" else signal.SIGTERM)
        said, wrong = process.communicate(timeout=20)
    finally:
        process.kill()
    if os.name != "nt":
        assert process.returncode == 0 and "closed" in said and wrong == ""
        assert list(tmp_path.glob("losslift-*")) == []


def test_a_missing_package_is_named_with_how_to_install_it(monkeypatch, capsys):
    from ui import __main__ as command

    monkeypatch.setattr(command.importlib.util, "find_spec",
                        lambda name: None if name == "pdfplumber" else object())
    assert command.main(["--no-browser"]) == 1
    said = capsys.readouterr().err
    assert "pdfplumber" in said and "demo/requirements.txt" in said
