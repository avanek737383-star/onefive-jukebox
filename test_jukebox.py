#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server


class JukeboxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.tmp, "Workout Music"))
        os.makedirs(os.path.join(cls.tmp, "Quarantine 2"))
        with open(os.path.join(cls.tmp, "Workout Music", "Test Artist - Test Song.mp3"), "wb") as fh:
            fh.write(b"\xff\xfb" + b"\x00" * 9998)
        with open(os.path.join(cls.tmp, "Loose Tune.m4a"), "wb") as fh:
            fh.write(b"\x00" * 500)
        with open(os.path.join(cls.tmp, "Quarantine 2", "Broken.mp3"), "wb") as fh:
            fh.write(b"\x00" * 100)
        server.ROOT = cls.tmp
        server.CACHE_PATH = os.path.join(cls.tmp, "cache.json")
        server.TRACKS, server.FOLDERS = server.scan_library()
        server.ORDER = sorted(server.TRACKS,
                              key=lambda i: server.TRACKS[i]["rel"].lower())
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def test_scan_excludes_quarantine(self):
        self.assertEqual(len(server.TRACKS), 2)
        self.assertIn("Workout Music", server.FOLDERS)
        self.assertIn("Loose files", server.FOLDERS)

    def test_guess_title_artist(self):
        self.assertEqual(server.guess_title_artist("01 - A - B.mp3"), ("B", "A"))
        self.assertEqual(server.guess_title_artist("Plain.mp3"), ("Plain", ""))

    def test_stats_and_tracks_and_search(self):
        status, _, body = self.get("/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["total"], 2)
        status, _, body = self.get("/api/tracks?q=test+song")
        data = json.loads(body)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["tracks"][0]["artist"], "Test Artist")
        status, _, body = self.get("/api/ids?folder=Workout%20Music")
        self.assertEqual(json.loads(body)["total"], 1)

    def test_range_stream(self):
        tid = next(iter(server.TRACKS))
        # pick the mp3 (10000 bytes)
        tid = [t for t in server.TRACKS.values() if t["ext"] == ".mp3"][0]["id"]
        status, headers, body = self.get(f"/api/stream/{tid}",
                                         {"Range": "bytes=100-199"})
        self.assertEqual(status, 206)
        self.assertEqual(len(body), 100)
        self.assertEqual(headers["Content-Range"], "bytes 100-199/10000")
        self.assertEqual(headers["Accept-Ranges"], "bytes")
        status, headers, body = self.get(f"/api/stream/{tid}",
                                         {"Range": "bytes=-50"})
        self.assertEqual(status, 206)
        self.assertEqual(len(body), 50)
        status, _, _ = self.get(f"/api/stream/{tid}",
                                {"Range": "bytes=99999-"})
        self.assertEqual(status, 416)

    def test_unknown_and_traversal_404(self):
        for path in ("/api/stream/nope", "/api/track/..%2f..%2fetc",
                     "/api/art/nope", "/nope"):
            status, _, _ = self.get(path)
            self.assertEqual(status, 404, path)

    def test_index_page(self):
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"ONEFIVE Jukebox", body)


if __name__ == "__main__":
    unittest.main()
