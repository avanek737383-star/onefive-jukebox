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

    def test_resolve_generic_playlist_artist(self):
        # Compilation-stamped shelf: real artist is in album-artist.
        self.assertEqual(
            server.resolve_artist("Christmas Mix", "Pentatonix"),
            ("Pentatonix", True))
        self.assertEqual(
            server.resolve_artist("Workout Mix", "Suno AI"),
            ("Suno AI", True))
        # Ordinary tracks keep their artist tag, even when album-artist
        # differs (features, Various Artists compilations).
        self.assertEqual(
            server.resolve_artist("Nickelback", "Various Artists"),
            ("Nickelback", False))
        self.assertEqual(
            server.resolve_artist("Flo Rida Ft. Will.I.Am", "Flo Rida"),
            ("Flo Rida Ft. Will.I.Am", False))
        self.assertEqual(
            server.resolve_artist("Christmas Mix", "Various Artists"),
            ("Christmas Mix", False))
        self.assertEqual(
            server.resolve_artist("Christmas Mix", ""),
            ("Christmas Mix", False))
        # Study shelf: playlist label resolves from album-artist, but
        # a generic album-artist (StudyMusic2) does not.
        self.assertEqual(
            server.resolve_artist("StudyMusic3", "George Winston"),
            ("George Winston", True))
        self.assertEqual(
            server.resolve_artist("StudyMusic3", "StudyMusic2"),
            ("StudyMusic3", False))
        # Grandparents shelf: GaGP stamp, no album-artist survived;
        # artist resolves from the curated album map, with the
        # ambiguous "Greatest Hits" split Doors vs Doobie by title.
        self.assertEqual(
            server.resolve_artist("GaGP", "", album="Bookends",
                                  title="America"),
            ("Simon & Garfunkel", True))
        self.assertEqual(
            server.resolve_artist("GaGP", "", album="Greatest Hits",
                                  title="Light My Fire"),
            ("The Doors", True))
        self.assertEqual(
            server.resolve_artist("GaGP", "", album="Greatest Hits",
                                  title="Black Water"),
            ("The Doobie Brothers", True))
        self.assertEqual(
            server.resolve_artist("GaGP", "",
                                  album="Beatles White Album [Disc 2]",
                                  title="Birthday"),
            ("The Beatles", True))
        self.assertEqual(
            server.resolve_artist("GaGP", "", album="No Such Album",
                                  title="Whatever"),
            ("GaGP", False))

    def test_all_comment_values(self):
        tags = {"\xa9cmt": ["fre:ac - free audio converter",
                            "Original genre: Jazz"]}
        self.assertIn("Original genre:",
                      server._all(tags, ["COMM", "\xa9cmt"]))
        self.assertEqual(server._all(tags, ["COMM"]), "")

    def test_read_tags_generic_artist(self):
        try:
            from mutagen.id3 import ID3, TIT2, TPE1, TPE2, TALB
        except ImportError:
            self.skipTest("mutagen not available")
        path = os.path.join(self.tmp, "tagged.mp3")
        with open(path, "wb") as fh:
            fh.write((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20)
        tags = ID3()
        tags.add(TIT2(encoding=3, text="Angels We Have Heard on High"))
        tags.add(TPE1(encoding=3, text="Christmas Mix"))
        tags.add(TPE2(encoding=3, text="Pentatonix"))
        tags.add(TALB(encoding=3, text="PTXmas (Deluxe Edition)"))
        tags.save(path)
        meta = server.read_tags({"path": path})
        self.assertEqual(meta["artist"], "Pentatonix")
        self.assertEqual(meta["album_artist"], "Pentatonix")
        self.assertTrue(meta["generic_artist"])

    def test_cache_usable_v1(self):
        track = {"mtime": 5, "size": 10}
        old_generic = {"mtime": 5, "size": 10,
                       "meta": {"artist": "Christmas Mix"}}
        old_normal = {"mtime": 5, "size": 10,
                      "meta": {"artist": "Pentatonix"}}
        new_generic = {"mtime": 5, "size": 10,
                       "meta": {"artist": "Pentatonix", "v": 2}}
        self.assertFalse(server.cache_usable(old_generic, track))
        old_study = {"mtime": 5, "size": 10,
                     "meta": {"artist": "StudyMusic3"}}
        self.assertFalse(server.cache_usable(old_study, track))
        self.assertTrue(server.cache_usable(old_normal, track))
        self.assertTrue(server.cache_usable(new_generic, track))
        gagp_cached = {"mtime": 5, "size": 10,
                       "meta": {"artist": "GaGP", "v": 2}}
        self.assertFalse(server.cache_usable(gagp_cached, track))
        self.assertFalse(server.cache_usable(old_normal,
                                             {"mtime": 6, "size": 10}))

    def test_choose_artwork_exact_match_only(self):
        results = [
            {"artistName": "Mariah Carey",
             "collectionName": "Merry Christmas (Deluxe Anniversary Edition)",
             "artworkUrl100": "https://x/100x100bb.jpg"},
            {"artistName": "Mariah Carey",
             "collectionName": "Merry Christmas",
             "artworkUrl100": "https://y/100x100bb.jpg"},
        ]
        self.assertEqual(
            server.choose_artwork(results, "Mariah Carey",
                                  album="Merry Christmas"),
            "https://y/600x600bb.jpg")
        self.assertEqual(
            server.choose_artwork(results, "Mariah Carey",
                                  album="Daydream"), "")
        self.assertEqual(
            server.choose_artwork(results, "Someone Else",
                                  album="Merry Christmas"), "")
        ep = [{"artistName": "Kutless",
               "collectionName": "This Is Christmas - EP",
               "artworkUrl100": "https://z/100x100bb.jpg"}]
        self.assertEqual(
            server.choose_artwork(ep, "Kutless", album="This is Christmas"),
            "https://z/600x600bb.jpg")

    def test_apply_borrowed_art(self):
        tracks = [
            {"id": "a", "artist": "Taylor Swift", "album": "Red",
             "art": True, "embedded_art": True, "generic_artist": False},
            {"id": "b", "artist": "Taylor Swift Feat. Ed Sheeran",
             "album": "Red [Disc 2]", "art": False,
             "embedded_art": False, "generic_artist": False},
            {"id": "c", "artist": "Taylor Swift", "album": "1989",
             "art": False, "embedded_art": False,
             "generic_artist": False},
            {"id": "d", "artist": "Pentatonix", "album": "PTXmas",
             "art": True, "embedded_art": True, "generic_artist": True},
            {"id": "e", "artist": "Pentatonix", "album": "PTXmas",
             "art": False, "embedded_art": False,
             "generic_artist": False},
        ]
        # b borrows from a (feat. stripped, disc suffix ignored);
        # c has no donor album; e must not borrow stamped generic art.
        self.assertEqual(server.apply_borrowed_art(tracks), 1)
        self.assertTrue(tracks[1]["art"])
        self.assertEqual(tracks[1]["art_from"], "a")
        self.assertFalse(tracks[2]["art"])
        self.assertFalse(tracks[4]["art"])

    def test_enriched_path_song_fallback_and_feat_match(self):
        by_album = server.enriched_art_path(
            {"artist": "Adele", "album_artist": "", "album": "25",
             "title": "Hello"})
        by_song = server.enriched_art_path(
            {"artist": "Adele", "album_artist": "", "album": "",
             "title": "Hello"})
        self.assertTrue(by_album.endswith(".jpg"))
        self.assertTrue(by_song.endswith(".jpg"))
        self.assertNotEqual(by_album, by_song)
        self.assertIsNone(server.enriched_art_path(
            {"artist": "", "album_artist": "", "album": "25",
             "title": "Hello"}))
        self.assertTrue(server.artist_matches(
            "Taylor Swift", "Taylor Swift Feat. Ed Sheeran"))
        self.assertFalse(server.artist_matches(
            "Ed Sheeran", "Taylor Swift Feat. Ed Sheeran"))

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
        self.assertIn(b'rel="icon" href="favicon.svg', body)
        self.assertIn(b'rel="apple-touch-icon"', body)
        # Load-more button must actually hide when the list is exhausted:
        # its display:block rule needs a [hidden] override, and the JS
        # must toggle hidden from offset vs total.
        self.assertIn(b"#more[hidden]", body)
        self.assertIn(b"$('more').hidden = offset >= total", body)
        # iOS background playback (v1.2.6 + round 2 v1.2.10): exactly
        # ONE audio element (the gesture-granted one); the next song's
        # bytes are prefetched as a blob and handed to that element
        # synchronously on 'ended' — round 1's second preload element
        # was never played and its buffer was discarded, so background
        # advance set a fresh network URL iOS would not start in
        # Maps/lock screen (Andrew, Dec 15, 2026). A rejected play()
        # keeps intent (pendingPlay + watchdog retry) instead of
        # wantPlaying=false; watch/lock-screen handlers cover
        # play/pause/stop/next/prev/seek; stall watchdog reconnects.
        self.assertEqual(body.count(b"<audio"), 1)
        self.assertNotIn(b"preloadAudio", body)
        self.assertIn(b"prepareUpcoming", body)
        self.assertIn(b"URL.createObjectURL(blob)", body)
        self.assertIn(b"blobCache.get(t.id)", body)
        self.assertIn(b"pendingPlay", body)
        self.assertIn(b"tryPlay", body)
        self.assertIn(b"on('nexttrack'", body)
        self.assertIn(b"on('previoustrack'", body)
        self.assertIn(b"on('seekbackward'", body)
        self.assertIn(b"recoverStall", body)
        self.assertIn(b"playbackState", body)
        self.assertIn(b"wantPlaying", body)
        # Compact header (v1.2.8): short title shares the launcher
        # Awake/X line (safe-area + 10px, 52px, right ~218px reserved),
        # stats centered underneath, no 76px embedded body offset
        # pushing the title under the floating controls.
        self.assertIn("🎧 Jukebox".encode(), body)
        self.assertIn(b"html.embedded h1", body)
        self.assertIn(b"max-width:calc(100% - 218px)", body)
        self.assertIn(b"min-height:52px", body)
        self.assertNotIn(b"html.embedded body { padding-top: 76px; }", body)
        # Folder dropdown (v1.2.7): replaces the top Shuffle button
        # and scrolling chips; All/Favorites first, folders A-Z.
        self.assertIn(b'id="folderSelect"', body)
        self.assertIn(b"loadFolders", body)
        self.assertIn(b"localeCompare", body)
        self.assertNotIn(b'id="chips"', body)
        self.assertNotIn(b'id="shuffleAll"', body)
        # Control feedback (v1.2.9): toast fades/rises in AND out
        # (.45s, visibility delayed until fade-out ends, never a
        # display:none drop), active shuffle/repeat wear the play
        # gradient, pressed-under-finger state via JS .pressed (iOS
        # :active is unreliable), skip/shuffle toasts exact text.
        self.assertIn(b"transition:opacity .45s ease, transform .45s ease", body)
        self.assertIn(b"visibility 0s linear .45s", body)
        self.assertIn(b"#toast.show { opacity:1; visibility:visible;", body)
        self.assertIn(b"pointer-events:none", body)
        self.assertIn(b".ctl.on { color:#fff; "
                      b"background:linear-gradient(135deg,#7c4dff,#ff5da2);", body)
        self.assertIn(b".ctl:active, .ctl.pressed", body)
        self.assertIn(b"#playBtn:active, #playBtn.pressed", body)
        self.assertIn(b"addEventListener('touchstart'", body)
        self.assertIn(b"toast('Next Song', 1400)", body)
        self.assertIn(b"toast('Previous Song', 1400)", body)
        self.assertIn(b"toast(shuffle?'Shuffle On':'Shuffle Off', 1400)", body)
        self.assertIn(b'aria-pressed="false"', body)

    def test_favicon_and_manifest_icons(self):
        for path, ctype in (("/favicon.svg", "image/svg+xml"),
                            ("/favicon.ico", "image/x-icon"),
                            ("/apple-touch-icon.png", "image/png"),
                            ("/icon-192.png", "image/png"),
                            ("/icon-512.png", "image/png")):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertEqual(headers["Content-Type"], ctype, path)
            self.assertTrue(body, path)
        status, _, body = self.get("/favicon.svg")
        self.assertIn(b"<svg", body)
        status, _, body = self.get("/manifest.webmanifest")
        icons = json.loads(body)["icons"]
        self.assertTrue(icons)
        for icon in icons:
            src = "/" + icon["src"].split("?")[0]
            status, _, _ = self.get(src)
            self.assertEqual(status, 200, src)


if __name__ == "__main__":
    unittest.main()
