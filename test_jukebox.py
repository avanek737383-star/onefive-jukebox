#!/usr/bin/env python3
import json
import pathlib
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
        # macOS AppleDouble sidecar + dot-directory: never tracks
        # (a "._Go Vacation..." sidecar scanned as a phantom
        # track Dec 16, 2026).
        with open(os.path.join(
                cls.tmp, "Workout Music",
                "._Test Artist - Test Song.mp3"), "wb") as fh:
            fh.write(b"\x00" * 4096)
        os.makedirs(os.path.join(cls.tmp, ".hidden"))
        with open(os.path.join(cls.tmp, ".hidden", "Ghost.mp3"), "wb") as fh:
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

    def test_resume_state_persists_on_server(self):
        # v1.2.94 (Andrew Dec 28, 2026): song + exact paused
        # timestamp survive on the NUC, not just localStorage.
        import json as _json
        resume = os.path.join(self.tmp, "resume.json")
        old = server.RESUME_PATH
        server.RESUME_PATH = resume
        try:
            body = _json.dumps({
                "source": "test", "force": True,
                "track": {"id": "abc123", "title": "T", "artist": "A",
                          "album": "Al", "filename": "t.mp3",
                          "folder": "F", "duration": 600,
                          "size": 123, "mtime": 456, "art": True},
                "playing": False, "want_playing": False,
                "position": 754.5, "duration": 600,
                "queue": ["abc123", "def456"], "queue_pos": 0,
                "history": [{"id": "prev1", "title": "Before"}],
                "forward": [{"id": "next1", "title": "After"}],
                "shuffle": True, "repeat": 1}).encode()
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/playback",
                data=body, headers={"Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
            # On disk, exact timestamp (paused scrub included).
            with open(resume) as fh:
                disk = _json.load(fh)
            self.assertEqual(disk["track"]["id"], "abc123")
            self.assertEqual(disk["position"], 754.5)
            self.assertFalse(disk["playing"])
            # And served back for the next page load.
            status, _, raw = self.get("/api/resume")
            self.assertEqual(status, 200)
            st = _json.loads(raw)["state"]
            self.assertEqual(st["position"], 754.5)
            self.assertEqual(st["queue"], ["abc123", "def456"])
            # v1.3.3: actual play history persists for shuffle Previous.
            self.assertEqual(st["history"][0]["id"], "prev1")
            self.assertEqual(st["forward"][0]["id"], "next1")
            # Stale "playing" must not project position forward:
            # iOS killed the page mid-song, stored spot is truth.
            server._PLAYBACK["state"] = dict(
                disk, playing=True, position=100.0, duration=600,
                updated_at=server.time.time() - 3600)
            snap = server.playback_snapshot()
            self.assertFalse(snap["fresh"])
            self.assertEqual(snap["state"]["position"], 100.0)
        finally:
            server.RESUME_PATH = old
            server._PLAYBACK["state"] = None

    def test_scan_excludes_quarantine(self):
        self.assertEqual(len(server.TRACKS), 2)
        self.assertIn("Workout Music", server.FOLDERS)
        # Root-level files file under the virtual "Zextra Misc"
        # shelf (Andrew, Dec 16, 2026) so it sorts last in the
        # folder dropdown; the old "Loose files" name is gone.
        self.assertIn("Zextra Misc", server.FOLDERS)
        self.assertNotIn("Loose files", server.FOLDERS)
        loose = [t for t in server.TRACKS.values()
                 if t["filename"] == "Loose Tune.m4a"]
        self.assertEqual([t["folder"] for t in loose], ["Zextra Misc"])

    def test_track_id_survives_vgm_shelf_rename(self):
        # "VGM Not Full & EDM" -> "VGM NF & EDM" (Dec 15, 2026, so
        # the dropdown entry + count fit one line) must keep the
        # same track ids, or Favorites/recent/index cache orphan.
        self.assertEqual(
            server.track_id("VGM NF & EDM/Disk Projects/song.mp3"),
            server.track_id("VGM Not Full & EDM/Disk Projects/song.mp3"))
        self.assertNotEqual(
            server.track_id("VGM NF & EDM/other.mp3"),
            server.track_id("VGM Not Full & EDM/song.mp3"))

    def test_track_id_survives_pviii_rename(self):
        # "PVII - C/S" -> "PVIII - C/S" (Dec 15, 2026, after the
        # Dads Other CDs merge) must keep the same track ids, or
        # Favorites/recent/index cache orphan.
        self.assertEqual(
            server.track_id("PVIII - S/01 Black Dog.mp3"),
            server.track_id("PVII - S/01 Black Dog.mp3"))
        self.assertEqual(
            server.track_id("PVIII - C/Kutless.flac"),
            server.track_id("PVII - C/Kutless.flac"))
        self.assertNotEqual(
            server.track_id("PVIII - C/song.mp3"),
            server.track_id("PVIII - S/song.mp3"))

    def test_track_id_survives_canonical_shelf_renames(self):
        # Dec 16, 2026: Andrew dropped the sort-forcing prefixes
        # so the canonical shelves file alphabetically, and moved
        # the loose Cellofourte "Awake and Alive" into PVIII - C.
        # Ids must survive or Favorites/recent/index cache orphan.
        for new, old in (
                ("Study Music XII.VIII", "00. Study Music XII.VIII"),
                ("Non Study Music - AI", "01. Non Study Music - AI"),
                ("Christmas Mix III", "Z. Christmas Mix III"),
                ("GGPS III", "Z2. GGP - Songz (1)")):
            self.assertEqual(
                server.track_id(new + "/song.mp3"),
                server.track_id(old + "/song.mp3"))
        self.assertEqual(
            server.track_id("PVIII - C/04 Awake and Alive (1).m4a"),
            server.track_id("04 Awake and Alive (1).m4a"))
        self.assertNotEqual(
            server.track_id("GGPS III/song.mp3"),
            server.track_id("Christmas Mix III/song.mp3"))
        # Jan 1, 2027: Glee Cast moved PVIII - S -> GGP.
        self.assertEqual(
            server.track_id(
                "GGPS III/GGP - Songz/"
                "Glee Cast - Run the World (Girls).m4a"),
            "da8384778e8d9891")
        self.assertEqual(
            server.track_id("GGPS III/GGP - Songz/02 409.mp3"),
            server.track_id(
                "Z2. GGP - Songz (1)/Z2. GGP - Songz/02 409.mp3"))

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
        # Unresolved labels are never displayed as the artist.
        self.assertEqual(
            server.resolve_artist("Christmas Mix", "Various Artists"),
            ("", True))
        self.assertEqual(
            server.resolve_artist("Christmas Mix", ""),
            ("", True))
        # Study shelf: playlist label resolves from album-artist, but
        # a generic album-artist (StudyMusic2) does not.
        self.assertEqual(
            server.resolve_artist("StudyMusic3", "George Winston"),
            ("George Winston", True))
        self.assertEqual(
            server.resolve_artist("StudyMusic3", "StudyMusic2"),
            ("", True))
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
            ("", True))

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

    def test_read_tags_stamped_art_hash(self):
        try:
            from mutagen.id3 import ID3, TIT2, APIC
        except ImportError:
            self.skipTest("mutagen not available")
        import hashlib
        eagle = b"fake-eagle-cover-bytes"
        genuine = b"genuine-cover-bytes"
        server.STAMPED_ART_HASHES.add(
            hashlib.sha256(eagle).hexdigest())
        try:
            for name, data, stamped in (
                    ("stamped.mp3", eagle, True),
                    ("genuine.mp3", genuine, False)):
                path = os.path.join(self.tmp, name)
                with open(path, "wb") as fh:
                    fh.write((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20)
                tags = ID3()
                tags.add(TIT2(encoding=3, text=name))
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3,
                              desc="Cover", data=data))
                tags.save(path)
                meta = server.read_tags({"path": path})
                self.assertTrue(meta["art"])
                self.assertEqual(bool(meta.get("stamped_art")), stamped)
        finally:
            server.STAMPED_ART_HASHES.discard(
                hashlib.sha256(eagle).hexdigest())

    def test_cache_usable_v1(self):
        track = {"mtime": 5, "size": 10}
        old_generic = {"mtime": 5, "size": 10,
                       "meta": {"artist": "Christmas Mix"}}
        old_normal = {"mtime": 5, "size": 10,
                      "meta": {"artist": "Pentatonix"}}
        new_generic = {"mtime": 5, "size": 10,
                       "meta": {"artist": "Pentatonix",
                                "generic_artist": True, "v": 4}}
        # Generic-labelled entries cached before v4 lack stamped-art
        # hash detection and must re-read.
        pre_v4_generic = {"mtime": 5, "size": 10,
                          "meta": {"artist": "Pentatonix",
                                   "generic_artist": True, "v": 3}}
        self.assertFalse(server.cache_usable(old_generic, track))
        old_study = {"mtime": 5, "size": 10,
                     "meta": {"artist": "StudyMusic3"}}
        self.assertFalse(server.cache_usable(old_study, track))
        self.assertTrue(server.cache_usable(old_normal, track))
        self.assertTrue(server.cache_usable(new_generic, track))
        self.assertFalse(server.cache_usable(pre_v4_generic, track))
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
        # Parenthetical album subtitles relax away in pass two
        # (Back to Titanic, Study eagle sweep Dec 15, 2026).
        titanic = [{"artistName": "James Horner",
                    "collectionName": "Back to Titanic (More Music "
                                      "from the Motion Picture)",
                    "artworkUrl100": "https://t/100x100bb.jpg"}]
        self.assertEqual(
            server.choose_artwork(titanic, "James Horner",
                                  album="Back to Titanic"),
            "https://t/600x600bb.jpg")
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
             "art": True, "embedded_art": True, "generic_artist": True,
             "stamped_art": True},
            {"id": "e", "artist": "Pentatonix", "album": "PTXmas",
             "art": False, "embedded_art": False,
             "generic_artist": False},
        ]
        # b borrows from a (feat. stripped, disc suffix ignored);
        # c has no donor album; d is stamped generic art so it is
        # never a donor, and e (same artist+album, no art) cannot
        # borrow from it. A stamped recipient whose real
        # artist+album resolved (f, the Black Dog case) does
        # borrow the sibling's real cover.
        tracks.append(
            {"id": "f", "artist": "Taylor Swift", "album": "Red",
             "art": True, "embedded_art": True, "generic_artist": True,
             "stamped_art": True})
        # g is generic-labelled but its embedded cover is genuine
        # (not hash-matched stamped art): it keeps its own cover
        # and may donate it, unlike d/f.
        tracks.append(
            {"id": "g", "artist": "Suno AI", "album": "Sessions",
             "art": True, "embedded_art": True, "generic_artist": True,
             "stamped_art": False})
        tracks.append(
            {"id": "h", "artist": "Suno AI", "album": "Sessions",
             "art": False, "embedded_art": False,
             "generic_artist": True, "stamped_art": True})
        self.assertEqual(server.apply_borrowed_art(tracks), 2)
        self.assertNotIn("art_from", tracks[6])
        self.assertNotIn("art_from", tracks[7])
        self.assertTrue(tracks[1]["art"])
        self.assertEqual(tracks[1]["art_from"], "a")
        self.assertFalse(tracks[2]["art"])
        self.assertFalse(tracks[4]["art"])
        self.assertEqual(tracks[5]["art_from"], "a")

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

    def test_vgm_art_key_mapping(self):
        # Andrew, Dec 16, 2026: VGM shelves had no art at all.
        # Tracks map by game/franchise to one shared fetched cover.
        def key(**kw):
            base = {"folder": "VGM NF & EDM", "title": "", "artist": "",
                    "filename": "", "subpath": "", "album": ""}
            base.update(kw); return server.vgm_art_key(base)
        self.assertEqual(key(
            title="Menu (Project M)", artist="A01",
            subpath="VGM NF & EDM/Disk Projects/super smash bros "
                    "brawl plus super smash bros brawl project m ost"),
            "project-m")
        self.assertEqual(key(folder="VGM - Full",
            title="Full Custom Soundtrack", artist="Project M"),
            "project-m")
        self.assertEqual(key(title="01 - Air Race (Track A)",
            artist="Deca Sports 3"), "deca-sports")
        self.assertEqual(key(folder="VGM - Full",
            title="Super Mario Galaxy 2 Original Soundtrack (2010)"),
            "mario-galaxy-2")
        self.assertEqual(key(title="Gusty Garden",
            artist="Super Mario Galaxy"), "mario-galaxy")
        self.assertEqual(key(
            title="Mario Kart 8 Deluxe OST: Hyrule Circuit"),
            "mario-kart-8")
        self.assertEqual(key(title="Cetus | House | NCS",
            artist="Lensko"), "lensko-cetus")
        self.assertEqual(key(folder="PVIII - S",
            title="Super Mario Galaxy"), "")
        a = server.enriched_art_path({"folder": "VGM - Full",
            "title": "Mario Kart Wii OST", "artist": "", "filename": "",
            "subpath": "", "album": "", "album_artist": ""})
        b = server.enriched_art_path({"folder": "VGM NF & EDM",
            "title": "MKW", "artist": "Toad_s Factory Outside",
            "filename": "", "subpath": "", "album": "",
            "album_artist": ""})
        self.assertEqual(a, b)
        self.assertTrue(a.endswith("vgm-mario-kart-wii.jpg"))
    def test_compilation_album_art_and_overrides(self):
        # Various-artist compilation sleeves are not album art
        # (Andrew, Dec 16, 2026: Promo Only Hero, KISA 3 A.M.).
        for album in ("Promo Only: Modern Rock Radio, May 2010",
                      "KISA, Volume 8: Fresh Music",
                      "Now That\u2019s What I Call Music! 32",
                      "WOW Hits 2015", "Bravo Hits 73",
                      "Radio 538: Hitzone 52",
                      "X 2005: 17 Christian Rock Hits!",
                      "The Essential Pop Sampler",
                      "Now Best - That's What I Call Music!",
                      "Concrete Approved: March Sampler 2007",
                      "From Under The Cork Tree - Album Sampler"):
            self.assertTrue(server.is_compilation_album(album), album)
        # An artist's own hits/collection/soundtrack covers and
        # ordinary albums (Kutless Believer) are real art.
        for album in ("Greatest Hits", "Believer",
                      "Alice in Chains Greatest Hits",
                      "Forrest Gump: The Soundtrack",
                      "The Beginning: A Kutless Anthology"):
            self.assertFalse(server.is_compilation_album(album), album)
        hero = server.DISPLAY_OVERRIDES[("PVIII - C", "01 Hero.m4a")]
        self.assertEqual(hero["album"], "Awake")
        self.assertTrue(hero["replace_art"])
        am = server.DISPLAY_OVERRIDES[("PVIII - S", "03 3 am.m4a")]
        self.assertEqual(am["album"], "Yourself or Someone Like You")
        self.assertTrue(am["replace_art"])
        # Compilation tracks key art by song, never by sleeve;
        # curated canonical albums key by artist+album.
        comp = {"artist": "Someone", "album_artist": "",
                "album": "Promo Only: Country Radio, July 2009",
                "title": "Song", "compilation_album": True}
        song = dict(comp, album="")
        self.assertEqual(server.enriched_art_path(comp),
                         server.enriched_art_path(song))
        self.assertNotEqual(
            server.enriched_art_path(
                {"artist": "Skillet", "album_artist": "Skillet",
                 "album": "Awake", "title": "Hero",
                 "compilation_album": True, "replace_art": True}),
            server.enriched_art_path(
                {"artist": "Skillet", "album_artist": "Skillet",
                 "album": "", "title": "Hero"}))
        # Public payload hides the compilation name and busts the
        # day-long art cache; canonical/ordinary albums stay.
        out = server.public_track(comp)
        self.assertEqual(out["album"], "")
        # c1 = real art pending, c2 = fetched real art cached
        # (v1.2.98); either busts the placeholder/sleeve cache.
        self.assertIn(out["art_v"], ("c1", "c2"))
        out = server.public_track(
            {"artist": "Skillet", "album": "Awake",
             "album_artist": "Skillet", "compilation_album": True,
             "replace_art": True})
        self.assertEqual(out["album"], "Awake")
        self.assertIn(out["art_v"], ("c1", "c2"))
        # embedded_art: an ordinary album wearing its own
        # embedded cover needs no cache-buster, whatever the
        # live .art-cache happens to hold for it (the fetched
        # Believer cover landing there flipped this to c2).
        out = server.public_track(
            {"artist": "Kutless", "album": "Believer",
             "album_artist": "", "art": True,
             "embedded_art": True})
        self.assertEqual(out["album"], "Believer")
        self.assertEqual(out["art_v"], "")
        # A compilation sleeve never donates art; a canonical-
        # album recipient can borrow a sibling's real cover.
        tracks = [
            {"id": "donor", "artist": "Skillet", "album": "Awake",
             "art": True, "embedded_art": True},
            {"id": "hero", "artist": "Skillet", "album": "Awake",
             "art": True, "embedded_art": True,
             "compilation_album": True, "replace_art": True},
            {"id": "compdonor", "artist": "Someone",
             "album": "Promo Only: Country Radio, July 2009",
             "art": True, "embedded_art": True,
             "compilation_album": True},
            {"id": "comprecip", "artist": "Someone",
             "album": "Promo Only: Country Radio, July 2009",
             "art": False, "embedded_art": False,
             "compilation_album": True},
        ]
        self.assertEqual(server.apply_borrowed_art(tracks), 1)
        self.assertEqual(tracks[1]["art_from"], "donor")
        self.assertNotIn("art_from", tracks[3])
        # Cached override entries from before v6 re-read so the
        # canonical album/replace_art actually apply.
        track = {"mtime": 5, "size": 10, "folder": "PVIII - C",
                 "filename": "01 Hero.m4a"}
        self.assertFalse(server.cache_usable(
            {"mtime": 5, "size": 10,
             "meta": {"artist": "Skillet", "v": 5}}, track))
        self.assertTrue(server.cache_usable(
            {"mtime": 5, "size": 10,
             "meta": dict(hero, v=6)}, track))

    def test_nonstudymusicnotai_stamp(self):
        # PVIII shelves (renamed from PVII Dec 15, 2026): "NonStudyMusicNotAI" artist + "NonStudyMusic"
        # album + eagle cover (Dec 15, 2026 screenshots).
        self.assertTrue(server.is_generic_artist("NonStudyMusicNotAI"))
        self.assertTrue(server.is_generic_artist("Non Study Music Not AI"))
        self.assertTrue(server.is_generic_artist("NonStudyMusicAI"))
        self.assertTrue(server.is_generic_album("NonStudyMusic"))
        self.assertEqual(
            server.resolve_artist("NonStudyMusicNotAI",
                                  "The Buffalo Touch"),
            ("The Buffalo Touch", True))
        self.assertEqual(
            server.resolve_artist("NonStudyMusicNotAI", ""),
            ("", True))
        # Curated overrides for the tracks with no surviving artist.
        beach = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "01 Beach Boys (feat. Mike Love & Bru.mp3")]
        self.assertEqual(beach["artist"], "LOCASH")
        dog = server.DISPLAY_OVERRIDES[("PVIII - S", "01 Black Dog.mp3")]
        self.assertEqual(dog["title"], "Black Dog")
        self.assertEqual(dog["album"], "Led Zeppelin IV")
        # Wonder OST: filename parses as "OST 2" by "Super
        # Mario Wonder"; the override names it properly, and a
        # cache entry predating the override is unusable.
        wonder = server.DISPLAY_OVERRIDES[
            ("VGM - Full", "Super Mario Wonder - OST 2.mp3")]
        self.assertEqual(wonder["title"],
                         "Super Mario Bros. Wonder OST")
        self.assertEqual(wonder["artist"], "Nintendo")
        # Go Vacation curated cover (Andrew-supplied box art,
        # Dec 16, 2026): pattern-matched, so the merged OST
        # gets its cover whatever AGY names the file, and
        # unrelated tracks never match.
        for fname in ("Go Vacation OST.opus",
                      "Go Vacation VGM Soundtrack.mp3",
                      "go_vacation-ost.flac"):
            path = server.curated_art_path({"filename": fname})
            self.assertTrue(path and path.endswith("go-vacation.jpg"),
                            fname)
        self.assertTrue(server.curated_art_path(
            {"filename": "Hello My Holiday.mp3",
             "album": "Go Vacation"}).endswith("go-vacation.jpg"))
        self.assertIsNone(server.curated_art_path(
            {"filename": "Vacation.mp3", "title": "Vacation",
             "album": "Greatest Hits"}))
        wtrack = {"mtime": 1, "size": 2, "folder": "VGM - Full",
                  "filename": "Super Mario Wonder - OST 2.mp3"}
        stale = {"mtime": 1, "size": 2, "meta": {
            "v": 5, "title": "OST 2", "artist": "Super Mario Wonder"}}
        self.assertFalse(server.cache_usable(stale, wtrack))
        fresh = {"mtime": 1, "size": 2, "meta": {
            "v": 5, "title": "Super Mario Bros. Wonder OST",
            "artist": "Nintendo"}}
        self.assertTrue(server.cache_usable(fresh, wtrack))
        # Wii Sports Resort OST: Andrew-supplied Wuhu Island
        # cover (curated, wins over fetched/embedded art) and a
        # proper display title instead of "Mix by
        # audio-joiner.com" with the composer repeated.
        resort = server.DISPLAY_OVERRIDES[
            ("VGM - Full", "Wii Sports Resort OST.mp3")]
        self.assertEqual(resort["title"], "Wii Sports Resort OST")
        self.assertEqual(resort["artist"], "Ryo Nagamatsu")
        rtrack = {"folder": "VGM - Full",
                  "filename": "Wii Sports Resort OST.mp3",
                  "title": resort["title"], "artist": resort["artist"],
                  "album": resort["album"], "art": True}
        self.assertTrue(server.curated_art_path(rtrack).endswith(
            "covers/wii-sports-resort.jpg"))
        rout = server.public_track(rtrack)
        self.assertTrue(rout["art"])
        self.assertEqual(rout["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        # George Winston Forest tracks whose titles can never
        # exact-match iTunes (Snowman suite prefix, "Tramarack"
        # typo) get the album named, so art lookup keys by
        # artist+album and all four share one cached cover.
        forest_paths = set()
        for name in ("01 Tramarack Pines.m4a",
                     "10 Walking in the Air.m4a",
                     "11 Building the Snowman.m4a",
                     "12 The Snowman's Music Box Dance.m4a"):
            override = server.DISPLAY_OVERRIDES[
                ("Study Music XII.VIII", name)]
            self.assertEqual(override["album"], "Forest")
            self.assertTrue(override["generic_artist"])
            forest_paths.add(server.enriched_art_path(
                {"artist": "George Winston",
                 "album_artist": override["album_artist"],
                 "album": override["album"], "title": name}))
        self.assertEqual(len(forest_paths), 1)
        # Stamped covers (hash-matched) are suppressed everywhere,
        # Study shelf included (Dec 15, 2026 eagle-wall sweep);
        # a generic-labelled track with a genuine cover is not.
        self.assertTrue(server.stamped_art_suppressed(
            {"stamped_art": True, "folder": "PVIII - S"}))
        self.assertTrue(server.stamped_art_suppressed(
            {"stamped_art": True,
             "folder": "Study Music XII.VIII"}))
        self.assertFalse(server.stamped_art_suppressed(
            {"generic_artist": True, "stamped_art": False,
             "folder": "Study Music XII.VIII"}))
        # Horner Back to Titanic overrides share one art cache key.
        horner_paths = set()
        for name in ("03 Alexander's Ragtime Band.m4a",
                     "10 Shore Never Reached.m4a"):
            override = server.DISPLAY_OVERRIDES[
                ("Study Music XII.VIII", name)]
            self.assertEqual(override["album"], "Back to Titanic")
            horner_paths.add(server.enriched_art_path(
                {"artist": "James Horner",
                 "album_artist": override["album_artist"],
                 "album": override["album"], "title": name}))
        self.assertEqual(len(horner_paths), 1)
        # Public payload never leaks the label.
        out = server.public_track(
            {"artist": "NonStudyMusicNotAI", "album": "NonStudyMusic",
             "album_artist": "StudyMusic2"})
        self.assertEqual(out["artist"], "")
        self.assertEqual(out["album"], "")
        self.assertEqual(out["album_artist"], "")

    def test_alphabetical_every_view(self):
        # Visible-title A-Z on every page: "The ..." under T,
        # numbers natural, case/accent-insensitive.
        tracks = [
            {"title": "The Train Kept A Rollin'", "artist": "Led Zeppelin",
             "folder": "PVII - S", "rel": "PVII - S/01 Black Dog.mp3",
             "filename": "01 Black Dog.mp3"},
            {"title": "Beer With My Friends", "artist": "Kenny Chesney",
             "folder": "PVII - S", "rel": "PVII - S/01 Beer.mp3",
             "filename": "01 Beer.mp3"},
            {"title": "21 Guns", "artist": "Green Day",
             "folder": "PVII - S", "rel": "x", "filename": "x"},
            {"title": "100 Years", "artist": "Five for Fighting",
             "folder": "PVII - S", "rel": "y", "filename": "y"},
            {"title": "apple bottom jeans", "artist": "",
             "folder": "PVII - S", "rel": "z", "filename": "z"},
            {"title": "\u30c9\u30eb\u30d4\u30c3\u30af", "artist": "Nintendo",
             "folder": "PVII - S", "rel": "j", "filename": "j"},
            {"title": "Black Dog", "artist": "Led Zeppelin",
             "folder": "PVII - S", "rel": "PVII - S/01 Black Dog.mp3",
             "filename": "01 Black Dog.mp3"},
        ]
        ordered = [t["title"] for t in sorted(
            tracks, key=server.title_sort_key)]
        self.assertEqual(ordered, [
            "21 Guns", "100 Years", "apple bottom jeans",
            "Beer With My Friends", "Black Dog",
            "The Train Kept A Rollin\'", "\u30c9\u30eb\u30d4\u30c3\u30af"])
        # filtered() (All / folder / search / queue ids) sorts too.
        saved = (server.TRACKS, server.ORDER)
        try:
            server.TRACKS = {str(i): dict(t, id=str(i), album="")
                             for i, t in enumerate(tracks)}
            server.ORDER = list(server.TRACKS)
            titles = [t["title"] for t in server.filtered("", "PVII - S")]
            self.assertEqual(titles, ordered)
            titles = [t["title"] for t in server.filtered("black", "")]
            self.assertEqual(titles, ["Black Dog"])
            # Title-only search (Dec 19, 2026): the artist name
            # alone finds nothing.
            self.assertEqual(server.filtered("led", ""), [])
        finally:
            server.TRACKS, server.ORDER = saved

    def test_choose_artwork_relaxed_second_pass(self):
        # Edition dressing and comma/& artist joins match on the
        # relaxed pass; a different album/song still never does.
        results = [{"artistName": "Kenny Chesney & Old Dominion",
                    "collectionName": "Beer With My Friends - Single",
                    "trackName": "Beer With My Friends",
                    "artworkUrl100": "https://k/100x100bb.jpg"}]
        self.assertEqual(
            server.choose_artwork(
                results, "Kenny Chesney, Old Dominion",
                album="Beer With My Friends"),
            "https://k/600x600bb.jpg")
        self.assertEqual(
            server.choose_artwork(results, "Kenny Chesney",
                                  album="No Shoes, No Shirt"),
            "")
        deluxe = [{"artistName": "Mariah Carey",
                   "collectionName": "Merry Christmas (Deluxe Edition)",
                   "artworkUrl100": "https://d/100x100bb.jpg"}]
        self.assertEqual(
            server.choose_artwork(deluxe, "Mariah Carey",
                                  album="Merry Christmas"),
            "https://d/600x600bb.jpg")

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
        # Search queue ids (v1.2.13): /api/ids honors q exactly like
        # /api/tracks, so tapping a search result queues the search
        # results themselves, in the same A-Z order.
        status, _, body = self.get("/api/ids?q=test+song")
        ids_data = json.loads(body)
        self.assertEqual(ids_data["total"], 1)
        self.assertEqual(ids_data["ids"], [data["tracks"][0]["id"]])
        status, _, body = self.get("/api/ids?q=test")
        self.assertEqual(json.loads(body)["total"], 1)

    def test_search_folds_apostrophes(self):
        # Andrew, Dec 15, 2026: searching "You\u2019re" (iOS curly
        # apostrophe) hid MercyMe's "You're to Blame" (straight
        # apostrophe in the tag, "You_re" in the filename). Every
        # spelling must find it, and curly-tagged titles must be
        # findable with a straight apostrophe too.
        tracks = [
            {"title": "You're to Blame", "artist": "MercyMe",
             "album": "Coming Up to Breathe", "folder": "Dads Other CDs",
             "rel": "Dads Other CDs/05 You_re To Blame.flac",
             "filename": "05 You_re To Blame.flac"},
            {"title": "Andy You\u2019re a Star", "artist": "The Killers",
             "album": "Hot Fuss", "folder": "PVII - S",
             "rel": "PVII - S/Andy.flac", "filename": "Andy.flac"},
        ]
        saved = (server.TRACKS, server.ORDER)
        try:
            server.TRACKS = {str(i): dict(t, id=str(i))
                             for i, t in enumerate(tracks)}
            server.ORDER = list(server.TRACKS)
            for q in ("You\u2019re", "You're", "youre", "you_re",
                      "You\u2019re to Blame", "youre to blame"):
                titles = [t["title"] for t in server.filtered(q, "")]
                self.assertIn("You're to Blame", titles, q)
            titles = [t["title"] for t in server.filtered("you're", "")]
            self.assertIn("Andy You\u2019re a Star", titles)
            self.assertEqual(server.norm_search("You\u2019re"), "youre")
            self.assertEqual(server.norm_search("You're"), "youre")
            self.assertEqual(server.norm_search("You_re"), "youre")
        finally:
            server.TRACKS, server.ORDER = saved

    def test_search_title_only_not_album(self):
        # Andrew, Dec 19, 2026: searching "youre" listed every
        # Kutless track from the album "To Know That You're
        # Alive" (Complete, Dying to Become, Loud, ...) even
        # though none of their titles contain "youre". Search
        # matches the title only -- album, artist, filename and
        # folder never make a track a result.
        tracks = [
            {"title": "Complete", "artist": "Kutless",
             "album": "To Know That You're Alive",
             "folder": "PVIII - C", "rel": "PVIII - C/Complete.mp3",
             "filename": "Complete.mp3"},
            {"title": "Dying to Become", "artist": "Kutless",
             "album": "To Know That You're Alive",
             "folder": "PVIII - C", "rel": "PVIII - C/Dying.mp3",
             "filename": "Dying.mp3"},
            {"title": "You're to Blame", "artist": "MercyMe",
             "album": "Coming Up to Breathe", "folder": "PVIII - C",
             "rel": "PVIII - C/Blame.flac", "filename": "Blame.flac"},
            {"title": "You", "artist": "Kutless",
             "album": "To Know That You're Alive",
             "folder": "PVIII - C", "rel": "PVIII - C/You.mp3",
             "filename": "You.mp3"},
        ]
        saved = (server.TRACKS, server.ORDER)
        try:
            server.TRACKS = {str(i): dict(t, id=str(i))
                             for i, t in enumerate(tracks)}
            server.ORDER = list(server.TRACKS)
            titles = [t["title"]
                      for t in server.filtered("youre", "")]
            self.assertEqual(titles, ["You're to Blame"])
            # Album-only and artist-only queries find nothing.
            self.assertEqual(server.filtered("alive", ""), [])
            self.assertEqual(server.filtered("kutless", ""), [])
            self.assertEqual(server.filtered("mercyme", ""), [])
            # Title words still find their tracks.
            titles = [t["title"]
                      for t in server.filtered("dying", "")]
            self.assertEqual(titles, ["Dying to Become"])
        finally:
            server.TRACKS, server.ORDER = saved

    def test_search_forgives_typos(self):
        # Andrew, Dec 15, 2026: searched "torrero" and got
        # "Nothing matches" -- the Goose song is "Torero" (one r).
        # Exact search stays exact; only when it finds nothing
        # does the typo pass run, and the UI says so.
        tracks = [
            {"title": "Torero", "artist": "Goose",
             "album": "BIG MODERN!", "folder": "PVIII - S",
             "rel": "PVIII - S/08 Torero.m4a",
             "filename": "08 Torero.m4a"},
            {"title": "Black Dog", "artist": "Led Zeppelin",
             "album": "Led Zeppelin IV", "folder": "PVIII - S",
             "rel": "PVIII - S/01 Black Dog.mp3",
             "filename": "01 Black Dog.mp3"},
            {"title": "Hello", "artist": "Adele",
             "album": "25", "folder": "PVIII - S",
             "rel": "PVIII - S/Hello.m4a",
             "filename": "Hello.m4a"},
        ]
        saved = (server.TRACKS, server.ORDER)
        try:
            server.TRACKS = {str(i): dict(t, id=str(i))
                             for i, t in enumerate(tracks)}
            server.ORDER = list(server.TRACKS)
            for q in ("torrero", "torero",
                      "toerro", "toreroo"):
                titles = [t["title"]
                          for t in server.filtered(q, "")]
                self.assertEqual(titles, ["Torero"], q)
            self.assertEqual(
                [t["title"] for t in server.filtered("blak dog", "")],
                ["Black Dog"])
            self.assertEqual(
                [t["title"] for t in server.filtered("helllo", "")],
                ["Hello"])
            # Exact hits are never broadened by the typo pass,
            # nonsense still finds nothing, short words don't fuzz.
            out, fuzzy = server.filtered("torero", "",
                                         return_fuzzy=True)
            self.assertFalse(fuzzy)
            out, fuzzy = server.filtered("torrero", "",
                                         return_fuzzy=True)
            self.assertTrue(fuzzy)
            self.assertEqual(server.filtered("zxqw", ""), [])
            self.assertEqual(server.filtered("cat", ""), [])
        finally:
            server.TRACKS, server.ORDER = saved

    def test_search_ranks_closest_first(self):
        # Andrew, Dec 16, 2026: searching "project m" buried the
        # Project M tracks under Project 86 songs -- results were
        # alphabetical, and "m" substring-matched every haystack.
        # Search now ranks by closeness (phrase, whole words),
        # A-Z tie-break; static lists stay A-Z. Title-only since
        # Dec 19, 2026: artist/album matches are not results.
        tracks = [
            {"title": "Normandy", "artist": "Project 86",
             "album": "Rival Factions", "folder": "PVIII - C",
             "rel": "PVIII - C/Normandy.mp3",
             "filename": "Normandy.mp3"},
            {"title": "Project M - Full Custom Soundtrack",
             "artist": "Project M Development Team / Nintendo",
             "album": "", "folder": "VGM NF & EDM",
             "rel": "VGM NF & EDM/Project M.mp3",
             "filename": "Project M - Full Custom.mp3"},
            {"title": "Multi Man Melee 2 (Melee)",
             "artist": "Project M / Nintendo",
             "album": "", "folder": "VGM NF & EDM",
             "rel": "VGM NF & EDM/Multi Man.mp3",
             "filename": "Multi Man Melee 2.mp3"},
            {"title": "Hello", "artist": "Adele", "album": "25",
             "folder": "PVIII - S", "rel": "PVIII - S/Hello.m4a",
             "filename": "Hello.m4a"},
            {"title": "Say Hello Wave Goodbye", "artist": "Soft Cell",
             "album": "", "folder": "PVIII - S",
             "rel": "PVIII - S/Say Hello.mp3",
             "filename": "Say Hello.mp3"},
        ]
        saved = (server.TRACKS, server.ORDER)
        try:
            server.TRACKS = {str(i): dict(t, id=str(i))
                             for i, t in enumerate(tracks)}
            server.ORDER = list(server.TRACKS)
            titles = [t["title"]
                      for t in server.filtered("project m", "")]
            # Only the title match survives: Normandy (Project 86
            # artist) and Multi Man Melee 2 (Project M artist)
            # matched on artist alone, which no longer counts.
            self.assertEqual(
                titles, ["Project M - Full Custom Soundtrack"])
            # Exact title beats the same word buried in a title.
            titles = [t["title"]
                      for t in server.filtered("hello", "")]
            self.assertEqual(titles, ["Hello",
                                      "Say Hello Wave Goodbye"])
            # No query: static list stays alphabetical.
            titles = [t["title"] for t in server.filtered("", "")]
            self.assertEqual(titles, sorted(titles,
                                            key=str.lower))
        finally:
            server.TRACKS, server.ORDER = saved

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

    def test_stream_url_cache_busts_on_file_replace(self):
        # v1.2.72 (Andrew, Dec 16, 2026): Crisp Climb Castle stayed
        # quiet after an in-place volume fix -- stream URL was the
        # bare track id, so the browser hour-cache and the session
        # blob cache served the old bytes. public_track must carry
        # mtime and the client must version stream URLs/blob keys
        # by size+mtime.
        track = [t for t in server.TRACKS.values()
                 if t["ext"] == ".mp3"][0]
        pub = server.public_track(track)
        self.assertEqual(pub["mtime"], track["mtime"])
        self.assertEqual(pub["size"], track["size"])
        status, _, body = self.get(
            f"/api/stream/{track['id']}?v={pub['size']}-{pub['mtime']}",
            {"Range": "bytes=0-9"})
        self.assertEqual(status, 206)
        self.assertEqual(len(body), 10)
        with open(os.path.join(server.PUBLIC, "index.html"),
                  encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("function streamUrl(t)", html)
        self.assertIn("function blobKey(t)", html)
        self.assertNotIn("'api/stream/'+t.id)", html)
        self.assertNotIn("blobCache.get(t.id)", html)

    def test_cached_transcode_serves_range_with_length(self):
        # v1.2.22 (Andrew, Dec 16, 2026): Opus/Ogg/WMA used to pipe
        # live from ffmpeg -- no Content-Length, iOS duration
        # "-:--", and stall recovery restarted the song from 0.
        # A cached transcode must serve as a seekable MP3 file.
        src = os.path.join(self.tmp, "Clip.opus")
        with open(src, "wb") as fh:
            fh.write(b"opus-bytes")
        track = {"id": "testopus00000001", "path": src, "ext": ".opus"}
        old_dir = server.TRANSCODE_CACHE_DIR
        server.TRANSCODE_CACHE_DIR = os.path.join(self.tmp, "tcache")
        os.makedirs(server.TRANSCODE_CACHE_DIR, exist_ok=True)
        dest = server.transcode_cache_path(track)
        with open(dest, "wb") as fh:
            fh.write(b"\xff\xfb" + b"\x01" * 9998)
        server.TRACKS[track["id"]] = track
        try:
            status, headers, body = self.get(
                f"/api/stream/{track['id']}", {"Range": "bytes=100-199"})
            self.assertEqual(status, 206)
            self.assertEqual(len(body), 100)
            self.assertEqual(headers["Content-Range"],
                             "bytes 100-199/10000")
            self.assertEqual(headers["Content-Type"], "audio/mpeg")
            self.assertEqual(headers["Accept-Ranges"], "bytes")
        finally:
            del server.TRACKS[track["id"]]
            server.TRANSCODE_CACHE_DIR = old_dir

    def test_unknown_and_traversal_404(self):
        for path in ("/api/stream/nope", "/api/track/..%2f..%2fetc",
                     "/api/art/nope", "/nope"):
            status, _, _ = self.get(path)
            self.assertEqual(status, 404, path)

    def test_range_into_building_transcode_waits_for_cache(self):
        # v1.3.2 (Andrew, Dec 31, 2026): This Is Love (FLAC,
        # first play) showed 0:40 of 3:20 and stall recovery
        # restarted it -- the live pipe ignores Range. A
        # mid-song Range into a still-building transcode must
        # wait for the cache file and answer exactly.
        self.assertIn(".flac", server.WARM_TRANSCODE_EXTS)
        self.assertIn(".wav", server.WARM_TRANSCODE_EXTS)
        src = os.path.join(self.tmp, "This Is Love.flac")
        with open(src, "wb") as fh:
            fh.write(b"flac-bytes")
        track = {"id": "testflac00000001", "path": src,
                 "ext": ".flac", "duration": 200.5}
        old_dir = server.TRANSCODE_CACHE_DIR
        old_build = server.build_transcode
        server.TRANSCODE_CACHE_DIR = os.path.join(self.tmp, "tcache2")
        os.makedirs(server.TRANSCODE_CACHE_DIR, exist_ok=True)
        def slow_build(tr, dest, bitrate="192k"):
            import time as _t
            _t.sleep(0.3)
            with open(dest, "wb") as fh:
                fh.write(b"\xff\xfb" + b"\x02" * 9998)
            return True
        server.build_transcode = slow_build
        server.TRACKS[track["id"]] = track
        try:
            status, headers, body = self.get(
                f"/api/stream/{track['id']}",
                {"Range": "bytes=100-199"})
            self.assertEqual(status, 206)
            self.assertEqual(len(body), 100)
            self.assertEqual(headers["Content-Range"],
                             "bytes 100-199/10000")
            self.assertEqual(headers["Accept-Ranges"], "bytes")
        finally:
            del server.TRACKS[track["id"]]
            server.TRANSCODE_CACHE_DIR = old_dir
            server.build_transcode = old_build

    def test_library_duration_wins_over_pipe_estimate(self):
        # v1.3.2: player/seek/Media Session duration comes from
        # knownDuration(); the library wins when the element
        # under-reports (pipe buffered-so-far), stall recovery
        # and scrub reload at the spot instead of clamping.
        with open(os.path.join(server.PUBLIC, "index.html"),
                  encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("el < lib * 0.9", html)
        self.assertIn("function reloadAt(pos)", html)
        self.assertIn("reloadAt(pos);", html)
        self.assertIn("reloadAt(target);", html)
        self.assertIn("commitSeek(e.seekTime)", html)
        self.assertNotIn(
            "if (pos > 1 && isFinite(audio.duration)) "
            "audio.currentTime=pos;", html)
        # Execute knownDuration() itself against both reported
        # cases (Dec 31, 2026): This Is Love element 40s vs
        # library 200.5s, Yanking Out My Heart element 139s
        # (2:19, -1:17 remaining) vs library 216s (3:36). The
        # library must win both; a cache file's element
        # duration and loop tracks keep the element's word.
        import re as _re
        import shutil as _shutil
        import subprocess as _sp
        node = _shutil.which("node")
        if node:
            fn = _re.search(r"function knownDuration\(\)\{.*?\n\}",
                            html, _re.S).group(0)
            script = (
                "let audio={duration:0}, current=null;\n" + fn + """
const cases=[
 [40,200.5,false,200.5],[139,216,false,216],
 [Infinity,216,false,216],[215.97,216,false,215.97],
 [1800,86400,true,1800],[NaN,0,false,0]];
let fail=0;
for(const [el,lib,loop,want] of cases){
  audio.duration=el; current={duration:lib,loop};
  const got=knownDuration();
  if(got!==want){console.log('FAIL',el,lib,loop,got,want);fail++;}
}
process.exit(fail);
""")
            proc = _sp.run([node, "-e", script],
                           capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stdout)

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
        self.assertIn(b"blobCache.get(blobKey(t))", body)
        self.assertIn(b"pendingPlay", body)
        self.assertIn(b"tryPlay", body)
        self.assertIn(b"on('nexttrack'", body)
        self.assertIn(b"on('previoustrack'", body)
        # v1.3.3 (Andrew Dec 31, 2026): shuffle Previous pops the
        # actual play-history stack, never queuePos-1 shelf order;
        # button, Media Session and remote command share it.
        self.assertIn(b"let playHistory = [], playForward = []", body)
        self.assertIn(b"function previousTrack()", body)
        self.assertIn(b"const t = playHistory.pop()", body)
        self.assertIn(b"previousTrack(); };", body)
        self.assertNotIn(b"else playAt(queuePos-1)", body)
        self.assertNotIn(b"else playAt(queuePos - 1)", body)
        # Watch controls (v1.2.20): iOS prefers the +-10s seek pair
        # over previous/next in compact controls when both are
        # registered, and can ignore handlers bound before the
        # element becomes Now Playing -- so seekbackward/forward
        # are explicitly cleared, seekto (scrubber) stays, and
        # binding re-runs on every 'playing' event.
        self.assertIn(b"on('seekbackward', null)", body)
        self.assertIn(b"on('seekforward', null)", body)
        self.assertIn(b"on('seekto'", body)
        self.assertNotIn(b"seekOffset", body)
        self.assertIn(b"function bindMediaSession()", body)
        self.assertIn(b"audio.addEventListener('playing', bindMediaSession)",
                      body)
        self.assertIn(b"recoverStall", body)
        # Duration/restart (v1.2.22): known-duration fallback for
        # the player/lock screen, premature-'ended' recovery, and
        # the watchdog must not false-fire when iOS throttles
        # timers screen-off while the clock still advances.
        self.assertIn(b"function knownDuration()", body)
        self.assertIn(b"audio.currentTime < dur - 5", body)
        self.assertIn(b"Math.abs(audio.currentTime - lastTime) > 0.25", body)
        # Scrub time (v1.2.25): dragging the seek bar previews the
        # target in the elapsed label live and commits on release;
        # timeupdate must not stomp the preview/thumb back to the
        # old clock (scrubbing 15:44 -> 13:22 still read 15:44).
        self.assertIn(b"let scrubbing = false", body)
        self.assertIn(b"function previewSeek()", body)
        self.assertIn(b"$('cur').textContent = fmt(scrubTarget)", body)
        self.assertIn(b"if (scrubbing) return;", body)
        self.assertIn(b"seekEl.addEventListener('input', previewSeek)", body)
        self.assertIn(b"seekEl.addEventListener('change'", body)
        self.assertIn(b"audio.currentTime = Math.min(target, audio.duration)",
                      body)
        self.assertIn(b"seekEl.addEventListener('pointercancel'", body)
        self.assertIn(b"seekEl.addEventListener('pointerup'", body)
        self.assertIn(b"audio.addEventListener('seeked'", body)
        # Hover scrub preview (v1.2.87; v1.2.88 timestamp only,
        # no +/- delta, plus live track split): mouse/pen hover
        # floats the timestamp at the cursor with a ghost marker;
        # touch gets no tooltip, click seek unchanged. Left of
        # the hover/hold/drag point is default pink, right is
        # the same pink grayed, repainted via --seek-split.
        self.assertIn(b'id="seekTip"', body)
        self.assertIn(b'id="seekGhost"', body)
        self.assertIn(b"function showSeekTip(clientX)", body)
        self.assertIn(b"seekTip.textContent = fmt(target)", body)
        self.assertNotIn(b"dTxt", body)
        self.assertNotIn(b"<small>' + dTxt", body)
        self.assertIn(b"function paintSeekSplit(ratio)", body)
        self.assertIn(b"--seek-split", body)
        self.assertIn(b"rgba(255,93,162,.30)", body)
        self.assertNotIn(b"paintSeekSplit(seekHoverRatio(e.clientX))", body)
        self.assertIn(b"e.pointerType === 'touch'", body)
        self.assertIn(b"seekEl.addEventListener('pointermove'", body)
        self.assertIn(b"seekEl.addEventListener('pointerleave', hideSeekTip)", body)
        # Stable scrub (v1.2.92, Andrew Dec 27, 2026): numbers
        # flashed around 9-10 min while barely moving. 10000 slider
        # steps (not 1000), one stable target with a pixel deadband
        # drives label/split/tooltip, pointermove never repaints
        # from the raw pointer while scrubbing, duration freezes at
        # scrub start, release commits the displayed second, and
        # arrow keys seek +-5s (Shift 30s) since a native step is
        # now 0.01%.
        self.assertIn(b'max="10000"', body)
        self.assertNotIn(b'max="1000"', body)
        self.assertIn(b"const SEEK_MAX = 10000", body)
        self.assertIn(b"function scrubDeadband(dur, pointerType)", body)
        self.assertIn(b"function stableTarget(raw, dur, prev, deadband)", body)
        self.assertIn(b"paintSeekSplit(scrubTarget / dur)", body)
        self.assertIn(b"const dur = scrubDur || knownDuration()", body)
        self.assertIn(b"if (scrubbing || e.pointerType === 'touch') return;",
                      body)
        self.assertIn(b"function commitSeek(target)", body)
        self.assertIn(b"seekEl.addEventListener('keydown'", body)
        self.assertIn(b"e.shiftKey ? 30 : 5", body)
        # Next-song loading percent (v1.2.26): tapping a song loads
        # it in the background with a visible percent while the
        # current song keeps playing; at 100% the pill disappears
        # and playback switches. A newer tap / Next / Previous /
        # pause supersedes the pending load, and the current song
        # ending mid-load must not auto-advance past the tap.
        self.assertIn(b'id="nextLoad"', body)
        self.assertIn(b"function loadThenPlay(t, data)", body)
        self.assertIn(b"function showNextLoad(t, pct, verb)", body)
        self.assertIn(b"function cancelPendingLoad(keepTap)", body)
        self.assertIn(b"r.body.getReader()", body)
        self.assertIn(b"Math.min(99, 100 * received / total)",
                      body)
        self.assertIn(b"showNextLoad(t, 100)", body)
        self.assertIn(b"if (pendingLoad) return;", body)
        self.assertIn(b"loadThenPlay(t, data);", body)
        # No iOS text inflation (v1.2.85): Safari autosized text
        # ~1.6x with normal layout boxes; pin scaling + titles.
        self.assertIn(b"-webkit-text-size-adjust:100%", body)
        self.assertIn(b"text-size-adjust:100%", body)
        self.assertIn(b".title { font-size:16px;", body)
        self.assertIn(b"#nowTitle { font-size:16px;", body)
        # Mac Pixel Buds resume (v1.2.86, Andrew Dec 24, 2026):
        # system pause keeps intent, watchdog never gives up,
        # state persists across tab discard, focus/devicechange
        # are return paths.
        self.assertIn(b"function markExplicitPause()", body)
        self.assertIn(b"systemPaused = true", body)
        self.assertIn(b"playRetries % 10 === 0", body)
        self.assertNotIn(b"else pendingPlay = false;", body)
        self.assertIn(b"jukebox-playback", body)
        self.assertIn(b"async function restorePlayback()", body)
        self.assertIn(b"api/resume", body)
        self.assertIn(b"Ready where you left off at ", body)
        # Seek-before-play gate (v1.2.95, Andrew Dec 28, 2026):
        # tapping play before loadedmetadata used to start the
        # song at 0:00, then cut to the resume spot. The #t=
        # fragment loads at the spot and tryPlay is gated until
        # the clock is verified there.
        self.assertIn(b"pendingResumeSeek", body)
        self.assertIn(b"'#t=' + seekTo.toFixed(3)", body)
        self.assertIn(b"function finishResumeSeek()", body)
        self.assertIn(b"if (resumeSeekPending()){", body)
        # Search autocapitalizes sentences (Andrew Dec 28, 2026).
        self.assertIn(b'autocapitalize="sentences"', body)
        self.assertNotIn(b'autocapitalize="none"', body)
        self.assertIn(b"reportPlayback(true)", body)
        self.assertIn(b"restorePlayback();", body)
        self.assertIn(b"window.addEventListener('focus'", body)
        self.assertIn(b"'devicechange'", body)
        self.assertIn(b"document.addEventListener('freeze'", body)
        # Resumable loads (v1.2.84): stall pauses, Range resumes.
        self.assertIn(b"function pausePendingLoad(state, why)", body)
        self.assertIn(b"function resumePendingLoad()", body)
        self.assertIn(b"'Range': 'bytes=' + state.received + '-'", body)
        self.assertIn(b"Paused, resumes on return", body)
        self.assertIn(b"resumePendingLoad(); resumeIfWanted()", body)
        # Loading pill stuck over playing song (v1.2.89, Andrew
        # Dec 26, 2026): left the app mid-download, came back to
        # Project M playing at 0:26 with the pill frozen at 52%.
        # Playback of the same track supersedes its download, a
        # frozen in-flight fetch restarts via Range on return
        # (runId makes the frozen run stale), and the buffering
        # pill hides once sound is actually playing.
        self.assertIn(b"if (pendingLoad && pendingLoad.id === t.id) "
                      b"cancelPendingLoad(true);", body)
        self.assertIn(b"state.id === current.id && !audio.paused", body)
        self.assertIn(b"state.lastByteAt", body)
        self.assertIn(b"state.runId !== runId", body)
        self.assertIn(b"Date.now() - (state.lastByteAt || 0) > 10000",
                      body)
        self.assertIn(b"!audio.paused && audio.currentTime > 0", body)
        # Stalled-connection honesty (v1.2.90, Andrew Dec 26,
        # 2026): YMCA Wi-Fi collapsed mid-load. Pill shows on
        # tap before the queue fetch, same-song re-taps during
        # queue-build are ignored, manual tap aborts the
        # next-track prefetch, in-app stalls say "Connection
        # stalled" and retry in 4s (not "resumes on return"
        # + 15s), and search keeps previous results with a
        # Searching note, aborts stale requests, times out,
        # and offers an exact Retry.
        self.assertIn(b"let tapLoadId = null;", body)
        self.assertIn(b"tapLoadId === t.id", body)
        self.assertIn(b"showNextLoad(t, resumePct);", body)
        self.assertIn(b"Could not load that song", body)
        self.assertIn(b"function pauseUpcomingPrefetch()", body)
        self.assertIn(b"pauseUpcomingPrefetch(); // the tap wins", body)
        self.assertIn("Connection stalled \\u2014 retrying".encode(), body)
        self.assertIn(b"setTimeout(resumePendingLoad, 1500)", body)
        self.assertNotIn(b"setTimeout(resumePendingLoad, 15000)", body)
        self.assertIn(b'id="searching"', body)
        self.assertIn(b"$('searching').hidden = false;", body)
        self.assertIn(b"let listAbort = null;", body)
        self.assertIn(b"{signal, timeout:10000}", body)
        self.assertIn(b"throw new Error('timeout')", body)
        self.assertIn(b"$('more').textContent = 'Retry';", body)
        self.assertIn(b"swap in only on success", body)
        # 99% stall (v1.2.97, Andrew Dec 28, 2026): FLAC live
        # transcode tail + cellular sat at 99% through the flat
        # 20s watchdog and 4s retry pause for the last 626
        # bytes. Adaptive watchdog (4s near-done, 12s mid-load),
        # near-complete stall commits to streaming, fractional
        # bar from real bytes, 1.5s in-app retry.
        self.assertIn(b"nearDone ? 4000 : 12000", body)
        self.assertIn(b"state.received >= 0.9 * state.total", body)
        self.assertIn(b"stream the tail, don't stare at 99%", body)
        self.assertIn(b"Math.min(99, 100 * received / total)", body)
        self.assertNotIn(b"20000); };", body)
        # Same-song double-click (v1.2.40, Andrew Dec 16, 2026):
        # clicking the song already loading/starting is ignored
        # instead of cancelling and restarting it a couple of
        # seconds in; canplay clears the guard so a later click
        # restarts the loaded song as before.
        self.assertIn(b"let startingTrackId = null;", body)
        self.assertIn(b"function sameTapLoading(t)", body)
        self.assertIn(b"if (sameTapLoading(t)) return;", body)
        self.assertIn(b"startingTrackId = t.id;", body)
        self.assertIn(b"audio.addEventListener('canplay'", body)
        self.assertIn(b"startingTrackId = null; // loaded", body)
        # Percent + cursor (v1.2.27): the percent lives in its
        # own span so a long title cannot ellipsize it off the
        # pill, and song rows (divs, not buttons) show the
        # pointing-hand cursor on desktop.
        self.assertIn(b'id="nextLoadTitle"', body)
        self.assertIn(b'id="nextLoadPct"', body)
        self.assertIn(b"Math.floor(pct) + '%'", body)
        self.assertIn(b"#nextLoadPct { flex:0 0 auto;", body)
        self.assertIn(b".row, .row * { cursor:pointer; }", body)
        self.assertIn(b"@media (hover:hover)", body)
        # Favorites empty message (v1.2.28): the empty-list text
        # matches why the list is empty. Picking Favorites
        # clears the search, so "Nothing matches. Try a
        # different search" read as a failed search when the
        # real reason was no hearts on that device yet
        # (favorites are per-browser localStorage).
        self.assertIn(b"function emptyMessage(ctx)", body)
        self.assertIn("No favorites yet on this device".encode(), body)
        self.assertIn(b"$('empty').textContent = emptyMessage(ctx)", body)
        self.assertIn(b"This folder is empty.", body)
        # Logo home (v1.2.31, mobile too v1.2.32): the
        # headphones + Jukebox title clears the search AND
        # resets the dropdown to All Songs (capital S, Andrew
        # Dec 16, 2026) on EVERY viewport -- no width gate --
        # playback untouched.
        self.assertIn(b'id="logoHome"', body)
        self.assertIn(b"function goHome()", body)
        self.assertNotIn(b"matchMedia", body)
        self.assertNotIn(b"min-width:768px", body)
        self.assertIn(b"cursor:pointer; touch-action:manipulation", body)
        self.assertIn(b"$('search').value=''", body)
        self.assertIn(b"$('folderSelect').value='all:'", body)
        self.assertIn(b"$('logoHome').onclick = goHome;", body)
        self.assertIn(b"All Songs", body)
        self.assertNotIn(b"All songs", body)
        self.assertIn(b"playbackState", body)
        self.assertIn(b"wantPlaying", body)
        # Sunrise/sunset theme (v1.2.34, Andrew Dec 16, 2026):
        # light between sunrise and sunset, dark otherwise --
        # computed in-page for Hudsonville, MI (NOAA equations),
        # set before first paint, re-checked every minute; the
        # light palette rides CSS variables, dark stays default.
        self.assertIn(b"function applySolarTheme()", body)
        self.assertIn(b"var LAT = 42.871, LON = -85.861", body)
        self.assertIn(b"dataset.theme = light ? 'light' : 'dark'", body)
        self.assertIn(b"setInterval(applySolarTheme, 60000)", body)
        self.assertIn(b'html[data-theme="light"]', body)
        self.assertIn(b"--bg:#f6f2ff", body)
        self.assertIn(b"background:var(--bg); color:var(--text)", body)
        self.assertIn(b"color-scheme: light", body)
        # The solar script must run before the stylesheet paints.
        self.assertLess(body.index(b"applySolarTheme"),
                        body.index(b"<style>"))
        # Sticky top block (v1.2.91, Andrew Dec 27, 2026): title,
        # stacked song count, search, and folder picker all stay
        # pinned. Header gap fix (v1.3.0, Andrew Dec 31, 2026):
        # Aero's iframe already starts below the safe area and
        # iOS reports the full inset inside it, so embedded top
        # padding must be a plain 28px (title/count on the Awake
        # sun's 44px line, 64px reserved right) -- never
        # safe-area + 28px, which double-counted the notch into
        # a wasted blank band. Landscape matches the rail sun;
        # wider embedded windows keep 14px. Only the song count
        # shows -- no folders/streamed subtext.
        self.assertIn("🎧 Jukebox".encode(), body)
        self.assertIn(b'class="topbar"', body)
        self.assertIn(b".topbar { position:sticky; top:0;", body)
        self.assertIn(b"html.embedded header { padding-top:14px; }",
                      body)
        self.assertIn(b"html.embedded header { padding-top:28px; "
                      b"padding-right:64px; }", body)
        self.assertIn(b"html.embedded header { padding-top:4px; "
                      b"padding-right:60px; }", body)
        self.assertNotIn(
            b"html.embedded header {\n    padding-top: calc("
            b"env(safe-area-inset-top, 0px) + 28px);", body)
        self.assertNotIn(b"padding-right:70px", body)
        self.assertIn(b'id="statsNum"', body)
        self.assertIn(b'id="statsLabel"', body)
        self.assertNotIn("streamed from ONEFIVE".encode(), body)
        self.assertNotIn(b"html.embedded body { padding-top: 76px; }", body)
        # Folder dropdown (v1.2.7): replaces the top Shuffle button
        # and scrolling chips; All/Favorites first, folders A-Z.
        self.assertIn(b'id="folderSelect"', body)
        # Folder menu + same-folder re-click (v1.2.96, Andrew
        # Dec 28, 2026): a native select never fires change for
        # the same folder, so the picker is a custom menu.
        # Same folder clears the search and expands a
        # search-scoped queue to the whole shelf; switching
        # folders leaves the playing queue untouched.
        self.assertIn(b'id="folderBtn"', body)
        self.assertIn(b'id="folderMenu"', body)
        self.assertIn(b"function chooseFolder(v)", body)
        self.assertIn(b"const same = v === currentFolderValue();", body)
        self.assertIn(b"function expandQueueScope()", body)
        self.assertIn(b"if (!current || !queueCtx || !queueCtx.q)",
                      body)
        self.assertIn(b"buildQueueData({q:'', folder, favOnly})", body)
        self.assertIn(b"Queue expanded to ", body)
        self.assertIn(b"prepareUpcoming();", body)
        self.assertNotIn(b"$('folderSelect').onchange", body)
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
        # Alphabetical everywhere (v1.2.11): Favorites sorted by
        # visible title client-side, not heart-tap order.
        self.assertIn(b"loadFavorites", body)
        self.assertIn(b"tracks.sort(byTitle)", body)
        # Search autoplay (v1.2.13): queue snapshots the tapped
        # list's context (listCtx carried per row, listGen discards
        # stale loads), search queues wrap to the top instead of
        # stopping (queueWraps; folder/All/Favorites joined in
        # v1.2.73), and the player shows the queue
        # source + position (#nowQueue).
        self.assertIn(b'id="nowQueue"', body)
        self.assertIn(b"let listCtx", body)
        self.assertIn(b"playFromList(t, ctx)", body)
        self.assertIn(b"async function buildQueue(ctx)", body)
        self.assertIn(b"function queueWraps()", body)
        # One-result search loops itself (v1.2.23, Andrew Dec 16:
        # "crisp" must not hand off to an unrelated shelf track):
        # no same-artist/shelf expansion, queueWraps allows length
        # 1, the queue line says looping, and replaying the same
        # src rewinds explicitly.
        self.assertNotIn(b"queueAutoplay", body)
        self.assertIn(b"return queue.length > 0;", body)  # v1.2.73: all queues wrap
        # Spacebar + media keys (v1.2.74, Andrew Dec 16, 2026):
        # space toggles play/pause on the page body only (never
        # while typing or on a focused button, which would
        # double-toggle), and Media Session metadata is claimed
        # before play() with handlers re-bound on transitions so
        # macOS routes Pixel Buds/media keys here, not Apple Music.
        self.assertIn(b"function togglePlay()", body)
        self.assertIn(b"$('playBtn').onclick=togglePlay;", body)
        self.assertIn(b"document.addEventListener('keydown'", body)
        self.assertIn(b"e.code !== 'Space'", body)
        self.assertIn(b"isContentEditable", body)
        self.assertIn(b"function setMediaMetadata(t)", body)
        self.assertIn(b"setMediaMetadata(t); bindMediaSession();", body)
        self.assertIn(b"audio.addEventListener('pause', bindMediaSession);", body)
        # Fullscreen player replaces Sleep (v1.2.74): same #player
        # expands full-viewport (iPhone-safe CSS overlay) with
        # native Fullscreen API layered where available; Esc exits.
        self.assertNotIn(b'id="sleep"', body)
        self.assertIn(b'id="fsBtn"', body)
        self.assertIn(b"body.fullplayer #player", body)
        self.assertIn(b"requestFullscreen", body)
        self.assertIn(b"function setFullPlayer(on)", body)
        # First-tap autoplay (v1.2.75, Andrew Dec 17, 2026):
        # fresh load, tap a song, it loaded then sat paused --
        # play() landed after the queue fetch + full download +
        # setTimeout, outside iOS's user-activation window.
        # Nothing-audible taps now start streaming synchronously
        # in the tap (queue builds behind playback, generation-
        # guarded), shuffle-first-tap unlocks the element with a
        # silent clip inside the gesture, and the percent-pill
        # loadThenPlay flow remains for switching while playing.
        self.assertIn(b"function unlockAudio()", body)
        self.assertIn(b"let audioUnlocked = false, unlocking = false;", body)
        self.assertIn(b"audio.addEventListener('playing', "
                      b"()=>{ audioUnlocked = true; });", body)
        self.assertIn(b"if (audio.paused){", body)
        self.assertIn(b"playTrack(t);\n    try {", body)
        self.assertIn(b"playFromList._n !== gen", body)
        self.assertIn(b"async function shufflePlay(){ unlockAudio();", body)
        self.assertIn(b"if (!unlocking) $('playBtn').textContent", body)
        self.assertIn("\\u00b7 looping".encode(), body)
        self.assertIn(b"pos = queuePos; // one-song queue", body)
        self.assertIn(b"if (sameTrack){ try { audio.currentTime = 0;",
                      body)
        self.assertIn(b"updateQueueInfo()", body)
        self.assertIn(b"queue.unshift(t.id)", body)
        # Search row rides inside the sticky top block (v1.2.91,
        # supersedes the v1.2.14 sticky-below-Awake row); search
        # input opts out of iOS autocorrect/smart punctuation.
        self.assertIn(b"position:sticky", body)
        self.assertNotIn(b"html.embedded .bar", body)
        self.assertIn(b'autocorrect="off"', body)
        # Search placeholder + clear (v1.2.16): placeholder is just
        # "Search"; changing the folder dropdown clears the search
        # field/query and cancels the pending debounce.
        self.assertIn(b'placeholder="Search"', body)
        self.assertNotIn("Search title, artist, folder".encode(), body)
        self.assertIn(b"clearTimeout(searchTimer); query=''; "
                      b"$('search').value='';", body)
        # Typo-tolerant search (v1.2.21): close matches are
        # labelled, not passed off as exact.
        self.assertIn(b'id="fuzzyNote"', body)
        self.assertIn(b"No exact match", body)
        self.assertIn(b"$('fuzzyNote').hidden = !data.fuzzy", body)

    def test_generated_ai_covers(self):
        # Andrew, Dec 16, 2026: AI songs shared one generic cover
        # (413/419 on Non Study Music - AI, 532 Study Suno
        # Sessions, 283 more with none). Each gets a unique drawn
        # cover from its title; genuine one-off embedded covers
        # and non-AI tracks are untouched.
        generic = next(iter(server.AI_GENERIC_ART_HASHES))
        shared = {"id": "a1", "title": "5G Everywhere",
                  "artist": "Andrew Van Ek & Suno AI",
                  "filename": "5G Everywhere.m4a",
                  "embedded_art": True, "art_hash": generic}
        no_art = {"id": "a2", "title": "Quiet Coffee Pages (v4)",
                  "artist": "Suno AI", "filename": "x.m4a",
                  "embedded_art": False, "art_hash": ""}
        genuine = {"id": "a3", "title": "Bayou of His Love",
                   "artist": "Suno AI", "filename": "y.m4a",
                   "embedded_art": True, "art_hash": "f" * 64}
        not_ai = {"id": "a4", "title": "5G Everywhere",
                  "artist": "Someone Else", "filename": "z.mp3",
                  "embedded_art": False, "art_hash": ""}
        self.assertTrue(server.uses_generated_ai_cover(shared))
        self.assertTrue(server.uses_generated_ai_cover(no_art))
        # Study-shelf Suno tracks wearing only the suppressed
        # stamped eagle cover get a generated cover too.
        stamped = dict(no_art, embedded_art=True,
                       stamped_art=True, art_hash="e" * 64)
        self.assertTrue(server.uses_generated_ai_cover(stamped))
        self.assertFalse(server.uses_generated_ai_cover(genuine))
        self.assertFalse(server.uses_generated_ai_cover(not_ai))
        svg = server.ai_cover_svg(shared)
        # Andrew's example: the 5G token big inside the art, plus
        # the full title and artist.
        self.assertIn(">5G</text>", svg)
        self.assertIn("5G Everywhere", svg)
        self.assertIn("Andrew Van Ek &amp; Suno AI", svg)
        # Deterministic per track, distinct across tracks even
        # when the title repeats (alternate takes).
        self.assertEqual(svg, server.ai_cover_svg(shared))
        twin = dict(shared, id="a9",
                    filename="5G Everywhere (1).m4a")
        self.assertNotEqual(svg, server.ai_cover_svg(twin))
        # Take markers move to a badge; XML is escaped.
        svg2 = server.ai_cover_svg(no_art)
        self.assertIn("Quiet Coffee", svg2)
        self.assertIn(">Pages</text>", svg2)
        self.assertIn(">v4</text>", svg2)
        self.assertNotIn("(v4)", svg2)
        evil = dict(no_art, title="A & B <Live>")
        self.assertIn("A &amp; B &lt;Live&gt;",
                      server.ai_cover_svg(evil))
        # Pre-v5 cache entries for AI tracks re-read (art_hash);
        # non-AI entries stay usable.
        cached = {"mtime": 1, "size": 2, "meta": {
            "v": 4, "artist": "Andrew Van Ek & Suno AI"}}
        track = {"mtime": 1, "size": 2, "folder": "f",
                 "filename": "x.m4a"}
        self.assertFalse(server.cache_usable(cached, track))
        cached["meta"] = {"v": 4, "artist": "Someone Else"}
        self.assertTrue(server.cache_usable(cached, track))
        # The art endpoint serves the drawn cover (SVG, and PNG
        # for lock-screen artwork when the renderer is present),
        # and public_track carries the cache-buster.
        server.TRACKS["a1"] = dict(shared, art=True)
        try:
            status, headers, body = self.get("/api/art/a1?v=1")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"],
                             "image/svg+xml")
            self.assertIn(b"5G Everywhere", body)
            self.assertEqual(
                server.public_track(server.TRACKS["a1"])["art_v"],
                server.AI_COVER_VERSION)
            status, headers, body = self.get("/api/art/a1?png=1")
            self.assertEqual(status, 200)
            self.assertIn(headers["Content-Type"],
                          ("image/png", "image/svg+xml"))
        finally:
            del server.TRACKS["a1"]

    def test_curated_wonder_cover(self):
        # Andrew, Dec 16, 2026: he supplied the Super Mario
        # Bros. Wonder box art for the OST, which had no cover
        # at all. Keyed by filename, the cropped square in
        # covers/ is served at /api/art/<id> and public_track
        # reports art with a cache-buster.
        for filename in ("Super Mario Wonder - OST 2.mp3",
                         "Super Mario Bros Wonder OST.opus"):
            track = {"id": "w1", "title": "Super Mario Bros. Wonder OST",
                     "artist": "Nintendo",
                     "filename": filename, "art": False}
            path = server.curated_art_path(track)
            self.assertTrue(path and os.path.isfile(path))
            pub = server.public_track(track)
            self.assertTrue(pub["art"])
            self.assertEqual(pub["art_v"],
                             "curated" + server.CURATED_ART_VERSION)
        galaxy = {"id": "g2", "title": "Super Mario Galaxy 2",
                  "artist": "", "art": False,
                  "filename": "Super Mario Galaxy 2 Original "
                              "Soundtrack (2010).mp3"}
        gpath = server.curated_art_path(galaxy)
        self.assertTrue(gpath and os.path.isfile(gpath))
        self.assertTrue(server.public_track(galaxy)["art"])
        galaxy1 = {"id": "g1", "title": "Super Mario Galaxy OST",
                   "artist": "", "art": False,
                   "filename": "Super Mario Galaxy OST.mp3"}
        g1path = server.curated_art_path(galaxy1)
        self.assertTrue(g1path and os.path.isfile(g1path))
        self.assertTrue(g1path.endswith("super-mario-galaxy.jpg"))
        pub = server.public_track(galaxy1)
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        wipeout = {"id": "wo", "title": "Wipeout - The Game OST",
                   "artist": "Nintendo", "art": False,
                   "filename": "Wipeout - The Game OST "
                               "(online-audio-converter.com).mp3"}
        wpath = server.curated_art_path(wipeout)
        self.assertTrue(wpath and os.path.isfile(wpath))
        self.assertTrue(wpath.endswith("wipeout-the-game.jpg"))
        pub = server.public_track(wipeout)
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        nsmbw = {"id": "nw", "title": "New Super Mario Bros Wii OST",
                 "artist": "Nintendo", "art": False,
                 "filename": "New Super Mario Bros Wii OST.mp3"}
        npath = server.curated_art_path(nsmbw)
        self.assertTrue(npath and os.path.isfile(npath))
        self.assertTrue(npath.endswith(
            "new-super-mario-bros-wii.jpg"))
        pub = server.public_track(nsmbw)
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        switch = {"id": "ss", "title": "Nintendo Switch "
                  "Sports OST", "artist": "Nintendo",
                  "art": False,
                  "filename": "Nintendo Switch Sports OST.mp3"}
        spath = server.curated_art_path(switch)
        self.assertTrue(spath and os.path.isfile(spath))
        self.assertTrue(spath.endswith(
            "nintendo-switch-sports.jpg"))
        pub = server.public_track(switch)
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        nsmbu = {"id": "nu", "art": False,
                 "title": "New Super Mario Bros. U OST",
                 "filename": "New Super Mario Bros. U OST "
                             "[xO9SC_goXUM].mp3"}
        nupath = server.curated_art_path(nsmbu)
        self.assertTrue(nupath and os.path.isfile(nupath))
        self.assertTrue(nupath.endswith(
            "new-super-mario-bros-u-deluxe.jpg"))
        pub = server.public_track(nsmbu)
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        # NSMB2 is a different game and must not inherit the
        # NSMBU Deluxe curated cover.
        self.assertIsNone(server.curated_art_path(
            {"id": "n2", "art": False,
             "title": "NEW SUPER MARIO BROS. 2",
             "filename": "NEW SUPER MARIO BROS 2 OFFICIAL "
                         "SOUNDTRACK.mp3"}))
        # Newer Super Mario Bros. Wii is a different game and
        # must not inherit the NSMBW curated cover.
        newer = {"id": "nw2", "art": False,
                 "title": "Newer Super Mario Bros. Wii - Full "
                          "Soundtrack",
                 "filename": "Newer Super Mario Bros. Wii OST.mp3"}
        self.assertIsNone(server.curated_art_path(newer))
        # The two Odyssey OST files differentiate by display
        # title: the untagged "OST 2" rip carries its suffix
        # and a Nintendo credit instead of parsing as a song
        # called "OST 2".
        odyssey2 = server.DISPLAY_OVERRIDES[
            ("VGM - Full", "Super mario Odyssey - OST 2.mp3")]
        self.assertEqual(odyssey2["title"],
                         "Super Mario Odyssey OST (OST 2)")
        self.assertEqual(odyssey2["artist"], "Nintendo")
        # Odyssey cover (Andrew, Dec 16, 2026): his supplied
        # box art covers both giant OST recordings by exact
        # filename, while the display titles above keep the
        # two different rips distinguishable.
        for filename in ("Super Mario Odyssey OST.mp3",
                         "Super mario Odyssey - OST 2.mp3"):
            track = {"id": "odyssey", "artist": "Nintendo",
                     "album": "", "filename": filename,
                     "art": False}
            path = server.curated_art_path(track)
            self.assertTrue(path and os.path.isfile(path),
                            filename)
            self.assertTrue(path.endswith(
                "super-mario-odyssey.jpg"), filename)
            self.assertTrue(server.public_track(track)["art"])
            self.assertEqual(
                server.public_track(track)["art_v"],
                "curated" + server.CURATED_ART_VERSION)
        # Wii Sports title theme (Andrew, Dec 16, 2026): moved
        # from the Brawl/Project M disk-project subfolder up into
        # VGM NF & EDM proper, wearing his supplied box art; the
        # pattern stages the same cover for the full OST AGY is
        # merging, without dressing Resort or Switch Sports in it.
        ws = {"id": "ws", "title": "Wii Sports - Title Theme",
              "artist": "Nintendo", "album": "Wii Sports",
              "art": False,
              "filename": "R16 - Wii Sports - Title Theme.mp3"}
        wspath = server.curated_art_path(ws)
        self.assertTrue(wspath and os.path.isfile(wspath))
        self.assertTrue(wspath.endswith("wii-sports.jpg"))
        self.assertEqual(server.public_track(ws)["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        override = server.DISPLAY_OVERRIDES[
            ("VGM NF & EDM", "R16 - Wii Sports - Title Theme.mp3")]
        self.assertEqual(override["album"], "Wii Sports")
        for fname in ("Wii Sports OST.mp3",
                      "Wii Sports VGM Soundtrack.opus"):
            path = server.curated_art_path({"filename": fname})
            self.assertTrue(path and path.endswith("wii-sports.jpg"),
                            fname)
        self.assertIsNone(server.curated_art_path(
            {"filename": "Menu Theme.mp3",
             "album": "Wii Sports Resort"}))
        self.assertTrue(server.curated_art_path(
            {"filename": "Nintendo Switch Sports OST.mp3",
             "title": "Nintendo Switch Sports OST"}).endswith(
                 "nintendo-switch-sports.jpg"))
        # The move preserves the track id (favorites/recent).
        old_rel = os.path.join(
            "VGM NF & EDM", "Disk Projects",
            "super smash bros brawl plus super smash bros brawl "
            "project m ost",
            "R16 - Wii Sports - Title Theme.mp3")
        new_rel = os.path.join(
            "VGM NF & EDM", "R16 - Wii Sports - Title Theme.mp3")
        self.assertEqual(server.track_id(new_rel),
                         server.track_id(old_rel))
        # Brawl pair (Andrew, Dec 16, 2026): his supplied box
        # art covers both giant OST files, and display titles
        # differentiate the 99% instrumental cut from the full
        # 100% singing original. Individual Project M tracks
        # must not inherit the Brawl cover.
        brawl_titles = []
        for filename in (
                "Super Smash Bros Brawl 99% ins.mp3",
                "Super Smash Bros Brawl Full 100% singing.mp3"):
            track = {"id": "brawl", "artist": "Nintendo",
                     "album": "Super Smash Bros. Brawl",
                     "filename": filename, "art": False}
            path = server.curated_art_path(track)
            self.assertTrue(path and os.path.isfile(path))
            self.assertTrue(path.endswith(
                "super-smash-bros-brawl.jpg"))
            pub = server.public_track(track)
            self.assertTrue(pub["art"])
            self.assertEqual(pub["art_v"],
                             "curated" + server.CURATED_ART_VERSION)
            override = server.DISPLAY_OVERRIDES[
                ("VGM - Full", filename)]
            brawl_titles.append(override["title"])
            self.assertEqual(override["album"],
                             "Super Smash Bros. Brawl")
        self.assertEqual(brawl_titles, [
            "Super Smash Bros. Brawl OST (99% Instrumental)",
            "Super Smash Bros. Brawl OST (Full 100% Singing)"])
        self.assertIsNone(server.curated_art_path({
            "filename": "X02 - Smash Bros Brawl - Menu 01.mp3",
            "title": "Smash Bros Brawl - Menu 01",
            "album": "Super Smash Bros. Brawl"}))
        # Five AGY-merged giant OSTs shelved Dec 16, 2026:
        # untagged merged files display with proper title /
        # artist / album and wear Andrew-supplied box art via
        # the pattern map. Wii Sports must not pull Resort in.
        for filename, title, cover in (
                ("The Legend of Zelda - Breath of the Wild "
                 "Soundtrack.opus",
                 "The Legend of Zelda: Breath of the Wild OST",
                 "breath-of-the-wild.jpg"),
                ("The Legend of Zelda - Tears of the Kingdom "
                 "Soundtrack.opus",
                 "The Legend of Zelda: Tears of the Kingdom OST",
                 "tears-of-the-kingdom.jpg"),
                ("Go Vacation VGM Soundtrack.opus",
                 "Go Vacation OST", "go-vacation.jpg"),
                ("Wii Sports Music.opus",
                 "Wii Sports OST", "wii-sports.jpg"),
                ("Punch Out!! - Soundtracks.flac",
                 "Punch-Out!! OST", "punch-out.jpg")):
            override = server.DISPLAY_OVERRIDES[
                ("VGM - Full", filename)]
            self.assertEqual(override["title"], title)
            track = {"id": "ost", "title": title,
                     "album": override["album"],
                     "filename": filename, "art": False}
            path = server.curated_art_path(track)
            self.assertTrue(path and os.path.isfile(path), filename)
            self.assertTrue(path.endswith(cover), filename)
        # Mario Kart 8 Deluxe cover (Andrew, Dec 16, 2026):
        # pattern-keyed, so the merged OST and the single MK8
        # tracks wear his box art; Mario Kart 7 / Wii do not.
        for fname, title, album in (
                ("Mario Kart 8 OST 2.0.mp3",
                 "Mario Kart 8 OST, v2", ""),
                ("Mario Kart 8 Deluxe OST Hyrule Circuit.opus",
                 "Hyrule Circuit", ""),
                ("N64 Rainbow Road.opus", "N64 Rainbow Road",
                 "Mario Kart 8 Original Soundtrack")):
            mk8 = {"id": "mk8", "title": title, "artist": "",
                   "album": album, "art": False,
                   "filename": fname}
            mk8path = server.curated_art_path(mk8)
            self.assertTrue(mk8path and os.path.isfile(mk8path),
                            fname)
            self.assertTrue(mk8path.endswith(
                "mario-kart-8-deluxe.jpg"), fname)
            self.assertEqual(
                server.public_track(mk8)["art_v"],
                "curated" + server.CURATED_ART_VERSION)
        # Mario Kart 7 has its own Andrew-supplied cover
        # (below), never the Mario Kart 8 Deluxe one.
        self.assertFalse((server.curated_art_path(
            {"filename": "Mario Kart 7 - Rainbow Road.opus"})
            or "").endswith("mario-kart-8-deluxe.jpg"))
        # Mario Kart Wii has its own Andrew-supplied cover
        # (below), never the Mario Kart 8 Deluxe one.
        self.assertFalse((server.curated_art_path(
            {"filename": "Mario Kart Wii OST.m4a"}) or "")
            .endswith("mario-kart-8-deluxe.jpg"))
        # Smash Ultimate cover (Andrew, Dec 16, 2026): exact
        # filenames only -- the giant OST and Ashley's Song wear
        # his key art, but a Brawl disk track whose album tag
        # mentions Ultimate does not.
        for fname in (
                "Super Smash Bros Ultimate OST.mp3",
                "Super Smash Bros. Ultimate Music OST "
                "Soundtrack.opus",
                "Ashley's Song - Super Smash Bros. Ultimate "
                "Soundtrack [zjEcKBEiw1Y].opus"):
            ult = {"id": "ult", "title": "Ultimate", "artist": "",
                   "album": "", "art": False, "filename": fname}
            ultpath = server.curated_art_path(ult)
            self.assertTrue(ultpath and os.path.isfile(ultpath),
                            fname)
            self.assertTrue(ultpath.endswith(
                "super-smash-bros-ultimate.jpg"), fname)
            self.assertEqual(
                server.public_track(ult)["art_v"],
                "curated" + server.CURATED_ART_VERSION)
        self.assertIsNone(server.curated_art_path({
            "filename": "X27 - Smash Bros Brawl - Credits List.mp3",
            "title": "Credits - Super Smash Bros. Brawl",
            "album": "Vol. 01: Super Smash Bros. \u266a Super "
                     "Smash Bros. Ultimate Expanded Soundtrack"}))
        # Mario Kart Wii (Andrew, Dec 16, 2026): his supplied
        # box art covers the VGM - Full OST by exact filename;
        # Mario Kart 8 tracks must not inherit it.
        mkw = {"id": "mkw", "title": "Mario Kart Wii OST",
               "artist": "Nintendo", "art": False,
               "filename": "Mario Kart Wii OST.m4a"}
        mkwpath = server.curated_art_path(mkw)
        self.assertTrue(mkwpath and os.path.isfile(mkwpath))
        self.assertTrue(mkwpath.endswith("mario-kart-wii.jpg"))
        self.assertTrue(server.public_track(mkw)["art"])
        self.assertEqual(server.public_track(mkw)["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        self.assertFalse((server.curated_art_path({
            "filename": "Mario Kart 8 Deluxe OST.mp3"}) or "")
            .endswith("mario-kart-wii.jpg"))
        # FlingSmash (Andrew, Dec 16, 2026): his supplied box
        # art covers the VGM - Full OST by exact filename.
        fling = {"id": "fling", "title": "Flingsmash OST",
                 "artist": "Nintendo", "art": False,
                 "filename": "Flingsmash OST.mp3"}
        flingpath = server.curated_art_path(fling)
        self.assertTrue(flingpath and os.path.isfile(flingpath))
        self.assertTrue(flingpath.endswith("flingsmash.jpg"))
        self.assertTrue(server.public_track(fling)["art"])
        self.assertEqual(server.public_track(fling)["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        # Mario Kart 7 (Andrew, Dec 16, 2026): his supplied
        # box art is pattern-keyed so the giant OST and the
        # Rainbow Road single wear it; Mario Kart 8 / Wii
        # must not inherit it.
        for fname, title, album in (
                ("Mario Kart 7 Study Music Full Mario Kart 7 "
                 "Original Soundtrack.mp3",
                 "Mario Kart 7 Study Music", ""),
                ("Mario Kart 7 - Rainbow Road "
                 "[082eZvnVD7M].opus",
                 "Mario Kart 7 - Rainbow Road", ""),
                ("Rainbow Road.opus", "Rainbow Road",
                 "Mario Kart 7 Original Soundtrack")):
            mk7 = {"id": "mk7", "title": title, "artist": "",
                   "album": album, "art": False,
                   "filename": fname}
            mk7path = server.curated_art_path(mk7)
            self.assertTrue(mk7path and os.path.isfile(mk7path),
                            fname)
            self.assertTrue(mk7path.endswith(
                "mario-kart-7.jpg"), fname)
            self.assertEqual(
                server.public_track(mk7)["art_v"],
                "curated" + server.CURATED_ART_VERSION)
        for fname in ("Mario Kart 8 Deluxe OST.mp3",
                      "Mario Kart Wii OST.m4a"):
            self.assertFalse((server.curated_art_path(
                {"filename": fname}) or "")
                .endswith("mario-kart-7.jpg"), fname)
        # Sonic the Hedgehog 2 (Andrew, Dec 16, 2026): his
        # supplied title-screen art covers the VGM - Full OST
        # by exact filename; other Sonic singles must not
        # inherit it.
        sonic = {"id": "sonic2", "title": "Sonic The Hedgehog 2",
                 "artist": "", "art": False,
                 "filename": "Sonic The Hedgehog 2 "
                 "(Gensis + Mega Drive).mp3"}
        spath = server.curated_art_path(sonic)
        self.assertTrue(spath and os.path.isfile(spath))
        self.assertTrue(spath.endswith(
            "sonic-the-hedgehog-2.jpg"))
        self.assertTrue(server.public_track(sonic)["art"])
        self.assertEqual(server.public_track(sonic)["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        for fname in ("U09 - Sonic Adventure 2 - Live And "
                      "Learn.mp3",
                      "U06 - Sonic CD - Sonic Boom.mp3"):
            self.assertFalse((server.curated_art_path(
                {"filename": fname}) or "")
                .endswith("sonic-the-hedgehog-2.jpg"), fname)
        # Punch-Out!! (Andrew, Dec 16, 2026): his supplied Wii
        # box art is pattern-keyed while AGY merges the OST,
        # so likely merged filenames match automatically.
        for fname in ("Punch Out!! - Soundtracks.opus",
                      "Punch-Out!! OST.mp3", "PunchOut Wii OST.opus"):
            ppath = server.curated_art_path({"filename": fname})
            self.assertTrue(ppath and os.path.isfile(ppath), fname)
            self.assertTrue(ppath.endswith("punch-out.jpg"), fname)
        self.assertIsNone(server.curated_art_path(
            {"filename": "Punchline Hero.mp3", "title": "Punchline",
             "album": "Hero"}))
        # Breath of the Wild (Andrew, Dec 16, 2026): his supplied
        # box art is pattern-keyed while AGY merges the OST, so
        # likely merged filenames match automatically; Tears of
        # the Kingdom and other Zelda tracks must not inherit it.
        for fname in ("The Legend of Zelda - Breath of the Wild "
                      "Soundtrack.opus",
                      "Breath of the Wild OST.mp3",
                      "BOTW OST.opus"):
            bpath = server.curated_art_path({"filename": fname})
            self.assertTrue(bpath and os.path.isfile(bpath), fname)
            self.assertTrue(
                bpath.endswith("breath-of-the-wild.jpg"), fname)
        for fname in ("The Legend of Zelda - Tears of the "
                      "Kingdom Soundtrack.opus",
                      "C02 - Legend of Zelda - Main Theme.mp3"):
            self.assertFalse((server.curated_art_path(
                {"filename": fname}) or "")
                .endswith("breath-of-the-wild.jpg"), fname)
        # Tears of the Kingdom (Andrew, Dec 16, 2026): his
        # supplied box art is pattern-keyed while AGY merges
        # the OST, so likely merged filenames match
        # automatically; Breath of the Wild and other Zelda
        # tracks must not inherit it.
        for fname in ("The Legend of Zelda - Tears of the "
                      "Kingdom Soundtrack.opus",
                      "Tears of the Kingdom OST.mp3",
                      "TOTK OST.opus"):
            tpath = server.curated_art_path({"filename": fname})
            self.assertTrue(tpath and os.path.isfile(tpath), fname)
            self.assertTrue(
                tpath.endswith("tears-of-the-kingdom.jpg"), fname)
        for fname in ("The Legend of Zelda - Breath of the Wild "
                      "Soundtrack.opus",
                      "C02 - Legend of Zelda - Main Theme.mp3"):
            self.assertFalse((server.curated_art_path(
                {"filename": fname}) or "")
                .endswith("tears-of-the-kingdom.jpg"), fname)
        # Bowser's Fury (Andrew, Dec 16, 2026): his supplied
        # box art is pattern-keyed so the giant OST and the
        # individual singles all wear it; other Bowser tracks
        # must not inherit it.
        for fname in ("Bowser's Fury OST.mp3",
                      "Bowser's Fury OST Crisp Climb Castle.mp3",
                      "Lake Lapcat - Bowser_s Fury OST.mp3"):
            bfpath = server.curated_art_path({"filename": fname})
            self.assertTrue(bfpath and os.path.isfile(bfpath),
                            fname)
            self.assertTrue(
                bfpath.endswith("bowsers-fury.jpg"), fname)
        bf = {"id": "bf", "title": "Lake Lapcat", "artist": "",
              "album": "Super Mario 3D World: Bowser's Fury "
                       "Original Soundtrack",
              "art": False, "filename": "Lake Lapcat.mp3"}
        self.assertTrue(server.curated_art_path(bf).endswith(
            "bowsers-fury.jpg"))
        self.assertEqual(
            server.public_track(bf)["art_v"],
            "curated" + server.CURATED_ART_VERSION)
        for fname in ("W31 - Smash Bros Melee - Giga Bowser "
                      "Battle.mp3",
                      "A20 - Bowser's Castle ver. M "
                      "[Project M].mp3",
                      "N12 - Bowser's Victory Theme "
                      "[Project M].mp3"):
            self.assertFalse((server.curated_art_path(
                {"filename": fname}) or "")
                .endswith("bowsers-fury.jpg"), fname)
        # Super Mario 3D World (Andrew, Dec 16, 2026): his
        # supplied box art covers the giant VGM - Full OST by
        # exact filename; Bowser's Fury singles keep their own
        # cover even though their album tag says 3D World.
        world = {"id": "world", "title": "Super Mario 3D World OST",
                 "artist": "Nintendo", "art": False,
                 "filename": "Super Mario 3D World OST.mp3"}
        worldpath = server.curated_art_path(world)
        self.assertTrue(worldpath and os.path.isfile(worldpath))
        self.assertTrue(
            worldpath.endswith("super-mario-3d-world.jpg"))
        self.assertTrue(server.public_track(world)["art"])
        self.assertEqual(server.public_track(world)["art_v"],
                         "curated" + server.CURATED_ART_VERSION)
        self.assertFalse((server.curated_art_path(bf) or "")
                         .endswith("super-mario-3d-world.jpg"))
        # Nintendo mood mixes (Andrew, Dec 16, 2026): his fun
        # swim-trunks Mario pick covers the four mixes that
        # shared one fetched sleeve; Wii Music / Float Away
        # mixes do not wear it.
        for fname in (
                "Nintendo music for when being alone finally "
                "feels peaceful.mp3",
                "Nintendo music to help you feel less "
                "overwhelmed.mp3",
                "Nintendo music to Slow Down to.mp3",
                "Nostalgic Nintendo music for a cozy morning.mp3"):
            mix = {"id": "mix", "title": fname, "artist": "Nintendo",
                   "art": False, "filename": fname}
            mixpath = server.curated_art_path(mix)
            self.assertTrue(mixpath and os.path.isfile(mixpath), fname)
            self.assertTrue(
                mixpath.endswith("nintendo-mixes.jpg"), fname)
            self.assertEqual(server.public_track(mix)["art_v"],
                             "curated" + server.CURATED_ART_VERSION)
        for fname in ("Wii Music Collection.mp3",
                      "Super Mario Music to Float Away To (Video).mp3",
                      "Super Mario Galaxy Music to float away to.mp3"):
            self.assertFalse((server.curated_art_path(
                {"filename": fname}) or "")
                .endswith("nintendo-mixes.jpg"), fname)
        other = {"id": "w2", "title": "Hero", "artist": "Skillet",
                 "filename": "01 Hero.m4a", "art": False}
        self.assertIsNone(server.curated_art_path(other))
        server.TRACKS["w1"] = dict(track)
        try:
            status, headers, body = self.get("/api/art/w1")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "image/jpeg")
            self.assertTrue(body.startswith(b"\xff\xd8\xff"))
        finally:
            del server.TRACKS["w1"]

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
        man = json.loads(body)
        self.assertEqual(man["id"], "onefive-jukebox")  # bare id, WebKit 267810
        self.assertEqual(man["scope"], ".")
        self.assertIn("source=pwa", man["start_url"])
        icons = man["icons"]
        self.assertTrue(icons)
        for icon in icons:
            src = "/" + icon["src"].split("?")[0]
            status, _, _ = self.get(src)
            self.assertEqual(status, 200, src)

    def test_portrait_circle_and_first_load_percent(self):
        # v1.2.77: fullscreen row wider than phone squeezed playBtn
        # into an oval; first song from silence had no percent.
        html=(pathlib.Path(__file__).parent/'public/index.html').read_text()
        self.assertIn("#controls > * { flex:0 0 auto; }",html)
        self.assertIn("aspect-ratio:1",html)
        self.assertIn("width:min(88px,19.5vw)",html)
        self.assertIn("min-width:min(64px,13.8vw)",html)
        self.assertIn("function startFirstLoad(t)",html)
        self.assertIn("audio.buffered.end(i)",html)
        self.assertIn("Math.min(99, Math.floor(100 * end / dur))",html)
        self.assertIn("showNextLoad(current, pct, 'Buffering')",html)
        self.assertIn("(wasPaused || !hadCurrent) && !fromBlob && !sameTrack",html)
        self.assertIn("audio.addEventListener('progress', updateFirstLoad)",html)
        self.assertIn("recovering=false; stopFirstLoad();",html)
        self.assertIn("type:'launcher-overlay'",html)
        self.assertIn("service:'jukebox', hidden:!!on",html)
        self.assertIn("body.fullplayer #fsBtn",html)

    def test_one_truthful_loader(self):
        # v1.2.76: embedded hides own overlay, reports real stages
        # to launcher; no random ease.
        html=(pathlib.Path(__file__).parent/'public/index.html').read_text()
        self.assertIn("launcher-service-progress",html)
        self.assertIn("ready:'library'",html)
        self.assertIn("if (embeddedBoot) $('loading').remove()",html)
        self.assertNotIn("Math.random()*14",html)
        self.assertIn("bootStage(55",html)
        self.assertIn("bootStage(90",html)


    def test_art_audit_dec19(self):
        # Super Bass / Kelly overrides, Gemini generated covers,
        # title-only art path.
        o=server.DISPLAY_OVERRIDES
        self.assertEqual(o[("PVIII - S","07 Superbass.m4a")]["artist"],"Nicki Minaj")
        k=o[("PVIII - S","Kelly Clarkson - My Life Would Suck Without You.mp3")]
        self.assertEqual(k["title"],"My Life Would Suck Without You")
        self.assertTrue(k["replace_art"])
        g={"folder":"Study Music XII.VIII","filename":"EDM__Midnight_Alibi_20.mp3","artist":"Andrew Van Ek & Gemini AI","title":"Midnight Alibi 20","art":False}
        self.assertTrue(server.is_ai_track(g))
        self.assertTrue(server.uses_generated_ai_cover(g))
        self.assertIn("Midnight Alibi",server.ai_cover_svg(g))
        t={"title":"Grenade","artist":"","duration":222.0}
        self.assertTrue(server.enriched_art_path(t).endswith(".jpg"))
        self.assertEqual(server.ART_MISS_VERSION,"9")


    def test_art_1ne_fifa_and_aliases_dec19(self):
        # Andrew screenshot: Caesar Palace "1ne" (FIFA 09
        # soundtrack on PVIII - S) showed the placeholder.
        t={"folder":"PVIII - S","title":"1ne","artist":"Caesar Palace",
           "filename":"Caesar Palace - 1ne.mp3","subpath":"PVIII - S",
           "album":"FIFA 09 Original Soundtrack","album_artist":""}
        self.assertEqual(server.vgm_art_key(t),"fifa-09")
        self.assertTrue(server.enriched_art_path(t).endswith("vgm-fifa-09.jpg"))
        # Renamed / typo artists alias for lookup only.
        self.assertEqual(server.alias_artist("Lady Antebellum"),"Lady A")
        self.assertEqual(server.alias_artist("Pink"),"P!nk")
        self.assertEqual(server.alias_artist("Lafy Gaga"),"Lady Gaga")
        # The / and spelling equivalence.
        self.assertTrue(server.artist_matches("The Temptations","Temptations"))
        self.assertTrue(server.artist_matches(
            "Hootie & The Blowfish","Hootie and the Blowfish"))
        self.assertFalse(server.artist_matches("Lady A","Lady Gaga"))
        # Filename track-number cleanup.
        self.assertEqual(server.guess_title_artist(
            "Martina Mcbride - 07 - Wearing White.wav"),
            ("Wearing White","Martina Mcbride"))
        # Empty lookup results = throttling (None), not no-match.
        orig=server._itunes_search
        orig_d=server._deezer_search
        try:
            server._deezer_search=lambda term: []
            server._itunes_search=lambda term,entity: []
            self.assertIsNone(server.fetch_album_art(
                {"artist":"Kenny Chesney","album":"","title":"She's Got It All",
                 "folder":"PVIII - S","filename":"x.mp3"}))
            server._itunes_search=lambda term,entity: [
                {"artistName":"Someone Else","trackName":"Nope",
                 "collectionName":"Nope","artworkUrl100":"http://x/100x100bb.jpg"}]
            self.assertEqual(server.fetch_album_art(
                {"artist":"Kenny Chesney","album":"","title":"She's Got It All",
                 "folder":"PVIII - S","filename":"x.mp3"}),b"")
        finally:
            server._itunes_search=orig
            server._deezer_search=orig_d

    def test_long_track_sleep_stream_dec21(self):
        # v1.2.82 (Andrew, Dec 21, 2026): "white noise 24 hrs"
        # (3.3 GB, 320 kbps) crackled locked. Long+heavy native
        # tracks serve a cached seamless-loop derived MP3; the client
        # must never blob-download a giant file (the 160 MB cap
        # used to apply only after the download finished).
        self.assertTrue(server.is_long_track(
            {"duration": 86399.9, "size": 3455998046}))
        self.assertFalse(server.is_long_track(
            {"duration": 3120, "size": 48 * 1024 * 1024}))
        self.assertFalse(server.is_long_track(
            {"duration": 86399.9, "size": 10 * 1024 * 1024}))
        src = os.path.join(self.tmp, "Noise.mp3")
        with open(src, "wb") as fh:
            fh.write(b"\xff\xfb" + b"\x02" * 19998)
        track = {"id": "testnoise0000001", "path": src, "ext": ".mp3",
                 "duration": 86399.9, "size": 3455998046}
        old_dir = server.TRANSCODE_CACHE_DIR
        server.TRANSCODE_CACHE_DIR = os.path.join(self.tmp, "tcache2")
        os.makedirs(server.TRANSCODE_CACHE_DIR, exist_ok=True)
        # Pre-place the derived file where ensure_ will look.
        import hashlib
        st = os.stat(src)
        key = hashlib.sha256(
            f"longloop128|{track['id']}|{st.st_size}|{st.st_mtime_ns}"
            .encode()).hexdigest()[:24]
        with open(os.path.join(server.TRANSCODE_CACHE_DIR,
                               key + ".mp3"), "wb") as fh:
            fh.write(b"\xff\xfb" + b"\x03" * 4998)
        server.TRACKS[track["id"]] = track
        try:
            status, headers, body = self.get(
                f"/api/stream/{track['id']}", {"Range": "bytes=0-99"})
            self.assertEqual(status, 206)
            self.assertEqual(headers["Content-Range"],
                             "bytes 0-99/5000")  # derived, not source
            self.assertEqual(headers["Content-Type"], "audio/mpeg")
            self.assertIn("max-age=86400",
                          headers["Cache-Control"])
        finally:
            del server.TRACKS[track["id"]]
            server.TRANSCODE_CACHE_DIR = old_dir
        with open(os.path.join(server.PUBLIC, "index.html"),
                  encoding="utf-8") as fh:
            html = fh.read()
        # Giant tap streams instead of downloading; mid-download
        # cap bails to streaming; native element, no gain node.
        self.assertIn("t.size > 160 * 1024 * 1024", html)
        self.assertIn("received > 160 * 1024 * 1024", html)
        self.assertIn("audio.volume = 1", html)
        self.assertIn("audio.loop = !!t.loop", html)
        pub = server.public_track(track)
        self.assertTrue(pub["loop"])
        self.assertNotIn("AudioContext", html)
        self.assertNotIn("createMediaElementSource", html)


    def test_angels_angry_chair_dec31(self):
        # Andrew Dec 31, 2026: Angels Among Us showed no art and
        # Angry Chair looked duplicated. The PVIII - S Angels
        # copy is Alabama mis-tagged as Randy Travis (decoded
        # audio identical to the Christmas Mix III copy), and
        # the two Angry Chairs are the MTV Unplugged live cut
        # (4:36) vs the Greatest Hits studio cut (4:48).
        o = server.DISPLAY_OVERRIDES
        angels = o[("PVIII - S", "Angels Among Us.MP3")]
        self.assertEqual(angels["artist"], "Alabama")
        chair = o[("PVIII - S",
                   "Alice in Chains - Angry Chair "
                   "(MTV Unplugged).mp3")]
        self.assertEqual(chair["title"],
                         "Angry Chair (MTV Unplugged)")
        # With the artist corrected, the artless copy borrows
        # the same-artist+title sibling's embedded cover.
        donor = {"id": "donor", "artist": "Alabama",
                 "title": "Angels Among Us", "album": "",
                 "duration": 262.9, "embedded_art": True,
                 "art": True}
        recip = {"id": "recip", "artist": "Alabama",
                 "title": "Angels Among Us", "album": "",
                 "duration": 262.9, "art": False}
        self.assertEqual(
            server.apply_borrowed_art([donor, recip]), 1)
        self.assertTrue(recip["art"])
        self.assertEqual(recip["art_from"], "donor")

    def test_all_your_life_dec31(self):
        # Andrew Dec 31, 2026: "Love All Your Life" by The Band
        # Perry showed no art. The lyric-derived title tag (no
        # album, no cover) could never exact-match art lookup
        # and the miss was negative-cached under that title.
        # The song is "All Your Life", 3:52, track 4 of the
        # self-titled debut (2010); the nested Heyboer copy of
        # the same filename is tagged with the right title.
        o = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "04 Love All Your Life.m4a")]
        self.assertEqual(o["title"], "All Your Life")
        self.assertEqual(o["artist"], "The Band Perry")
        self.assertEqual(o["album"], "The Band Perry")
        self.assertEqual(o["year"], "2010")
        # The corrected identity re-keys enriched art off the
        # wrong-title song key that holds the negative cache,
        # so enrichment retries instead of serving the miss.
        wrong = {"artist": "The Band Perry", "album": "",
                 "title": "Love All Your Life",
                 "duration": 231.9, "folder": "PVIII - S"}
        fixed = dict(wrong, title=o["title"], album=o["album"],
                     album_artist=o["album_artist"])
        self.assertNotEqual(server.enriched_art_path(wrong),
                            server.enriched_art_path(fixed))
        # A pre-fix cached index entry must re-read so the
        # override lands without waiting for the file to change.
        track = {"folder": "PVIII - S",
                 "filename": "04 Love All Your Life.m4a",
                 "mtime": 1, "size": 2}
        stale = {"mtime": 1, "size": 2, "meta": {
            "title": "Love All Your Life",
            "artist": "The Band Perry", "v": 8}}
        self.assertFalse(server.cache_usable(stale, track))

    def test_ultra_dance_cover_blur_dec31(self):
        # Andrew Dec 31, 2026: blur the Ultra Dance 10 cover
        # model from the shoulders down, face/lettering sharp.
        # Curated override keyed by exact filename wins over
        # the embedded sleeve; audio file untouched.
        name = server.CURATED_ART_OVERRIDES[
            "T.I. ft Rihanna - Live Your Life.mp3"]
        self.assertEqual(name, "ultra-dance-10-clothed-blurred.jpg")
        path = server.curated_art_path(
            {"filename": "T.I. ft Rihanna - Live Your Life.mp3",
             "title": "Live Your Life",
             "album": "Your Girls Favorite Mixtape "
                      "(Fall Edition 2)"})
        self.assertTrue(path.endswith(
            os.path.join("covers", "ultra-dance-10-clothed-blurred.jpg")))
        self.assertTrue(os.path.isfile(path))
        with open(path, "rb") as fh:
            self.assertEqual(fh.read(2), b"\xff\xd8")
        self.assertEqual(server.CURATED_ART_VERSION, "31")


class StableScrubTest(unittest.TestCase):
    def test_stable_target_deadband(self):
        # Extract stableTarget from the shipped page and run it in
        # node: jitter oscillating across the 9:59/10:01 boundary
        # inside the deadband must never flip the displayed second,
        # a real move past the deadband must follow, and targets
        # clamp to the track ends.
        import re, shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        html = pathlib.Path(
            os.path.dirname(os.path.abspath(__file__)),
            "public", "index.html").read_text(encoding="utf-8")
        m = re.search(r"function stableTarget\(.*?\n\}", html, re.S)
        self.assertIsNotNone(m)
        script = m.group(0) + """
        const dur = 2820; // 47-min track
        const dead = Math.max(0.75, 1.5 * dur / 250); // touch, phone bar
        let prev = stableTarget(599.4, dur, null, dead);
        const seen = [prev];
        for (const raw of [602.1, 598.8, 601.5, 599.0, 602.4, 598.5]) {
          prev = stableTarget(raw, dur, prev, dead); seen.push(prev);
        }
        if (new Set(seen).size !== 1) throw new Error('flipped: ' + seen);
        prev = stableTarget(640, dur, prev, dead);
        if (prev !== 640) throw new Error('did not follow drag: ' + prev);
        prev = stableTarget(638, dur, prev, dead);
        if (prev !== 640) throw new Error('jitter after drag: ' + prev);
        if (stableTarget(-5, dur, null, dead) !== 0) throw new Error('low clamp');
        if (stableTarget(99999, dur, null, dead) !== dur)
          throw new Error('high clamp');
        // Short track, mouse: 0.75s floor still absorbs boundary jitter.
        let p2 = stableTarget(59.6, 240, null, 0.75);
        p2 = stableTarget(60.4, 240, p2, 0.75);
        if (p2 !== 60) throw new Error('short-track flip: ' + p2);
        console.log('stableTarget ok, deadband=' + dead.toFixed(1) + 's');
        """
        out = subprocess.run([node, "-e", script], capture_output=True,
                             text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("stableTarget ok", out.stdout)


    def test_placeholder_art_year_close_dec30(self):
        # v1.2.98: gradient placeholder covers (700x700 JFIF 1.01,
        # generator quant tables) are not real art; year rides
        # right of the title; fullscreen close sits upper-left.
        import struct
        def jpeg(dims, jfif, quant_seed):
            def seg(marker, payload):
                return (b"\xff" + bytes([marker])
                        + struct.pack(">H", len(payload) + 2)
                        + payload)
            # Quant payloads whose hashes match the placeholder
            # fingerprint are not constructible here; instead
            # verify the detector rejects near-misses and the
            # needs_real_art wiring, plus a synthetic exact
            # fingerprint via monkeypatched quant hashes.
            app0 = seg(0xE0, jfif + b"\x00\x00")
            dqt1 = seg(0xDB, bytes([0]) + bytes([quant_seed]) * 64)
            dqt2 = seg(0xDB, bytes([1]) + bytes([quant_seed + 1]) * 64)
            sof = seg(0xC0, bytes([8])
                      + struct.pack(">HH", dims[1], dims[0])
                      + bytes([3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1]))
            return b"\xff\xd8" + app0 + dqt1 + dqt2 + sof + b"\xff\xda"
        jfif = b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01"
        data = jpeg((700, 700), jfif, 7)
        import hashlib
        segs = []
        i = 2
        while i < len(data) - 4:
            marker = data[i + 1]
            if marker == 0xDA:
                break
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            if marker == 0xDB:
                segs.append(hashlib.sha256(
                    data[i + 4:i + 2 + length]).hexdigest()[:10])
            i += 2 + length
        old = server._PLACEHOLDER_QUANT_HASHES
        try:
            server._PLACEHOLDER_QUANT_HASHES = set(segs)
            self.assertTrue(server.is_placeholder_art(data))
            self.assertFalse(server.is_placeholder_art(
                jpeg((1000, 1000), jfif, 7)))
            self.assertFalse(server.is_placeholder_art(
                jpeg((700, 700),
                     b"JFIF\x00\x01\x02\x00\x00\x01\x00\x01", 7)))
        finally:
            server._PLACEHOLDER_QUANT_HASHES = old
        self.assertTrue(server.needs_real_art(
            {"placeholder_art": True, "album": "World We View"}))
        self.assertFalse(server.needs_real_art(
            {"album": "World We View"}))
        # Year extraction from ID3 date tag.
        try:
            from mutagen.id3 import ID3, TIT2, TDRC
        except ImportError:
            self.skipTest("mutagen not available")
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "year.mp3")
        with open(path, "wb") as fh:
            fh.write((b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20)
        tags = ID3()
        tags.add(TIT2(encoding=3, text="Absolute"))
        tags.add(TDRC(encoding=3, text="2005-08-30"))
        tags.save(path)
        meta = server.read_tags({"path": path})
        self.assertEqual(meta["year"], "2005")
        self.assertEqual(meta["v"], 8)
        pub = server.public_track(
            {"id": "y1", "title": "Absolute", "artist": "TFK",
             "album": "The Art of Breaking", "folder": "PVIII - C",
             "year": "2005", "art": True})
        self.assertEqual(pub["year"], "2005")
        html = (pathlib.Path(__file__).parent
                / "public/index.html").read_text()
        self.assertIn("function titleWithYear(t)", html)
        self.assertIn("title + ' \\u00b7 ' + t.year", html)
        self.assertIn(
            "meta.querySelector('.title').textContent="
            "titleWithYear(t);", html)
        self.assertIn(
            "$('nowTitle').textContent=titleWithYear(t);", html)
        # Fullscreen close: upper-left, always visible.
        self.assertIn("body.fullplayer #fsBtn { position:absolute;",
                      html)
        fs = html.split("body.fullplayer #fsBtn {", 1)[1][:700]
        self.assertIn("left:12px", fs)
        # Jan 1 2027: mirror Aero Awake -- same row/size/shape.
        self.assertIn("top:28px", fs)
        self.assertIn("width:44px; height:44px", fs)
        self.assertIn("border-radius:50%", fs)
        self.assertNotIn("right:12px", fs)
        self.assertIn("visibility:visible", fs)
        self.assertIn("z-index:70", fs)


    def test_miniplayer_art_truth_dec30(self):
        # v1.2.99: fetched cover counts immediately; playback
        # snapshot overlays server truth over stale page state.
        old_enriched = server.has_enriched_art
        old_tracks = server.TRACKS
        old_state = server._PLAYBACK["state"]
        try:
            server.has_enriched_art = lambda track: True
            pub = server.public_track(
                {"id": "creed1", "title": "With Arms Wide Open",
                 "artist": "Creed", "album": "With Arms Wide Open",
                 "folder": "PVIII - S", "year": "1999",
                 "art": False, "embedded_art": True,
                 "placeholder_art": True})
            self.assertTrue(pub["art"])
            self.assertEqual(pub["art_v"], "c2")
            server.TRACKS = {"creed1": {
                "id": "creed1", "title": "With Arms Wide Open",
                "artist": "Creed", "album": "With Arms Wide Open",
                "folder": "PVIII - S", "year": "1999",
                "art": False, "embedded_art": True,
                "placeholder_art": True, "duration": 274.7}}
            import time as _time
            server._PLAYBACK["state"] = {
                "track": {"id": "creed1", "title": "With Arms Wide Open",
                          "art": True},
                "playing": True, "position": 10.0,
                "duration": 274.7, "updated_at": _time.time()}
            snap = server.playback_snapshot()
            track = snap["state"]["track"]
            self.assertTrue(track["art"])
            self.assertEqual(track["art_v"], "c2")
            self.assertEqual(track["year"], "1999")
        finally:
            server.has_enriched_art = old_enriched
            server.TRACKS = old_tracks
            server._PLAYBACK["state"] = old_state


    def test_tap_play_never_self_cancels_dec31(self):
        # v1.3.5: skip forward twice -> "Tap play to start", and
        # tapping Play never worked. pointerdown resume fired
        # before the click, flipped audio.paused=false, and
        # togglePlay read the tap as a pause.
        html = (pathlib.Path(__file__).parent
                / "public/index.html").read_text()
        self.assertIn("e.target.closest('#playBtn')", html)
        self.assertIn("const wedged = pendingPlay || audio.error", html)
        self.assertIn("u !== audio.src", html)
        # Execute the tap sequence in Node against the real
        # guard + toggle decision shape: pointerdown on Play
        # must not resume, click must choose play, not pause.
        import shutil as _shutil, subprocess as _sp
        node = _shutil.which("node")
        if node:
            script = """
let paused=true, pendingPlay=true, wantPlaying=true, current={id:'x'};
let resumed=0, played=0, pausedByToggle=0;
function tryPlay(){ paused=false; played++; }
function resumeIfWanted(){ resumed++; tryPlay(); }
// pointerdown handler guard, verbatim shape from index.html
function pointerdown(onPlayBtn){
  if (onPlayBtn) return;
  if (pendingPlay && wantPlaying && current && paused) resumeIfWanted();
}
function togglePlay(){
  const wedged = pendingPlay;
  if (paused || wedged){ pendingPlay=false; tryPlay(); }
  else { pausedByToggle++; paused=true; }
}
pointerdown(true); togglePlay();   // tap on Play itself
if (resumed!==0 || played!==1 || pausedByToggle!==0 || paused)
  throw new Error('tap on Play self-cancelled');
paused=true; pendingPlay=true; played=0;
pointerdown(false);                // tap anywhere else resumes
if (resumed!==1 || paused) throw new Error('elsewhere tap broke');
console.log('ok');
"""
            proc = _sp.run([node, "-e", script],
                           capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ok", proc.stdout)


class ToastFolderPickerTests(unittest.TestCase):
    """v1.3.6: toast must not overlay the open folder picker."""

    def test_toast_suppressed_and_queued_while_picker_open(self):
        html = (pathlib.Path(__file__).parent
                / "public/index.html").read_text(encoding="utf-8")
        # CSS suppression while picker open (toast + next-load).
        self.assertIn("body.folder-open #toast", html)
        self.assertIn("body.folder-open #nextLoad", html)
        # toast() queues instead of showing over the shelves.
        self.assertIn("pendingToast = {msg, ms}", html)
        # Opening tucks a showing toast away; closing flushes it.
        self.assertIn("document.body.classList.add('folder-open')",
                      html)
        self.assertIn("document.body.classList.remove('folder-open')",
                      html)
        self.assertIn("toast(p.msg, p.ms)", html)
        # Execute the queue/flush shape in Node.
        import shutil as _shutil, subprocess as _sp
        node = _shutil.which("node")
        if node:
            script = """
let menuHidden=true, pendingToast=null, shown=[];
function toast(msg, ms){
  if (!menuHidden){ pendingToast={msg,ms}; return; }
  shown.push(msg);
}
function closeFolderMenu(){ menuHidden=true;
  if (pendingToast){ const p=pendingToast; pendingToast=null;
    toast(p.msg,p.ms); } }
toast('Ready where you left off at 1:08');
menuHidden=false;                       // picker opens
toast('Shuffle On');                    // queued, not shown
if (shown.length!==1) throw new Error('toast over picker');
closeFolderMenu();                      // flushes queued toast
if (shown[1]!=='Shuffle On') throw new Error('queue not flushed');
console.log('ok');
"""
            proc = _sp.run([node, "-e", script],
                           capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ok", proc.stdout)


class PrinceAliArtTests(unittest.TestCase):
    """v1.3.11: Prince Ali art + duplicate cleanup (Dec 31)."""

    def test_prince_ali_curated_cover_dec31(self):
        o = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "Disney - Aladdin - Prince Ali.mp3")]
        self.assertEqual(o["title"], "Prince Ali (Instrumental)")
        self.assertEqual(o["artist"], "Disney")
        track = {"filename": "Disney - Aladdin - Prince Ali.mp3",
                 "title": o["title"], "album": o["album"]}
        path = server.curated_art_path(track)
        self.assertTrue(path and path.endswith(
            "aladdin-soundtrack.jpg"))
        pub = server.public_track(
            {"id": "prince1", "title": o["title"],
             "artist": "Disney", "album": o["album"],
             "folder": "PVIII - S",
             "filename": track["filename"], "art": False,
             "embedded_art": True, "placeholder_art": True})
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)


class HeartbreakerArtTests(unittest.TestCase):
    """v1.3.12: Heartbreaker Idol art + label (Dec 31)."""

    def test_heartbreaker_curated_cover_dec31(self):
        o = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "Jordin Sparks - Heartbreaker.mp3")]
        self.assertEqual(o["title"],
                         "Heartbreaker (American Idol Live)")
        self.assertEqual(o["album"], "American Idol Season 6")
        track = {"filename": "Jordin Sparks - Heartbreaker.mp3",
                 "title": o["title"], "album": o["album"]}
        path = server.curated_art_path(track)
        self.assertTrue(path and path.endswith(
            "jordin-sparks-debut.jpg"))
        pub = server.public_track(
            {"id": "heart1", "title": o["title"],
             "artist": "Jordin Sparks", "album": o["album"],
             "folder": "PVIII - S",
             "filename": track["filename"], "art": False,
             "embedded_art": False, "placeholder_art": False})
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)


