# -*- coding: utf-8 -*-
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from eh_pipeline.download.qbittorrent import QbClient, QbError
from eh_pipeline.http import Response


class _Handler(BaseHTTPRequestHandler):
    server_version = "FakeQB/5.0"

    def log_message(self, *args):
        pass

    def _send(self, code=200, body=b"Ok.", headers=None):
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        if self.path.startswith("/api/v2/auth/login"):
            self._send(200, b"Ok.", {"Set-Cookie": "SID=test; path=/"})
        elif self.path.startswith("/api/v2/torrents/add"):
            self.server.last_add = body  # type: ignore[attr-defined]
            self._send(200, b"Ok.")
        elif self.path.startswith("/api/v2/torrents/pause"):
            self._send(200, b"Ok.")
        else:
            self._send(404, b"no")

    def do_GET(self):
        if self.path.startswith("/api/v2/app/version"):
            self._send(200, b"v5.0.0")
        elif self.path.startswith("/api/v2/torrents/info"):
            data = [{
                "hash": "a" * 40, "progress": 0.5, "state": "downloading",
                "num_complete": 3, "num_incomplete": 1, "dlspeed": 1024,
                "size": 1000, "downloaded": 500, "content_path": "downloads/x",
            }]
            self._send(200, json.dumps(data).encode())
        else:
            self._send(404, b"no")


class QbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_login_version_info(self):
        qb = QbClient(self.base, "u", "p")
        qb.login()
        self.assertEqual(qb.app_version(), "v5.0.0")
        info = qb.torrents_info(["a" * 40])
        self.assertEqual(info[0]["progress"], 0.5)

    def test_add_torrent_multipart(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.torrent"
            p.write_bytes(b"d4:infod4:name1:xe")
            qb = QbClient(self.base, "u", "p")
            qb.add_torrent(p, "downloads", "eh", "eh-pipeline")
            body = self.server.last_add  # type: ignore[attr-defined]
            self.assertIn(b'name="savepath"', body)
            self.assertIn(b"downloads", body)
            self.assertIn(b'filename="x.torrent"', body)

    def test_stale_sid_does_not_fake_login(self):
        qb = QbClient("http://127.0.0.1:1", "u", "bad")
        qb.http.set_cookie("QBT_SID_old", "stale")
        qb.http.post = lambda *a, **k: Response(200, "u", {}, b"Fails.")  # type: ignore[assignment]
        with self.assertRaises(QbError):
            qb.login()
        self.assertFalse(qb.logged_in)

    def test_add_rejection_is_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.torrent"
            p.write_bytes(b"d4:infod4:name1:xe")
            qb = QbClient("http://127.0.0.1:1", "u", "p")
            qb.logged_in = True
            qb.http.post = lambda *a, **k: Response(200, "u", {}, b"Fails.")  # type: ignore[assignment]
            with self.assertRaises(QbError):
                qb.add_torrent(p, "downloads")


if __name__ == "__main__":
    unittest.main()
