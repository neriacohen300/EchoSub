"""Listens on this PC only, and only to an EchoSub extension that knows the pairing code."""

import json
import logging
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import EXTENSIONS, PORT
from .pairing import matches

log = logging.getLogger(__name__)

LARGEST = 8_000_000  # bytes in one message


ORIGINS = {f"chrome-extension://{e}" for e in EXTENSIONS}


def _no_number(name: str):
    """Python would read Infinity and NaN, which are not JSON and which nothing after this expects."""
    raise ValueError(name)


class BridgeServer:
    """`receive(message)` gets each message as a dict and returns the answer. `refused()` is called when our extension has no code or a wrong
    one. Both are called from several threads.

    Two checks. Browsers put the sender's identity into the Origin header and web pages cannot change it, so no page can send us
    anything. Another program could, which is what the code is for.
    """

    def __init__(self, receive: Callable[[dict], dict], code: str, refused: Callable[[], None], port: int = PORT,
                 paired: Callable[[], object] = lambda: None):
        """`paired()` is called when the extension checks its code and it is right. Raises OSError if the port is taken."""

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def do_POST(self):
                size = int(self.headers.get("Content-Length") or 0)
                if self.headers.get("Origin") not in ORIGINS or self.path not in ("/media", "/pair") or not 0 < size <= LARGEST:
                    self.rfile.read(max(0, min(size, 65536)))  # or the sender may lose the answer
                    return self.send_error(403)
                body = self.rfile.read(size)
                if not matches(code, self.headers.get("X-EchoSub-Code") or ""):
                    refused()
                    return self.send_error(401)
                if self.path == "/pair":
                    paired()
                try:
                    answer = json.dumps({"paired": True} if self.path == "/pair" else receive(json.loads(body, parse_constant=_no_number))).encode()
                except (ValueError, KeyError, TypeError, OverflowError) as e:
                    log.warning("message from the browser not understood: %s", type(e).__name__)
                    return self.send_error(400)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_):
                pass

        class Server(ThreadingHTTPServer):
            # On Windows, True would let two programs share the port. Elsewhere, False would keep the port closed for a minute after Stop
            allow_reuse_address = sys.platform != "win32"
            daemon_threads = True

            def handle_error(self, _request, _address):
                log.warning("connection from the browser failed", exc_info=True)

        self._server = Server(("127.0.0.1", port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, name="bridge", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