class BabyGirlArtTests(unittest.TestCase):
    """v1.3.13: Baby Girl year + real cover (Dec 31)."""

    def test_baby_girl_curated_cover_dec31(self):
        o = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "Sugarland - Baby Girl.mp3")]
        self.assertEqual(o["album"], "Twice the Speed of Life")
        self.assertEqual(o["year"], "2004")
        track = {"filename": "Sugarland - Baby Girl.mp3",
                 "title": o["title"], "album": o["album"]}
        path = server.curated_art_path(track)
        self.assertTrue(path and path.endswith(
            "twice-the-speed-of-life.jpg"))
        pub = server.public_track(
            {"id": "baby1", "title": o["title"],
             "artist": "Sugarland", "album": o["album"],
             "folder": "PVIII - S",
             "filename": track["filename"], "art": True,
             "embedded_art": True, "placeholder_art": False})
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)


class PictureEtArtTests(unittest.TestCase):
    """v1.3.14: Picture to Burn art + E.T. modest cover."""

    def test_picture_to_burn_dec31(self):
        o = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "Taylor Swift - Picture To Burn.mp3")]
        self.assertEqual(o["album"], "Taylor Swift")
        self.assertEqual(o["year"], "2006")
        path = server.curated_art_path(
            {"filename": "Taylor Swift - Picture To Burn.mp3",
             "title": o["title"], "album": o["album"]})
        self.assertTrue(path and path.endswith(
            "taylor-swift-debut.jpg"))

    def test_et_katy_perry_modest_cover_dec31(self):
        for fn in ("12 Track 12 1.m4a", "12 ET.m4a"):
            o = server.DISPLAY_OVERRIDES[("PVIII - S", fn)]
            self.assertEqual(o["title"], "E.T.")
            self.assertEqual(o["artist"], "Katy Perry")
            self.assertEqual(o["album"], "Teenage Dream")
            self.assertEqual(o["year"], "2010")
            path = server.curated_art_path(
                {"filename": fn, "title": o["title"],
                 "album": o["album"]})
            self.assertTrue(path and path.endswith(
                "teenage-dream-clothed-blurred.jpg"))
            pub = server.public_track(
                {"id": "et1", "title": o["title"],
                 "artist": o["artist"], "album": o["album"],
                 "folder": "PVIII - S", "filename": fn,
                 "art": True, "embedded_art": True,
                 "placeholder_art": False})
            self.assertTrue(pub["art"])
            self.assertEqual(pub["art_v"],
                             "curated" + server.CURATED_ART_VERSION)


class NeverSayNeverArtTests(unittest.TestCase):
    """v1.3.15: Never Say Never year + album (Dec 31)."""

    def test_never_say_never_dec31(self):
        o = server.DISPLAY_OVERRIDES[
            ("PVIII - S", "The Fray- Never Say Never.mp3")]
        self.assertEqual(o["artist"], "The Fray")
        self.assertEqual(o["album"], "The Fray")
        self.assertEqual(o["year"], "2009")
        path = server.curated_art_path(
            {"filename": "The Fray- Never Say Never.mp3",
             "title": o["title"], "album": o["album"]})
        self.assertTrue(path and path.endswith(
            "the-fray-self-titled.jpg"))
        pub = server.public_track(
            {"id": "nsn1", "title": o["title"],
             "artist": o["artist"], "album": o["album"],
             "folder": "PVIII - S",
             "filename": "The Fray- Never Say Never.mp3",
             "art": True, "embedded_art": True,
             "placeholder_art": False})
        self.assertTrue(pub["art"])
        self.assertEqual(pub["art_v"],
                         "curated" + server.CURATED_ART_VERSION)


if __name__ == "__main__":
    unittest.main()
