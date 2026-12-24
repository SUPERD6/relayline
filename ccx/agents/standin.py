"""The model service a self-check (ccx/selfcheck.py) puts in the place of the real one, on this computer only: a small
web server that asks the tool to read one file and write another, then gives the final answer. Each tool's own way of
talking is its adapter's `stand_in` (a `StandIn`); this module names no tool."""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ANSWER = {"status": "done", "summary": "self-check ok", "files_changed": [], "commands_run": [],
          "verification": "not-run", "open_questions": [], "next_step": ""}
KEY = "ccx-self-check"          # the made-up key a tool gets: worth nothing anywhere
BODY_MAX = 50_000_000


class StandIn:
    """One tool's side. `setup` makes its empty home and says which variables point it at `url`; `reply` turns one
    request for the model into (what the service sends back, whether that was the request to read and write)."""

    def cannot(self) -> str:
        """Why this tool is not checked on this system; "" = it can be."""
        return ""

    def runs_commands(self) -> bool:
        """False: the read-only part is left out here (starting its sandbox may ask the person something)."""
        return True

    def setup(self, home: Path, url: str) -> dict[str, str]:
        raise NotImplementedError

    def outputs(self, request: dict) -> list[str] | None:
        """What its tools gave back, as text; None: this request is not the task itself (a title, a token count)."""
        raise NotImplementedError

    def ask(self, request: dict, look: Path, leave: Path) -> bytes:
        """The model asks to read the file `look` and to write the file `leave`."""
        raise NotImplementedError

    def answer(self, request: dict) -> bytes:
        """The model's final answer, ANSWER."""
        raise NotImplementedError


def event(name: str, **data) -> bytes:
    """One server-sent event."""
    return f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode()


class Service:
    """A context manager. `url`; `asked` / `answered`: how often it asked for the two files and gave the answer; `read`:
    what the tools gave back; `outside`: the hosts something tried to reach through it (it is also set as the proxy, and
    lets nothing through)."""

    def __init__(self, tool: StandIn, look: Path, leave: Path):
        self.asked = self.answered = 0
        self.read: list[str] = []
        self.outside: list[str] = []
        service, lock = self, threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, body: bytes, kind: str = "application/json", status: int = 200):
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_CONNECT(self):
                service.outside.append(self.path)
                self.close_connection = True
                self.send(b"", status=403)

            def do_GET(self):
                if self.path.startswith("http"):
                    service.outside.append(self.path.split("?")[0])
                    return self.send(b"", status=403)
                self.send(b'{"data": [], "models": []}')
            do_HEAD = do_GET

            def do_POST(self):
                size = int(self.headers.get("content-length") or 0)
                raw = self.rfile.read(size) if size <= BODY_MAX else b""
                if self.path.startswith("http"):
                    service.outside.append(self.path.split("?")[0])
                    return self.send(b"", status=403)
                try:
                    request = json.loads(raw)
                    given = tool.outputs(request)
                except (ValueError, TypeError, AttributeError, KeyError):
                    return self.send(b"{}")
                with lock:
                    if given:
                        service.read = given
                    first = given == [] and not service.asked and tool.runs_commands()
                    service.asked += first
                    service.answered += not first and given is not None
                self.send(tool.ask(request, look, leave) if first else tool.answer(request), "text/event-stream")

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, request, address):
                if not isinstance(sys.exc_info()[1], OSError):        # a tool that hangs up is no news
                    super().handle_error(request, address)
        self._server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def __enter__(self):
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
