"""HTTP server for the Kindle: long-polls the panel and receives signed taps.

GET  /v2/panel?token=&seen=&touch=   the encrypted screen, or 304 while it stays the same
POST /v2/answer  sha=&at=&sig=       a tap on the image with that SHA-256

See SECURITY.md for what this protects and what it does not.
"""
import hashlib
import hmac
import ipaddress
import os
import threading
import time
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import config
import i18n
import store
from board import Board

HOLD = 50             # seconds that a poll is held while nothing changes
MAX_CONNECTIONS = 16
MAX_BODY = 500        # bytes


def fields(query):
    return {k: v[0] for k, v in parse_qs(query).items()}


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, settings, board):
        self.settings, self.board = settings, board
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(address, Handler)

    def verify_request(self, request, client_address):
        """Only talk to the local network."""
        ip = ipaddress.ip_address(client_address[0])
        return ip.is_private or ip.is_loopback or ip.is_link_local

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass  # broken connections are normal: the Kindle goes to sleep


class Handler(BaseHTTPRequestHandler):
    timeout = 15  # seconds for each network read or write, not for the long poll
    server_version, sys_version = "kindle-dashboard", ""

    def do_GET(self):
        url = urlparse(self.path)
        query = fields(url.query)
        if not hmac.compare_digest(query.get("token", "").encode(), self.server.settings.token.encode()):
            return self.reply(403)
        if url.path != "/v2/panel":
            return self.reply(404)
        if query.get("touch") == "1":
            self.kindle_is_here()
        self.server.board.device_language(query.get("lang", ""))
        seen = query.get("seen", "")
        frame = self.server.board.wait(seen, HOLD if seen else 5)
        if not frame.box:
            return self.reply(503)
        now = datetime.now()
        clock = {"X-Day": str(now.hour * 3600 + now.minute * 60 + now.second)}  # for the time on the Kindle
        if frame.version == seen:
            return self.reply(304, headers=clock)
        return self.reply(200, frame.box, {"X-View": frame.view, "X-Lang": i18n.language(), **clock})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if self.path != "/v2/answer" or not 0 < length <= MAX_BODY:
            return self.reply(404)
        form = fields(self.rfile.read(length).decode("ascii", "replace"))
        sha, at = form.get("sha", ""), form.get("at", "")
        good = hmac.new(self.server.settings.key.encode(), f"{at}|{sha}".encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(form.get("sig", "").encode(), good.encode()):
            return self.reply(403)
        try:
            x0, y0, x1, y1 = map(int, at.split(","))
        except ValueError:
            return self.reply(400)
        return self.reply(self.server.board.tap(sha, x0, y0, x1, y1))

    @staticmethod
    def kindle_is_here():
        """approve.py only offers requests while a Kindle with touch is polling."""
        if os.path.exists(store.DB):
            with closing(store.connect()) as con:
                con.execute("INSERT OR REPLACE INTO kindle VALUES(1,?)", (time.time(),))

    def reply(self, code, body=b"", headers=None):
        self.send_response(code)
        if code not in (204, 304):
            self.send_header("Content-Type", "application/octet-stream" if body else "text/plain")
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass  # URLs carry the token: never log them


def main():
    os.umask(0o077)
    settings = config.load()
    store.connect().close()  # creates the data folder
    board = Board(settings)
    threading.Thread(target=board.loop, daemon=True).start()
    with Server(("0.0.0.0", settings.port), settings, board) as server:
        print(f"Dashboard on port {settings.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
