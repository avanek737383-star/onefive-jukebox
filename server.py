#!/usr/bin/env python3
"""ONEFIVE Jukebox — stream Andrew's own music library from the NUC.

Tailnet-only. Serves files in place from ONEFIVE (never copies them),
with HTTP Range support so iOS Safari can seek. Tag metadata (title /
artist / album / duration / cover art) is read with mutagen in a
background indexer and cached, because a full tag scan of 5,000+ files
on exFAT takes minutes; the library is browsable by filename/folder
immediately and enriches as indexing progresses.
"""
import hashlib
import html
import json
import math
import mimetypes
import os
import re
import subprocess
import threading
import time
import unicodedata
from functools import lru_cache
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC = os.path.join(APP_DIR, "public")
ROOT = os.environ.get(
    "JUKEBOX_ROOT",
    "/media/onefive/00. All Music Playlists Revamped LOCAL",
)
HOST = os.environ.get("JUKEBOX_HOST", "127.0.0.1")
PORT = int(os.environ.get("JUKEBOX_PORT", "8116"))
CACHE_PATH = os.path.join(APP_DIR, ".index-cache.json")
# Durable resume state (v1.2.94, Andrew Dec 28, 2026): iOS evicts
# the Aero/Safari page after a few background minutes, taking the
# audio element (and any in-page state) with it. The NUC keeps the
# last song + timestamp on disk instead, so returning reloads that
# exact spot, paused and ready. Processing/state lives on the NUC;
# the phone is just a window onto it.
RESUME_PATH = os.environ.get(
    "JUKEBOX_RESUME_STATE", os.path.join(APP_DIR, ".resume-state.json"))
ART_CACHE_DIR = os.path.join(APP_DIR, ".art-cache")
# Curated cover art Andrew supplies himself (v1.2.37), kept
# in the repo so it survives cache clears and deploys.
COVERS_DIR = os.path.join(APP_DIR, "covers")
# Transcoded MP3s (Opus/Ogg/WMA) cached as real files (v1.2.22):
# a live ffmpeg pipe has no Content-Length, so iOS sees an endless
# stream -- player duration "-:--", no seeking, and stall recovery
# cannot resume mid-song so it restarts from 0 (Andrew, Dec 16,
# 2026, Hyrule Circuit screen-off). A cached file serves with
# Range like everything else. Only ~22 tracks need this.
TRANSCODE_CACHE_DIR = os.environ.get(
    "JUKEBOX_TRANSCODE_CACHE", os.path.join(APP_DIR, ".transcode-cache"))
_TRANSCODE_BUILDING = set()
_TRANSCODE_LOCK = threading.Lock()
AUDIO_EXTS = {".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".wma", ".aac"}
# Formats iOS Safari cannot play natively, plus lossless FLAC/WAV:
# a 4:14 FLAC is 30 MB at ~968 kbps, so the tap-to-play blob
# download crawled (29% pill, stall at 17s, seek-to-0 dead,
# Andrew Dec 19, 2026, You're to Blame). 192k MP3 is 5.9 MB.
TRANSCODE_EXTS = {".wma", ".opus", ".ogg", ".flac", ".wav"}
# Sleep/long-form tracks (Andrew, Dec 21, 2026): "white noise
# 24 hrs" is a 3.3 GB 320 kbps MP3. Locked-phone playback
# crackled -- iOS throttles network with the screen off, and at
# 320 kbps the buffer drains 3.3x faster than it needs to for
# noise. Tracks this long serve a cached 96 kbps derived MP3
# (same duration, same seek, original untouched on ONEFIVE);
# until the derived file lands, the original streams as before.
LONG_TRACK_MIN_SECONDS = 2 * 3600
LONG_TRACK_MIN_BYTES = 100 * 1024 * 1024
LONG_TRACK_BITRATE = "128k"
# Derived file is a 30-minute seamless loop, not a full-length
# re-encode: 24 h at 96k would take ~100 min to build on this
# NUC (measured Dec 21, 2026) and still be 1 GB to stream. A
# 30-min 128k loop is ~29 MB -- small enough for the client's
# blob cache, so locked playback needs no network at all.
# 10 s crossfade makes the loop point inaudible in noise.
LONG_LOOP_SECONDS = 1800
LONG_LOOP_XFADE = 10
# Lossless used to be on-demand only, but a first play then
# arrives as a live pipe: iOS reports only the buffered-so-far
# duration (This Is Love showed 0:40 of 3:20, Andrew, Dec 31,
# 2026) and stall recovery restarts from 0. Warm FLAC/WAV too
# -- sequential, smallest first, niced -- so first plays are
# seekable files. ~424 FLACs land over the first hours.
WARM_TRANSCODE_EXTS = {".wma", ".opus", ".ogg", ".flac", ".wav"}
SKIP_DIRS = {"Quarantine 2", "_quarantine_dupes", "$RECYCLE.BIN", "System Volume Information"}
# Whitelisted static assets (favicon / install icons), path -> (file, type).
STATIC_FILES = {
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
}
CONTENT_TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".flac": "audio/flac", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".opus": "audio/opus", ".wma": "audio/x-ms-wma",
}

TRACKS = {}          # id -> track dict
ORDER = []           # ids sorted by folder/path
FOLDERS = {}         # top folder -> count
INDEX_STATE = {"indexed": 0, "total": 0, "done": False, "started": None}
ENRICH_STATE = {"checked": 0, "fetched": 0, "borrowed": 0,
                "queued": 0, "missing": 0, "done": False}
LOCK = threading.Lock()

# Some shelves were tagged as compilations: the artist tag holds a
# playlist label ("Christmas Mix", "Workout Mix", "StudyMusic3")
# and the same generic
# cover art was stamped over the real album art, while the true artist
# survived in the album-artist tag and the album tag stayed correct
# (verified Dec 15, 2026: 46/47 Christmas tracks; 380 Study Music
# tracks, 349 with a real album-artist). The files are never
# rewritten; the jukebox resolves the display artist from album-artist
# for those tracks and caches real album art fetched by album lookup.
GENERIC_ARTIST_RE = re.compile(
    r"(\bmix\s*$|^(non)?studymusic(notai|ai)?\d*$|^gagp$)",
    re.IGNORECASE)
# Album tags stamped with the same playlist labels (the PVIII shelves
# carried album "NonStudyMusic" with the eagle/flag cover).
GENERIC_ALBUM_RE = re.compile(
    r"^(non)?studymusic(notai|ai)?\d*$", re.IGNORECASE)

# Various-artist compilation series whose embedded cover is the
# compilation's generic sleeve, not the song's album art (Andrew,
# Dec 16, 2026: Skillet "Hero" wore Promo Only pink circles and
# Matchbox Twenty "3 A.M." wore a KISA volume cover; audited 119
# tracks in these series before the duplicate Hero was removed).
# Deliberately narrow: an artist's own Greatest Hits / Best Of /
# Collection and soundtrack albums keep their real covers. For
# these tracks the compilation sleeve is never served; real art
# is fetched by exact artist+title instead, files untouched.
COMPILATION_ALBUM_RE = re.compile(
    r"^(?:promo only\b|kisa,|now that[\u2019']s what i call|"
    r"wow hits \d{4}\b|bravo(?:: the hits| hits)\b|"
    r"radio 538: hitzone|top hits usa\b|ytv big fun party mix|"
    r"x \d{4}: \d+ christian rock hits|hits for kids\b|"
    r"creamfields \d{4}\b|juno awards \d{4}\b|"
    r"country hits \d{4}\b|smash hits(?::|\b)|"
    r"absolute smash hits\b|just the hits \d{4}\b|"
    r"the essential pop sampler\b|"
    r"simply groovy: new music sampler\b|"
    r"paste magazine sampler\b|career sampler\b|"
    r"sampler(?: \d+)?$|the playlist: kids party\b|"
    r"100% hits\b|hits of the nineties\b|"
    r"superstar country hits\b|hot wheels hot hits\b|"
    r"latest & greatest r&b hits\b|"
    r"essential r&b:.*\bhits\b|best of y2k hits\b|"
    r"70s hits:|101 ultimate 80s\b|"
    r"\u00f63 greatest hits \d+\b|greatest hits \d{4}\b|"
    r"christmas greatest hits\b|"
    r"now best - that[\u2019']s what i call music|"
    r".*\bsampler\b.*)",
    re.IGNORECASE)


def is_compilation_album(album):
    return bool(album and COMPILATION_ALBUM_RE.search(album.strip()))


def compilation_album(track):
    return bool(track.get("compilation_album")
                or is_compilation_album(track.get("album", "")))


def needs_real_art(track):
    """Embedded art must not be served: stamped playlist cover,
    gradient placeholder cover, various-artist compilation
    sleeve, or a curated override naming the canonical album
    (Hero -> Awake, 3 A.M. -> Yourself or Someone Like You)."""
    return bool(track.get("stamped_art")
                or track.get("placeholder_art")
                or track.get("replace_art")
                or compilation_album(track))


# Gradient placeholder covers (Andrew, Dec 30, 2026): hundreds of
# PVIII tracks carry a generated 700x700 gradient tile with the
# album name in white type instead of the real cover (207 files /
# 71 distinct covers on PVIII - C alone, e.g. Seventh Day
# Slumber "The Anthem of Angels", Nine Lashes "World We View").
# They counted as embedded art, so the enrichment pass never
# fetched the real cover. The generator's JPEG fingerprint is
# exact: 700x700, JFIF 1.01 at 1x1 density, and its two
# quantization tables -- genuine 700px covers from other sources
# do not share all three. Placeholder tracks are treated like
# stamped art: never served, real cover borrowed/fetched into
# .art-cache instead. Files are never rewritten.
_PLACEHOLDER_QUANT_HASHES = {
    "77d55da235", "bc6ae4d8b6"}


def is_placeholder_art(data):
    """True for the generated gradient placeholder cover."""
    if not data or len(data) > 60000 or data[:2] != b"\xff\xd8":
        return False
    i = 2
    dims = None
    quants = set()
    jfif = None
    while i < len(data) - 4:
        if data[i] != 0xFF:
            return False
        marker = data[i + 1]
        if marker == 0xDA:  # start of scan: header done
            break
        if i + 4 > len(data):
            return False
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if length < 2 or i + 2 + length > len(data):
            return False
        seg = data[i + 4:i + 2 + length]
        if marker == 0xE0:
            jfif = seg[:12]
        elif marker == 0xDB:
            quants.add(hashlib.sha256(seg).hexdigest()[:10])
        elif marker in (0xC0, 0xC1, 0xC2) and len(seg) >= 5:
            dims = (int.from_bytes(seg[3:5], "big"),
                    int.from_bytes(seg[1:3], "big"))
        i += 2 + length
    return (dims == (700, 700)
            and quants == _PLACEHOLDER_QUANT_HASHES
            and jfif == b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01")

# The two stamped playlist covers themselves, by SHA-256 of the
# embedded image bytes (audited Dec 15, 2026 across every generic
# track without real art): the eagle/flag cover stamped on 320
# tracks -- 319 of them on the Study shelf, where Andrew's
# screenshot showed a wall of eagles -- and the grandparents-shelf
# flag cover on 23. Suppressing by image hash, not by playlist
# label, keeps genuine embedded covers on generic-labelled tracks
# (Beans and Brainwaves / Refill My Focus on Study, four Suno
# tracks on Non Study Music - AI) while the stamped covers are
# never served anywhere, Study included.
STAMPED_ART_HASHES = {
    # Eagle/flag playlist cover (108,528 bytes).
    "e6a768473d6e954a56ef186a2e013a0813f001604656eb850fbd7b0fea49fef7",
    # Grandparents-shelf flag cover (97,854 bytes).
    "194aa9a5fe8071290b2c0494129aff130c632a5767368aa5faf66458e884acba",
}

# The grandparents shelf (GGPS III, formerly Z2. GGP - Songz (1))
# is the same stamp pattern
# with one twist: 121 of its 180 tracks carry artist "GaGP" and the
# same flag cover, and unlike Christmas/Study the true artist did
# NOT survive in album-artist (empty on all 121). The album tag did
# survive, and each stamped album is a single-artist album, so the
# display artist is resolved from a curated album map verified
# against the shelf tracklists Dec 15, 2026. "Greatest Hits" is the
# one ambiguous album (Doors and Doobie Brothers tracks interleaved),
# split by title. Files are never rewritten.
GGP_ALBUM_ARTISTS = {
    "bookends": "Simon & Garfunkel",
    "live at carnegie hall": "Bill Withers",
    "beatles white album": "The Beatles",
    "home sweet home": "Alisa Jones",
    "an evening with george shearing and mel torme":
        "George Shearing & Mel Torm\u00e9",
    "songs you know by heart": "Jimmy Buffett",
    "essentials": "Dr. John",
}
GGP_DOORS_TITLES = {
    "hello i love you", "light my fire", "people are strange",
    "love me two times", "riders on the storm", "break on through",
    "roadhouse blues live", "touch me", "l a woman", "love her madly",
    "the ghost song", "the end",
}
NON_ARTISTS = {"various artists", "various", "unknown artist", "[unknown]"}

# Curated display overrides (Dec 15, 2026 audit), keyed by
# (folder, filename). Files are never rewritten. The six
# "NonStudyMusicNotAI"-stamped tracks outside the Study shelf:
# Alice/Run Through the Jungle resolve from album-artist, Kutless
# from its FLAC albumartist tag, and these three had no surviving
# artist tag -- LOCASH and Led Zeppelin identified by exact title
# plus duration match on iTunes (183.5s / 274.7s), "You Really Got
# Me" (4:12, audio-joiner rip) matches no known version, so it
# honestly shows Unknown artist. The two Led Zeppelin entries are
# mis-identified tags: "01 Black Dog.mp3" (4:55, track 1) was
# labelled "The Train Kept A Rollin'" / The Last Concert -- Andrew
# heard Black Dog playing -- and "03 You Shook Me.mp3" (track 3 of
# Led Zeppelin I) was labelled "Nobody's Fault but Mine" /
# Mothership. generic_artist=True marks their embedded covers as
# stamped/wrong so real art is borrowed/fetched instead.
# The four George Winston "Forest" entries below (Dec 15, 2026,
# Andrew's screenshot): their album tag was stamped away, and the
# song-title art lookup can never match -- iTunes titles the three
# Snowman pieces 'Three Pieces from "the Snowman": ...' and the
# file spells "Tamarack" as "Tramarack" -- so they kept showing
# the stamped eagle cover while their Forest siblings got the real
# cover by exact title. Naming the album re-keys the lookup to
# artist+album, which matches. Track numbers/titles/durations are
# Forest tracks 1/10/11/12. The two James Horner entries at the
# end (Dec 15, 2026 Study eagle sweep) are Back to Titanic
# tracks 3/10 (durations match); naming the album re-keys the
# art lookup from song title (no match: iTunes lists the album
# as "Back to Titanic (More Music from the Motion Picture)")
# to artist+album.
DISPLAY_OVERRIDES = {
    ("PVIII - S", "01 Beach Boys (feat. Mike Love & Bru.mp3"):
        {"artist": "LOCASH", "album": "", "generic_artist": True},
    ("PVIII - S", "05 Your Time Is Gonna Come.mp3"):
        {"artist": "Led Zeppelin", "album": "Led Zeppelin",
         "album_artist": "Led Zeppelin", "generic_artist": True},
    ("PVIII - S", "03 You Really Got Me.mp3"):
        {"title": "You Really Got Me", "artist": "", "album": "",
         "generic_artist": True},
    ("PVIII - C", "Kutless - Not What You See - BEC Recordings (youtube).flac"):
        {"title": "Not What You See", "artist": "Kutless",
         "album": "", "generic_artist": True},
    ("PVIII - S", "01 Black Dog.mp3"):
        {"title": "Black Dog", "artist": "Led Zeppelin",
         "album": "Led Zeppelin IV", "album_artist": "Led Zeppelin",
         "generic_artist": True},
    ("PVIII - S", "03 You Shook Me.mp3"):
        {"title": "You Shook Me", "artist": "Led Zeppelin",
         "album": "Led Zeppelin", "album_artist": "Led Zeppelin",
         "generic_artist": True},
    ("Study Music XII.VIII", "01 Tramarack Pines.m4a"):
        {"album": "Forest", "album_artist": "George Winston",
         "generic_artist": True},
    ("Study Music XII.VIII", "10 Walking in the Air.m4a"):
        {"album": "Forest", "album_artist": "George Winston",
         "generic_artist": True},
    ("Study Music XII.VIII", "11 Building the Snowman.m4a"):
        {"album": "Forest", "album_artist": "George Winston",
         "generic_artist": True},
    ("Study Music XII.VIII",
     "12 The Snowman's Music Box Dance.m4a"):
        {"album": "Forest", "album_artist": "George Winston",
         "generic_artist": True},
    ("Study Music XII.VIII", "03 Alexander's Ragtime Band.m4a"):
        {"album": "Back to Titanic", "album_artist": "James Horner",
         "generic_artist": True},
    ("Study Music XII.VIII", "10 Shore Never Reached.m4a"):
        {"title": "A Shore Never Reached", "album": "Back to Titanic",
         "album_artist": "James Horner", "generic_artist": True},
    # The 5-hour Wonder soundtrack's filename parses as artist
    # "Super Mario Wonder" / title "OST 2" (Andrew, Dec 16,
    # 2026); display it like its VGM - Full siblings. The
    # duplicate Opus copy misfiled in PVIII - S was removed the
    # same day, leaving this MP3 the one canonical copy.
    ("VGM - Full", "Super Mario Wonder - OST 2.mp3"):
        {"title": "Super Mario Bros. Wonder OST",
         "artist": "Nintendo", "album": ""},
    # Compilation-sleeve tracks with a known canonical album
    # (Andrew, Dec 16, 2026): the files are tagged to Promo Only /
    # KISA compilations, so display and art lookup use the real
    # album instead. replace_art keeps the compilation sleeve
    # from ever being served while the real cover is fetched.
    ("PVIII - C", "01 Hero.m4a"):
        {"title": "Hero", "artist": "Skillet", "album": "Awake",
         "album_artist": "Skillet", "generic_artist": True,
         "replace_art": True},
    ("PVIII - S", "03 3 am.m4a"):
        {"title": "3 A.M.", "artist": "Matchbox Twenty",
         "album": "Yourself or Someone Like You",
         "album_artist": "Matchbox Twenty", "generic_artist": True,
         "replace_art": True},
    # Wii Sports Resort OST (Andrew, Dec 16, 2026): the joined
    # file's tags say title "Mix by audio-joiner.com" with the
    # composer repeated dozens of times, and its embedded cover
    # is the audio-joiner logo. Display it properly; Andrew's
    # supplied Wuhu Island cover is in CURATED_ART_OVERRIDES.
    ("VGM - Full", "Wii Sports Resort OST.mp3"):
        {"title": "Wii Sports Resort OST",
         "artist": "Ryo Nagamatsu", "album": "Wii Sports Resort",
         "album_artist": "Ryo Nagamatsu"},
    # Two Odyssey OST files sit side by side in VGM - Full
    # (Andrew, Dec 16, 2026): the tagged 320 kbps
    # "Super Mario Odyssey OST.mp3" (4h10m, embedded art) and
    # this untagged ~255 kbps "OST 2" rip (4h07m, no art),
    # whose filename parses as title "OST 2" by artist
    # "Super mario Odyssey". Keep both; differentiate the
    # second with the "(OST 2)" suffix from its own filename
    # so the pair never reads as one track listed twice.
    # Super Mario Run OST (Andrew, Dec 19, 2026): joined FLAC
    # tagged title "Mix by audio-joiner.com", no artist; art correct.
    # Girl Like You (Andrew, Dec 19, 2026): filename/duration
    # 3:13 identify it; tags wrongly say You’re the Love...
    ("Austins, Daves, Forrest Gump OST CDs", "Girl Like You.mp3"):
        {"title": "Girl Like You", "artist": "Jason Aldean",
         "album": "Rearview Town", "album_artist": "Jason Aldean"},
    # Chris Tomlin (Dec 19, 2026): PVIII - C root copy is
    # tagged "Track 06"; the same filename/duration copy in the
    # Heyboer subfolder is tagged I Will Rise with art.
    ("PVIII - C", "06 Track 06.m4a"):
        {"title": "I Will Rise", "artist": "Chris Tomlin",
         "album": "", "album_artist": "Chris Tomlin"},
    # Super Bass (Andrew, Dec 19, 2026): no album tag and artist
    # misspelled "Niki Minaj", so art lookup could never match.
    ("PVIII - S", "07 Superbass.m4a"):
        {"title": "Super Bass", "artist": "Nicki Minaj",
         "album": "Pink Friday", "album_artist": "Nicki Minaj"},
    # Kelly Clarkson (Andrew, Dec 19, 2026): tags say "I Do Not
    # Hook Up (instrumental version)" but the audio has vocals;
    # filename, provenance and 3:29 duration identify it as
    # My Life Would Suck Without You. replace_art drops the
    # wrong embedded single cover for the real album cover.
    ("PVIII - S", "Kelly Clarkson - My Life Would Suck Without You.mp3"):
        {"title": "My Life Would Suck Without You",
         "artist": "Kelly Clarkson", "album": "All I Ever Wanted",
         "album_artist": "Kelly Clarkson", "replace_art": True},
    ("VGM - Full", "Super Mario Run OST.flac"):
        {"title": "Super Mario Run OST",
         "artist": "Nintendo", "album": "Super Mario Run",
         "album_artist": "Nintendo"},
    ("VGM - Full", "Super mario Odyssey - OST 2.mp3"):
        {"title": "Super Mario Odyssey OST (OST 2)",
         "artist": "Nintendo", "album": ""},
    # Wii Sports title theme (Andrew, Dec 16, 2026): the lone
    # original-Wii-Sports track sat buried in the Brawl/Project M
    # disk-project subfolder tagged to that album; he had it moved
    # up into VGM NF & EDM proper (a single track, not a full OST)
    # and supplied the Wii Sports box art for it -- and for the
    # full OST AGY is merging, via CURATED_ART_PATTERNS below.
    ("VGM NF & EDM", "R16 - Wii Sports - Title Theme.mp3"):
        {"title": "Wii Sports - Title Theme",
         "artist": "Nintendo", "album": "Wii Sports",
         "album_artist": "Nintendo"},
    # Two Brawl OST files sit side by side in VGM - Full
    # (Andrew, Dec 16, 2026): his 99% instrumental cut
    # (7h20m) and the full 100% singing original (8h18m).
    # They are different recordings, so keep both and name
    # the difference instead of listing one title twice.
    ("VGM - Full", "Super Smash Bros Brawl 99% ins.mp3"):
        {"title": "Super Smash Bros. Brawl OST "
                  "(99% Instrumental)",
         "artist": "Nintendo",
         "album": "Super Smash Bros. Brawl",
         "album_artist": "Nintendo"},
    ("VGM - Full", "Super Smash Bros Brawl Full 100% singing.mp3"):
        {"title": "Super Smash Bros. Brawl OST "
                  "(Full 100% Singing)",
         "artist": "Nintendo",
         "album": "Super Smash Bros. Brawl",
         "album_artist": "Nintendo"},
    # Five giant OSTs AGY merged from playlists and shelved in
    # VGM - Full (Andrew, Dec 16, 2026): the merged files carry
    # no tags, so display them like their VGM - Full siblings
    # instead of raw filenames with no artist. Their covers are
    # Andrew-supplied box art in CURATED_ART_PATTERNS below.
    # Breath of the Wild was re-shelved complete (6h23m) on
    # Dec 16, 2026 from a single file Andrew supplied, remuxed
    # WebM->Opus losslessly. Smash Ultimate landed complete
    # the same day (26h40m, all 381 tracks merged by AGY
    # after the bot-gated 35 were retried) and was shelved
    # in VGM - Full. Tears of the Kingdom landed complete
    # the same day too (215/215 tracks, 11h02m, merged by
    # AGY after its 5 blocked tracks were retried) under
    # the same filename its override already keyed on.
    ("VGM - Full",
     "The Legend of Zelda - Breath of the Wild Soundtrack.opus"):
        {"title": "The Legend of Zelda: Breath of the Wild OST",
         "artist": "Nintendo",
         "album": "The Legend of Zelda: Breath of the Wild",
         "album_artist": "Nintendo"},
    ("VGM - Full",
     "The Legend of Zelda - Tears of the Kingdom Soundtrack.opus"):
        {"title": "The Legend of Zelda: Tears of the Kingdom OST",
         "artist": "Nintendo",
         "album": "The Legend of Zelda: Tears of the Kingdom",
         "album_artist": "Nintendo"},
    ("VGM - Full", "Go Vacation VGM Soundtrack.opus"):
        {"title": "Go Vacation OST",
         "artist": "Bandai Namco", "album": "Go Vacation",
         "album_artist": "Bandai Namco"},
    ("VGM - Full", "Wii Sports Music.opus"):
        {"title": "Wii Sports OST",
         "artist": "Nintendo", "album": "Wii Sports",
         "album_artist": "Nintendo"},
    ("VGM - Full", "Punch Out!! - Soundtracks.flac"):
        {"title": "Punch-Out!! OST",
         "artist": "Nintendo", "album": "Punch-Out!!",
         "album_artist": "Nintendo"},
    ("VGM - Full",
     "Super Smash Bros. Ultimate Music OST Soundtrack.opus"):
        {"title": "Super Smash Bros. Ultimate OST",
         "artist": "Nintendo",
         "album": "Super Smash Bros. Ultimate",
         "album_artist": "Nintendo"},
    # Angels Among Us (Andrew, Dec 31, 2026): the PVIII - S copy
    # nested under Randy Travis/Unknown Album showed the missing-
    # art placeholder. It is not Randy Travis at all -- decoded
    # audio is bit-identical (same MD5, same 262.87s) to the
    # Alabama copy in Christmas Mix III, and the song is
    # Alabama's. The wrong artist also poisoned art lookup
    # (no Randy Travis recording matches), so naming Alabama
    # lets it borrow the Christmas copy's embedded cover via
    # the same-artist+title donor path. File untouched.
    ("PVIII - S", "Angels Among Us.MP3"):
        {"title": "Angels Among Us", "artist": "Alabama",
         "album_artist": "Alabama"},
    # Angry Chair twice (Andrew, Dec 31, 2026): not a duplicate.
    # The 4:36 copy is the MTV Unplugged live recording and the
    # 4:48 copy is the studio cut from Greatest Hits (2001),
    # but both title tags read plain "Angry Chair", so the pair
    # looked like one song listed twice. Name the difference
    # from its own filename/album, like the Brawl OST pair.
    ("PVIII - S", "Alice in Chains - Angry Chair (MTV Unplugged).mp3"):
        {"title": "Angry Chair (MTV Unplugged)",
         "artist": "Alice in Chains", "album": "MTV Unplugged",
         "album_artist": "Alice in Chains"},
    # All Your Life (Andrew, Dec 31, 2026): the PVIII - S root
    # copy showed the missing-art placeholder. Its title tag
    # reads "Love All Your Life" -- the lyric, not the song
    # name -- with no album or cover, so exact artist+title
    # art lookup could never match and the miss was negative-
    # cached under the wrong title. It is "All Your Life",
    # track 4 of The Band Perry's self-titled debut (2010),
    # 3:52: the nested Heyboer copy of the same filename is
    # tagged with that title (album tag a love-songs
    # compilation, embedded cover a gradient placeholder, real
    # debut cover already fetched), and the root copy's
    # provenance comment names that same Heyboer source path.
    # Both copies share this (folder, filename) key, so both
    # display the canonical title/album; the corrected key
    # also leaves the wrong-title negative cache behind and
    # the enrichment pass fetches the debut cover. Files
    # untouched.
    ("PVIII - S", "04 Love All Your Life.m4a"):
        {"title": "All Your Life", "artist": "The Band Perry",
         "album": "The Band Perry",
         "album_artist": "The Band Perry", "year": "2010"},
    # Prince Ali (Andrew, Dec 31, 2026): showed no art, and a
    # second copy ("Aladin -  Prince Ali", Disney/Unknown Album)
    # was decoded-audio identical to this root copy, so the
    # duplicate was quarantined on ONEFIVE+ONETB and this
    # correctly-named copy kept. Its embedded cover is the
    # 700x700 gradient placeholder (suppressed) and the
    # "[Disney]" artist tag could never exact-match art
    # lookup, so display it cleanly and serve the Aladdin
    # soundtrack sleeve from CURATED_ART_OVERRIDES below.
    # File untouched. (Same day, Ain't No Other Man: three
    # copies of one recording -- root 260k AAC with the Back
    # to Basics cover, a nested AAC decoded-identical to it,
    # and a 128k MP3 "radio edit" of the same recording whose
    # placeholder cover showed as missing art. Root kept,
    # both duplicates quarantined on ONEFIVE+ONETB.)
    ("PVIII - S", "Disney - Aladdin - Prince Ali.mp3"):
        {"title": "Prince Ali (Instrumental)",
         "artist": "Disney",
         "album": "Disney\u2019s Karaoke Series: Aladdin",
         "album_artist": "Disney"},
    # Heartbreaker (Andrew, Dec 31, 2026): showed no art, and
    # at 1:21 it looked like a snippet. It is not a truncated
    # studio song -- there is no studio release to find (no
    # iTunes match, not on any Jordin Sparks album). This is
    # her American Idol season 6 Top 16 performance of Pat
    # Benatar\u2019s "Heartbreaker" (Mar 7, 2007), ripped from
    # the broadcast (album tag "aiByRequestDotCom", LimeWire
    # provenance), and 1:21 is the full TV-performance length:
    # it starts at full level and decays naturally over the
    # last two seconds rather than cutting off mid-phrase.
    # No full-length studio version exists elsewhere in the
    # library (ONEFIVE/ONETB hold only this copy). Label it
    # for what it is and serve her debut-album sleeve from
    # CURATED_ART_OVERRIDES below. File untouched.
    ("PVIII - S", "Jordin Sparks - Heartbreaker.mp3"):
        {"title": "Heartbreaker (American Idol Live)",
         "artist": "Jordin Sparks",
         "album": "American Idol Season 6",
         "album_artist": "Jordin Sparks", "year": "2007"},
    # Baby Girl (Andrew, Dec 31, 2026): showed no year and a
    # generic "I'm A Single Mom" sleeve. The LimeWire rip is
    # tagged album "Premium Quality Tunes" with no year, so
    # lookup dressed it in a compilation cover. It is
    # Sugarland's debut single from Twice the Speed of Life
    # (2004); display that and serve the real sleeve from
    # CURATED_ART_OVERRIDES below. File untouched.
    ("PVIII - S", "Sugarland - Baby Girl.mp3"):
        {"title": "Baby Girl", "artist": "Sugarland",
         "album": "Twice the Speed of Life",
         "album_artist": "Sugarland", "year": "2004"},
    # Picture to Burn (Andrew, Dec 31, 2026): showed no art
    # and album "Not Found". The LimeWire rip's album tag is
    # literally that, so lookup could never match. It is
    # track 2 of Taylor Swift's self-titled debut (2006);
    # display that and serve the debut sleeve from
    # CURATED_ART_OVERRIDES below. File untouched.
    ("PVIII - S", "Taylor Swift - Picture To Burn.mp3"):
        {"title": "Picture to Burn", "artist": "Taylor Swift",
         "album": "Taylor Swift",
         "album_artist": "Taylor Swift", "year": "2006"},
    # E.T. (Andrew, Dec 31, 2026): showed as "ET" by Unknown
    # artist with no year, wearing the Teenage Dream sleeve
    # (Katy Perry nude in cotton-candy clouds). Two copies of
    # the same recording live on the shelf ("12 Track 12 1"
    # at the root and "12 ET" under Unknown Artist/Unknown
    # Album, same size/duration), both untagged. It is
    # Katy Perry's "E.T." from Teenage Dream (2010); display
    # that for both and serve a modest curated sleeve --
    # loose oversized hoodie and sweatpants AI-generated on,
    # whole body blurred over the clothing, face/clouds/
    # advisory label sharp -- from CURATED_ART_OVERRIDES
    # below. Files untouched.
    ("PVIII - S", "12 Track 12 1.m4a"):
        {"title": "E.T.", "artist": "Katy Perry",
         "album": "Teenage Dream",
         "album_artist": "Katy Perry", "year": "2010"},
    ("PVIII - S", "12 ET.m4a"):
        {"title": "E.T.", "artist": "Katy Perry",
         "album": "Teenage Dream",
         "album_artist": "Katy Perry", "year": "2010"},
    # Never Say Never (Andrew, Dec 31, 2026): showed no year
    # and album "Chillseeker". The LimeWire rip is tagged
    # with that album and no year at all. It is from The
    # Fray's self-titled album (2009, iTunes catalog);
    # display that and serve the self-titled sleeve from
    # CURATED_ART_OVERRIDES below. File untouched.
    ("PVIII - S", "The Fray- Never Say Never.mp3"):
        {"title": "Never Say Never", "artist": "The Fray",
         "album": "The Fray",
         "album_artist": "The Fray", "year": "2009"},
}


# Curated cover-art overrides (v1.2.37), keyed by filename so
# they survive shelf moves and display-title fixes. Andrew
# supplied the Super Mario Bros. Wonder box art himself on
# Dec 16, 2026: both library copies of the 5-hour OST (the
# VGM - Full MP3 and the PVIII - S Opus) had no embedded art
# and no iTunes match to fetch. Files are never rewritten;
# the cropped square lives in covers/ and is served at the
# normal /api/art/<id> URL.
CURATED_ART_OVERRIDES = {
    "Super Mario Wonder - OST 2.mp3": "super-mario-bros-wonder.jpg",
    "Super Mario Bros Wonder OST.opus": "super-mario-bros-wonder.jpg",
    # Andrew-supplied Wuhu Island image, center-cropped square
    # (Dec 16, 2026); wins over the fetched Wikipedia sleeve.
    "Wii Sports Resort OST.mp3": "wii-sports-resort.jpg",
    # Andrew supplied the Super Mario Galaxy 2 art himself too
    # (Dec 16, 2026); the 2.2-hour OST in VGM - Full had no
    # embedded cover. Cropped square, file untouched.
    "Super Mario Galaxy 2 Original Soundtrack (2010).mp3":
        "super-mario-galaxy-2.jpg",
    # Andrew supplied the Super Mario Galaxy art himself too
    # (Dec 16, 2026); the 2.2-hour OST in VGM - Full had no
    # embedded cover, only the fetched Wikipedia sleeve, which
    # his image now wins over. Cropped square, file untouched.
    "Super Mario Galaxy OST.mp3": "super-mario-galaxy.jpg",
    # Andrew supplied the ABC Wipeout: The Game box art himself
    # (Dec 16, 2026) -- a perfect square, as he noted. It wins
    # over the fetched Wikipedia sleeve, which is the 1995
    # futuristic racer: a different Wipeout entirely. The
    # audio file is untouched.
    "Wipeout - The Game OST (online-audio-converter.com).mp3":
        "wipeout-the-game.jpg",
    # Andrew supplied the New Super Mario Bros. Wii art
    # himself (Dec 16, 2026, already square); it wins over
    # the fetched Wikipedia sleeve. Keyed by exact filename,
    # so Newer Super Mario Bros. Wii (a different, fan-made
    # game) is not dressed in this cover. File untouched.
    "New Super Mario Bros Wii OST.mp3":
        "new-super-mario-bros-wii.jpg",
    # Andrew supplied the Nintendo Switch Sports box art
    # himself (Dec 16, 2026, already square); it wins over
    # the fetched VGM sleeve. File untouched.
    "Nintendo Switch Sports OST.mp3":
        "nintendo-switch-sports.jpg",
    # Andrew supplied the Wii Sports box art himself (Dec 16,
    # 2026) -- a perfect square. It covers the title theme moved
    # into VGM NF & EDM and wins over the Project M title-screen
    # art that track wore in the Brawl disk-project folder.
    "R16 - Wii Sports - Title Theme.mp3": "wii-sports.jpg",
    # Andrew supplied the Super Smash Bros. Brawl box art
    # himself (Dec 16, 2026, already square). Keyed to the
    # two giant VGM - Full OST files only -- the individual
    # Brawl/Project M disk-project tracks keep their own
    # fetched game art, and Project M stays Project M.
    "Super Smash Bros Brawl 99% ins.mp3":
        "super-smash-bros-brawl.jpg",
    "Super Smash Bros Brawl Full 100% singing.mp3":
        "super-smash-bros-brawl.jpg",
    # Andrew supplied the Super Smash Bros. Ultimate key art
    # himself (Dec 16, 2026); center-cropped square (he noted
    # it would need a little cropping). Keyed by exact filename
    # to the giant VGM - Full OST and the Ashley's Song single,
    # NOT pattern-keyed: Brawl disk-project tracks carry
    # "Ultimate Expanded Soundtrack" in their album tag and
    # must not be dressed in Ultimate art. Files untouched.
    "Super Smash Bros Ultimate OST.mp3":
        "super-smash-bros-ultimate.jpg",
    "Super Smash Bros. Ultimate Music OST Soundtrack.opus":
        "super-smash-bros-ultimate.jpg",
    "Ashley's Song - Super Smash Bros. Ultimate Soundtrack "
    "[zjEcKBEiw1Y].opus":
        "super-smash-bros-ultimate.jpg",
    # Andrew supplied the New Super Mario Bros. U Deluxe box
    # art himself (Dec 16, 2026, near-square; center-cropped).
    # Keyed by exact filename to the giant VGM - Full OST, so
    # New Super Mario Bros. 2 / Wii keep their own covers and
    # the fetched VGM sleeve is beaten. File untouched.
    "New Super Mario Bros. U OST [xO9SC_goXUM].mp3":
        "new-super-mario-bros-u-deluxe.jpg",
    # Andrew supplied the Mario Kart Wii box art himself
    # (Dec 16, 2026); cropped square. It wins over the fetched
    # Wikipedia sleeve for the VGM - Full OST. Keyed by exact
    # filename, so Mario Kart 7 / 8 tracks keep their own art.
    # File untouched.
    "Mario Kart Wii OST.m4a": "mario-kart-wii.jpg",
    # Andrew supplied the FlingSmash box art himself (Dec 16,
    # 2026, already square); it wins over the fetched VGM
    # sleeve for the VGM - Full OST. File untouched.
    "Flingsmash OST.mp3": "flingsmash.jpg",
    # Andrew supplied the Super Mario Odyssey box art himself
    # (Dec 16, 2026, near-square; center-cropped). Keyed by
    # exact filename to both giant VGM - Full OST recordings,
    # so they wear the same cover while their display titles
    # keep the two different rips distinguishable. It wins
    # over the tagged copy's embedded art and the fetched VGM
    # sleeve. Files untouched.
    "Super Mario Odyssey OST.mp3": "super-mario-odyssey.jpg",
    "Super mario Odyssey - OST 2.mp3":
        "super-mario-odyssey.jpg",
    # Andrew supplied the Super Mario 3D World box art himself
    # (Dec 16, 2026); center-cropped square. Keyed by exact
    # filename to the giant VGM - Full OST, so the Bowser's
    # Fury singles (whose album tag also says 3D World) keep
    # their own Bowser's Fury cover. It wins over the fetched
    # VGM sleeve. File untouched.
    "Super Mario 3D World OST.mp3":
        "super-mario-3d-world.jpg",
    # Nintendo mood mixes (Andrew, Dec 16, 2026): the four
    # "Nintendo music for/to..." mixes in VGM - Full all wore
    # one identical fetched sleeve, so Andrew picked something
    # fun -- swim-trunks Mario, Tiara, and a Power Moon from
    # Odyssey, center-cropped square. Keyed by exact filename
    # to the four mixes only; Wii Music Collection and the
    # Float Away mixes keep their own sleeves. Files untouched.
    "Nintendo music for when being alone finally feels "
    "peaceful.mp3": "nintendo-mixes.jpg",
    "Nintendo music to help you feel less overwhelmed.mp3":
        "nintendo-mixes.jpg",
    "Nintendo music to Slow Down to.mp3": "nintendo-mixes.jpg",
    "Nostalgic Nintendo music for a cozy morning.mp3":
        "nintendo-mixes.jpg",
    # Andrew supplied the Sonic the Hedgehog 2 title-screen
    # art himself (Dec 16, 2026); center-cropped square.
    # Keyed by exact filename to the giant VGM - Full OST,
    # so the Sonic Adventure / CD / Heroes singles in the
    # Brawl disk-project folder keep their own art. It wins
    # over the fetched VGM sleeve. File untouched.
    "Sonic The Hedgehog 2 (Gensis + Mega Drive).mp3":
        "sonic-the-hedgehog-2.jpg",
    # Ultra Dance 10 cover blur (Andrew, Dec 31, 2026): the
    # embedded sleeve for Live Your Life shows a woman in a
    # bikini top. Andrew asked for her body blurred from the
    # shoulders down, face and lettering untouched. The
    # blurred square lives in covers/ and wins over the
    # embedded art; the audio file is untouched.
    "T.I. ft Rihanna - Live Your Life.mp3":
        "ultra-dance-10-clothed-blurred.jpg",
    # Prince Ali (Andrew, Dec 31, 2026): embedded cover is the
    # gradient placeholder and "[Disney]" never matches art
    # lookup; serve the Aladdin soundtrack sleeve. Keyed by
    # exact filename so other Disney tracks keep their own.
    "Disney - Aladdin - Prince Ali.mp3":
        "aladdin-soundtrack.jpg",
    # Heartbreaker (Andrew, Dec 31, 2026): the Idol broadcast
    # rip has no embedded art and no catalog match to fetch;
    # serve the self-titled debut sleeve (taken from the
    # library\u2019s own "One Step At A Time" embedded cover).
    "Jordin Sparks - Heartbreaker.mp3":
        "jordin-sparks-debut.jpg",
    # Baby Girl (Andrew, Dec 31, 2026): embedded/fetched art
    # was a generic single-mom compilation sleeve; serve the
    # Twice the Speed of Life cover.
    "Sugarland - Baby Girl.mp3":
        "twice-the-speed-of-life.jpg",
    # Picture to Burn (Andrew, Dec 31, 2026): album tag
    # "Not Found", no art; serve the Taylor Swift debut
    # sleeve.
    "Taylor Swift - Picture To Burn.mp3":
        "taylor-swift-debut.jpg",
    # E.T. (Andrew, Dec 31, 2026): Teenage Dream sleeve
    # shows Katy Perry nude in clouds; Andrew asked for her
    # whole body blurred. Loose oversized hoodie/sweatpants
    # generated on (not tight), blur kept over the whole
    # body/clothing, face and clouds sharp. Keyed to both
    # untagged copies of the track.
    "12 Track 12 1.m4a":
        "teenage-dream-clothed-blurred.jpg",
    "12 ET.m4a":
        "teenage-dream-clothed-blurred.jpg",
    # Never Say Never (Andrew, Dec 31, 2026): album tag
    # "Chillseeker", no year; serve The Fray self-titled
    # sleeve so the corrected album keeps its real cover.
    "The Fray- Never Say Never.mp3":
        "the-fray-self-titled.jpg",
}
# Pattern-keyed curated covers, for soundtracks Andrew supplied
# art for before the audio landed (Go Vacation box art, Dec 16,
# 2026, while AGY was still merging the OST playlist into one
# file): matched against filename/title/album so the cover
# applies automatically whatever the merged file ends up named,
# and to any individual Go Vacation tracks shelved later.
CURATED_ART_PATTERNS = [
    (re.compile(r"go[\s_-]*vacation", re.I), "go-vacation.jpg"),
    # Wii Sports (not Resort, not Switch Sports): Andrew supplied
    # the box art Dec 16, 2026 while AGY merges the full OST, so
    # it applies automatically when that file is shelved, whatever
    # it is named. Resort keeps its own Wuhu Island cover above.
    (re.compile(r"wii[\s_-]*sports(?![\s_-]*resort)", re.I),
     "wii-sports.jpg"),
    # Mario Kart 8 Deluxe (Andrew supplied the box art Dec 16,
    # 2026): pattern-keyed so the merged OST in VGM - Full and
    # the single MK8 tracks in VGM NF & EDM (Hyrule Circuit,
    # N64 Rainbow Road) all wear it, and any Deluxe OST shelved
    # later does too. Mario Kart 7 / Wii do not match.
    (re.compile(r"mario[\s_-]*kart[\s_-]*8", re.I),
     "mario-kart-8-deluxe.jpg"),
    # Mario Kart 7 (Andrew supplied the box art Dec 16, 2026,
    # already square): pattern-keyed so the giant VGM - Full
    # OST and the Rainbow Road single in VGM NF & EDM both
    # wear it, winning over the fetched VGM sleeve. Mario
    # Kart 8 / Wii do not match. Files untouched.
    (re.compile(r"mario[\s_-]*kart[\s_-]*7\b", re.I),
     "mario-kart-7.jpg"),
    # Punch-Out!! (Andrew supplied the Wii box art Dec 16,
    # 2026, while AGY merges the 60-track OST playlist into
    # one file): pattern-keyed so it applies automatically
    # when that file is shelved, whatever it is named, and
    # to any individual Punch-Out!! tracks added later.
    (re.compile(r"punch[\s_-]*out", re.I), "punch-out.jpg"),
    # Breath of the Wild (Andrew supplied the box art Dec 16,
    # 2026, already square, while AGY merges the 123-track OST
    # playlist into one file): pattern-keyed so it applies
    # automatically when that file is shelved, whatever it is
    # named, and to any individual BOTW tracks added later.
    # Tears of the Kingdom and other Zelda tracks do not match.
    (re.compile(r"breath[\s_-]*of[\s_-]*the[\s_-]*wild|\bbotw\b",
                re.I),
     "breath-of-the-wild.jpg"),
    # Tears of the Kingdom (Andrew supplied the box art Dec 16,
    # 2026, already square, while AGY merges the OST playlist
    # into one file): pattern-keyed so it applies automatically
    # when that file is shelved, whatever it is named, and to
    # any individual TOTK tracks added later. Breath of the
    # Wild and other Zelda tracks do not match.
    (re.compile(r"tears[\s_-]*of[\s_-]*the[\s_-]*kingdom|\btotk\b",
                re.I),
     "tears-of-the-kingdom.jpg"),
    # Bowser's Fury (Andrew supplied the box art Dec 16, 2026,
    # near-square; center-cropped): pattern-keyed so the giant
    # VGM - Full OST and the individual Bowser's Fury singles
    # in VGM NF & EDM (Crisp Climb Castle, Mount Magmeow, Lake
    # Lapcat, Riding Plessie) all wear it, winning over the
    # fetched VGM sleeve. Giga Bowser, Bowser's Castle, and
    # Bowser's Victory Theme do not match. Files untouched.
    (re.compile(r"bowser(?:'s|_s|s)?[\s_-]*fury", re.I),
     "bowsers-fury.jpg"),
]
# Bumped when a curated cover changes, so browsers drop the
# day-long art cache (same trick as AI_COVER_VERSION).
CURATED_ART_VERSION = "31"


def curated_art_path(track):
    """Repo-kept cover Andrew supplied for this track, or None."""
    name = CURATED_ART_OVERRIDES.get(track.get("filename", ""))
    if not name:
        haystack = " ".join(str(track.get(k, "")) for k in
                            ("filename", "title", "album"))
        for pattern, cover in CURATED_ART_PATTERNS:
            if pattern.search(haystack):
                name = cover
                break
    if not name:
        return None
    path = os.path.join(COVERS_DIR, name)
    return path if os.path.isfile(path) else None


def is_generic_artist(artist):
    if not artist:
        return False
    # Spaced/punctuated spellings of the stamp ("Non Study Music
    # Not AI") compact to the same label.
    compact = re.sub(r"[^a-z0-9]+", "", artist.lower())
    if re.fullmatch(r"(non)?studymusic(notai|ai)?\d*", compact):
        return True
    return bool(GENERIC_ARTIST_RE.search(artist.strip()))


def is_generic_album(album):
    if not album:
        return False
    compact = re.sub(r"[^a-z0-9]+", "", album.lower())
    return bool(GENERIC_ALBUM_RE.match(compact)
                or is_generic_artist(album))


def resolve_artist(artist, album_artist, album="", title=""):
    """Return (display_artist, was_generic_playlist_label)."""
    if artist and artist.strip().lower() == "gagp":
        album_key = norm_album(album)
        if album_key == "greatest hits":
            mapped = ("The Doors" if norm_text(title) in GGP_DOORS_TITLES
                      else "The Doobie Brothers")
            return mapped, True
        if album_key in GGP_ALBUM_ARTISTS:
            return GGP_ALBUM_ARTISTS[album_key], True
    if (is_generic_artist(artist) and album_artist
            and not is_generic_artist(album_artist)
            and album_artist.strip().lower() not in NON_ARTISTS):
        return album_artist, True
    if is_generic_artist(artist):
        # A playlist label is never a display artist: with nothing
        # to resolve from, the UI honestly says Unknown artist.
        return "", True
    return artist, False


def norm_text(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = text.encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    return re.sub(r"\s+", " ", text)


def norm_search(text):
    """Search key that folds apostrophe styles together.

    Andrew searched "You\u2019re" on his iPhone (Dec 15, 2026) and
    MercyMe's "You're to Blame" never appeared: iOS smart
    punctuation types a curly apostrophe, the tag carries a
    straight one, and the filename is "You_re To Blame" -- three
    spellings, zero matches. Removing apostrophes (curly or
    straight) and underscores between letters makes you're /
    you\u2019re / youre / you_re all the same key, on both the
    query and the track side."""
    text = re.sub(r"['\u2018\u2019\u02bc`\u00b4]", "", text or "")
    text = re.sub(r"(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])", "", text)
    return norm_text(text)


@lru_cache(maxsize=None)
def _squeeze_repeats(word):
    return re.sub(r"(.)\1+", r"\1", word)


def _edit_distance(a, b):
    """Damerau (adjacent transposition counts as one) distance."""
    rows = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            row.append(min(rows[-1][j] + 1, row[j - 1] + 1,
                           rows[-1][j - 1] + cost))
            if (i > 1 and j > 1 and ca == b[j - 2]
                    and a[i - 2] == cb):
                row[j] = min(row[j], rows[-2][j - 2] + 1)
        rows.append(row)
    return rows[-1][-1]


@lru_cache(maxsize=65536)
def _word_close(word, token):
    """Is a typed word a plausible typo of a library word?

    Andrew searched "torrero" (Dec 15, 2026) for Goose's "Torero"
    and got "Nothing matches" -- one doubled letter hid the song.
    A word counts as close when squeezing doubled letters makes
    them equal ("torrero"/"torero", "helllo"/"hello") or the edit
    distance is 1 (2 for words of 8+ letters). Short words never
    fuzz: "cat" must not summon every "car"."""
    if len(word) < 4:
        return False
    limit = 1 if len(word) <= 7 else 2
    if abs(len(word) - len(token)) > limit and word[0] != token[0]:
        # Squeezed equality needs the same first letter, and the
        # length gap already rules out the edit-distance pass.
        return False
    if word[0] == token[0]:
        squeezed = _squeeze_repeats(word)
        if len(squeezed) >= 3 and squeezed == _squeeze_repeats(token):
            return True
    if abs(len(word) - len(token)) > limit:
        return False
    if limit == 1 and word[0] != token[0] and word[-1] != token[-1]:
        return False  # one edit cannot change both ends
    return _edit_distance(word, token) <= limit


def norm_album(text):
    norm = norm_text(text)
    norm = re.sub(r"\s+disc\s*\d+$", "", norm)
    return re.sub(r"\s+(ep|single)$", "", norm)


def norm_album_relaxed(text):
    """Album key ignoring edition dressing, for a second-pass
    artwork match after the exact pass fails ("Merry Christmas
    (Deluxe Anniversary Edition)" ~ "Merry Christmas", and
    "Back to Titanic (More Music from the Motion Picture)" ~
    "Back to Titanic")."""
    norm = norm_album(re.sub(r"\([^)]*\)", " ", text or ""))
    norm = re.sub(r"\b(deluxe|expanded|anniversary|remaster(ed)?|"
                  r"special|edition|version)\b", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


def norm_title_relaxed(text):
    """Title key ignoring feat./remaster dressing, second pass."""
    title = re.sub(r"\s*[\(\[].*?[\)\]]\s*$", "", text or "")
    title = re.sub(r"\s+-\s+(remaster(ed)?|live|mono|stereo).*$", "",
                   title, flags=re.IGNORECASE)
    title = re.sub(r"\s+(feat\.?|ft\.?|featuring)\s+.*$", "",
                   title, flags=re.IGNORECASE)
    return norm_text(title)


def primary_artist(artist):
    """Artist without featured guests, for artwork matching."""
    return re.split(r"\s+(?:feat\.?|ft\.?|featuring|with)\s+|\s*,\s*|\s*&\s*",
                    artist or "", flags=re.IGNORECASE)[0].strip()


def _artist_norms(artist):
    norms = set()
    for value in (artist, primary_artist(artist)):
        norm = norm_text(value)
        norms.add(norm)
        # "The Temptations" ~ "Temptations", "Hootie and the
        # Blowfish" ~ "Hootie & The Blowfish" (Dec 19, 2026 art
        # audit: both spellings sat artless in GGPS/PVIII).
        norms.add(re.sub(r"^the ", "", norm))
        norms.add(re.sub(r"\band\b", "", norm).replace("  ", " ").strip())
        norms.add(re.sub(r"^the ", "",
                         re.sub(r"\band\b", "", norm)).replace(
                             "  ", " ").strip())
    return norms


def artist_matches(result_artist, artist):
    want = _artist_norms(artist)
    got = _artist_norms(result_artist)
    return bool(want & got) and "" not in (want & got)


# Tag spellings iTunes will never match: renamed acts (Lady
# Antebellum -> Lady A, Pink -> P!nk), plain typos from the
# Heyboer-era tags, and stage-name shortenings. Lookup only;
# display artist stays as tagged (Dec 19, 2026).
ARTIST_ALIASES = {
    "rhianna": "Rihanna", "niki minaj": "Nicki Minaj",
    "boys ii men": "Boyz II Men", "greenday": "Green Day",
    "lady antebellum": "Lady A", "pink": "P!nk",
    "lafy gaga": "Lady Gaga", "dannity kane": "Danity Kane",
    "jamie oneal": "Jamie O'Neal",
    "hootie and the blowfish": "Hootie & The Blowfish",
    "kc and jo jo": "K-Ci & JoJo", "reba": "Reba McEntire",
    "p diddy": "Diddy", "seether and amy lee": "Seether",
    "gary allen": "Gary Allan", "michael buble": "Michael Bubl\u00e9",
    "ferrente & teicher": "Ferrante & Teicher",
    "t-3655471-nickelback": "Nickelback",
}


def alias_artist(artist):
    return ARTIST_ALIASES.get((artist or "").strip().lower(), artist)


# Shelf renames must not orphan Favorites/recent (stored client-side
# by track id) or the index cache (keyed by track id): ids are hashed
# from the path, so a renamed top folder is mapped back to its old
# name for id purposes only. "VGM Not Full & EDM" became
# "VGM NF & EDM" on Dec 15, 2026 so the folder dropdown entry and
# its song count fit on one line on Andrew's phone. The same day,
# after Dads Other CDs merged into the Purchased shelves, Andrew
# renamed "PVII - C" / "PVII - S" to "PVIII - C" / "PVIII - S".
# On Dec 16, 2026 Andrew dropped the sort-forcing prefixes from
# the canonical shelves so they file alphabetically in the
# dropdown: "00. Study Music XII.VIII", "01. Non Study Music -
# AI", "Z. Christmas Mix III", and "Z2. GGP - Songz (1)" became
# "Study Music XII.VIII", "Non Study Music - AI",
# "Christmas Mix III", and "GGPS III" (Good Grandparents Songs,
# version III).
LEGACY_FOLDER_NAMES = {
    "VGM NF & EDM": "VGM Not Full & EDM",
    "PVIII - C": "PVII - C",
    "PVIII - S": "PVII - S",
    "Study Music XII.VIII": "00. Study Music XII.VIII",
    "Non Study Music - AI": "01. Non Study Music - AI",
    "Christmas Mix III": "Z. Christmas Mix III",
    "GGPS III": "Z2. GGP - Songz (1)",
}

# Individual tracks Andrew moved between shelves (Dec 16, 2026:
# the Cellofourte "Awake and Alive" -- a Skillet tribute -- sat
# in Loose files and belongs in PVIII - C). Map the new path
# back to the old one for id purposes, same reason as above.
LEGACY_TRACK_RELS = {
    os.path.join("PVIII - C", "04 Awake and Alive (1).m4a"):
        "04 Awake and Alive (1).m4a",
    # Wii Sports title theme moved Dec 16, 2026 from the Brawl/
    # Project M disk-project subfolder up into VGM NF & EDM
    # proper at Andrew's word; hash the old path so favorites,
    # recent, and the index cache survive the move.
    os.path.join("VGM NF & EDM",
                 "R16 - Wii Sports - Title Theme.mp3"):
        os.path.join(
            "VGM NF & EDM", "Disk Projects",
            "super smash bros brawl plus super smash bros brawl "
            "project m ost",
            "R16 - Wii Sports - Title Theme.mp3"),
    # Glee Cast "Run the World (Girls)" moved Jan 1, 2027 from
    # PVIII - S (the only Glee Cast track there; the Christmas
    # album lives in Christmas Mix III) into GGP at Andrew's
    # word, renamed from "08 Track 08 1.m4a". Hash the old
    # PVII - S path so favorites/recent/index cache survive.
    os.path.join("GGPS III", "GGP - Songz",
                 "Glee Cast - Run the World (Girls).m4a"):
        os.path.join(
            "PVII - S", "TRNSFR", "New", "heyboer music lib",
            "Unknown Artist", "Unknown Album",
            "08 Track 08 1.m4a"),
}


def track_id(rel):
    if rel in LEGACY_TRACK_RELS:
        rel = LEGACY_TRACK_RELS[rel]
    # The grandparents shelf's inner folder dropped its "Z2. "
    # prefix the same day ("GGPS III/Z2. GGP - Songz" ->
    # "GGPS III/GGP - Songz"); hash the full old path.
    inner = os.path.join("GGPS III", "GGP - Songz") + os.sep
    if rel.startswith(inner):
        rel = (os.path.join("Z2. GGP - Songz (1)", "Z2. GGP - Songz")
               + os.sep + rel[len(inner):])
        return hashlib.sha1(
            rel.encode("utf-8", "surrogateescape")).hexdigest()[:16]
    parts = rel.split(os.sep, 1)
    if len(parts) == 2 and parts[0] in LEGACY_FOLDER_NAMES:
        rel = LEGACY_FOLDER_NAMES[parts[0]] + os.sep + parts[1]
    return hashlib.sha1(rel.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def guess_title_artist(filename):
    stem = os.path.splitext(filename)[0]
    stem = re.sub(r"^\d{1,3}[\s.\-_]+", "", stem).strip()
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        title = re.sub(r"^(?:0\d\s*-|0\d|\d+\s*-)\s+", "",
                       title.strip()).strip() or title.strip()
        return title, artist.strip()
    return stem, ""


def title_sort_key(track):
    """Persistent A-Z order for every song list: by the visible
    title (so "The Train..." files under T, where Andrew sees it),
    case/accent-insensitive, numbers in natural order, then artist
    and path as deterministic tie-breaks."""
    raw = track.get("title") or track.get("filename", "")
    # Non-Latin titles (Japanese VGM) normalize to empty; fall back
    # to the raw title so they file after Z instead of first.
    title = norm_text(raw) or raw.lower()
    natural = tuple(
        (0, int(chunk), "") if chunk.isdigit() else (1, 0, chunk)
        for chunk in re.split(r"(\d+)", title) if chunk)
    return (natural, norm_text(track.get("artist", "")),
            (track.get("folder") or "").lower(),
            (track.get("rel") or "").lower())


def scan_library():
    tracks, folders = {}, {}
    if not os.path.isdir(ROOT):
        return tracks, folders
    for dirpath, dirnames, filenames in os.walk(ROOT):
        # Dot-directories and dotfiles are never music: macOS
        # writes AppleDouble "._<name>" sidecars next to files
        # copied over SMB (one rode in with the Go Vacation OST
        # shelving, Dec 16, 2026, and scanned as a phantom
        # track with no duration).
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.startswith("."):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext not in AUDIO_EXTS:
                continue
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, ROOT)
            parts = rel.split(os.sep)
            # Root-level files get a virtual shelf. Andrew named
            # it "Zextra Misc" (Dec 16, 2026) once the white-noise
            # track was all that was left loose, so it files at
            # the bottom of the A-Z folder dropdown. Track ids
            # hash the root rel path, so favorites survive.
            folder = parts[0] if len(parts) > 1 else "Zextra Misc"
            try:
                st = os.stat(full)
            except OSError:
                continue
            title, artist = guess_title_artist(name)
            if folder == "Study Music XII.VIII" and re.match(
                    r"(?i)(EDM|SCORE)__", name):
                # Andrew's Gemini pipeline songs (1,451 audited
                # Dec 19, 2026): no tags at all, so they showed
                # raw EDM__/SCORE__ titles, no artist, no art.
                title = re.sub(r"(?i)^(EDM|SCORE)__", "",
                               os.path.splitext(name)[0])
                title = title.replace("_", " ").strip()
                artist = "Andrew Van Ek & Gemini AI"
            elif not artist and len(parts) in (3, 4):
                # Artist-folder shelves (PVIII - S/George Strait/
                # Unknown Album/...): the parent folder is the
                # artist the tags lost. Generic buckets excluded.
                parent = parts[-2]
                if parent.lower() not in (
                        "unknown artist", "unknown album", "trnsfr",
                        "compilations", "sample music", "limewire",
                        "saved", "new", "heyboer music lib",
                        folder.lower()):
                    artist = parent
            tid = track_id(rel)
            tracks[tid] = {
                "id": tid, "rel": rel, "path": full, "folder": folder,
                "subpath": os.path.dirname(rel), "filename": name, "ext": ext,
                "size": st.st_size, "mtime": int(st.st_mtime),
                "title": title, "artist": artist, "album": "",
                "album_artist": "", "generic_artist": False,
                "genre": folder, "duration": None, "art": False,
                "embedded_art": False, "stamped_art": False,
                "placeholder_art": False, "year": "",
                "compilation_album": False, "replace_art": False,
                "art_from": "",
                "indexed": False,
            }
            folders[folder] = folders.get(folder, 0) + 1
    return tracks, folders


def load_cache():
    try:
        with open(CACHE_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def save_cache(cache):
    tmp = CACHE_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(tmp, CACHE_PATH)
    except OSError:
        pass


def _first(tags, keys):
    for key in keys:
        try:
            val = tags.get(key)
        except Exception:
            val = None
        if val:
            if isinstance(val, (list, tuple)):
                val = val[0]
            text = str(val).strip()
            if text:
                return text
    return ""


def _all(tags, keys):
    """All values for the first present key, joined (comment tags on
    the Study shelf carry the encoder credit plus "Original genre:"
    as separate values; _first would only see the credit)."""
    for key in keys:
        try:
            val = tags.get(key)
        except Exception:
            val = None
        if val:
            if isinstance(val, (list, tuple)):
                return " ".join(str(v) for v in val)
            return str(val)
    return ""


def _embedded_art_data(audio):
    """Embedded cover bytes from a mutagen file, or b""."""
    if audio is None:
        return b""
    if getattr(audio, "pictures", None):
        return audio.pictures[0].data or b""
    tags = getattr(audio, "tags", None)
    if tags:
        for key, val in tags.items():
            if key.startswith("APIC"):
                return val.data or b""
            if key == "covr" and val:
                return bytes(val[0])
    return b""


def read_tags(track):
    """Return metadata dict for one file (best effort, never raises)."""
    meta = {}
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(track["path"])
    except Exception:
        return meta
    if audio is None:
        return meta
    try:
        if getattr(audio, "info", None) is not None and audio.info.length:
            meta["duration"] = round(float(audio.info.length), 1)
    except Exception:
        pass
    tags = getattr(audio, "tags", None)
    if tags:
        meta["title"] = _first(tags, ["TIT2", "\xa9nam", "title", "TITLE"])
        artist = _first(tags, ["TPE1", "\xa9ART", "artist", "ARTIST"])
        album_artist = _first(tags, ["TPE2", "aART", "albumartist",
                                     "ALBUMARTIST", "AlbumArtist",
                                     "album_artist"])
        # Two pre-Suno rips on the Study shelf ("Highway Blues", 1999,
        # composer Tony Crombie; a Symphony No. 9 movement) got
        # album-artist stamped "Suno AI" even though their comments
        # still carry the rip-era "Original genre:" marker that real
        # Suno tracks lack. Trust the composer over that stamp; with
        # no composer, leave the playlist label rather than credit AI.
        comment = _all(tags, ["COMM", "\xa9cmt", "comment", "COMMENT"])
        if (is_generic_artist(artist)
                and album_artist.strip().lower() == "suno ai"
                and "original genre:" in comment.lower()):
            album_artist = _first(tags, ["TCOM", "\xa9wrt", "composer"])
        album = _first(tags, ["TALB", "\xa9alb", "album", "ALBUM"])
        if artist:
            meta["artist"], generic = resolve_artist(
                artist, album_artist, album=album,
                title=meta.get("title", ""))
            if generic or is_generic_artist(artist):
                meta["generic_artist"] = True
        elif album_artist:
            meta["artist"] = album_artist
        if album_artist:
            meta["album_artist"] = album_artist
        # A generic playlist label in the album tag is not an album;
        # dropping it keys artwork lookup by song instead of grouping
        # every track by one artist under the label.
        meta["album"] = "" if is_generic_album(album) else album
        if is_compilation_album(album):
            meta["compilation_album"] = True
        genre = _first(tags, ["TCON", "\xa9gen", "genre", "GENRE"])
        if genre:
            meta["tag_genre"] = genre
        # Release year (Andrew, Dec 30, 2026): shown right of the
        # song title with a dot separator. Date tags arrive as
        # "2004", "2011-01-01T12:00:00Z", ID3 TDRC, etc.
        date = _first(tags, ["TDRC", "TDOR", "TYER", "\xa9day",
                             "date", "DATE", "year", "YEAR",
                             "originalyear", "ORIGINALYEAR"])
        year = re.search(r"(?:19|20)\d\d", date or "")
        if year:
            meta["year"] = year.group(0)
    # Cover art presence, and whether it is one of the stamped
    # playlist covers (hash-matched, so genuine covers on
    # generic-labelled tracks survive).
    art_data = _embedded_art_data(audio)
    if art_data:
        meta["art"] = True
        # v5: the embedded cover's own hash, so the two shared
        # Suno Sessions covers can be told apart from genuine
        # one-off AI covers (see uses_generated_ai_cover).
        meta["art_hash"] = hashlib.sha256(art_data).hexdigest()
        if meta["art_hash"] in STAMPED_ART_HASHES:
            meta["stamped_art"] = True
        if is_placeholder_art(art_data):
            meta["placeholder_art"] = True
    # A leading track number baked into the title tag ("03 You
    # Really Got Me", "07 - Wearing White") is not part of the
    # song name; real numeric titles ("21 Guns", "15 Minutes")
    # have no leading zero / dash and are preserved.
    if meta.get("title"):
        meta["title"] = re.sub(r"^(?:0\d\s*-|0\d|\d+\s*-)\s+", "",
                               meta["title"]).strip() or meta["title"]
    # Joiner/converter junk titles are not song names; dropping
    # lets filename inference (scan_library) stand.
    if re.fullmatch(r"(?i)mix by [\w.-]+\.(?:com|net|org)",
                    meta.get("title", "").strip()):
        meta.pop("title", None)
    if track.get("folder") == "Study Music XII.VIII" and re.match(
            r"(?i)(EDM|SCORE)__", track.get("filename", "")):
        meta["title"] = re.sub(
            r"(?i)^(EDM|SCORE)__", "",
            os.path.splitext(track["filename"])[0]).replace(
                "_", " ").strip()
        meta["artist"] = "Andrew Van Ek & Gemini AI"
    override = DISPLAY_OVERRIDES.get(
        (track.get("folder", ""), track.get("filename", "")))
    if override:
        meta.update(override)
    meta["v"] = 8
    return {k: v for k, v in meta.items() if v not in ("", None, False)}


def cache_usable(cached, track):
    """Old (v1) cache entries lack album-artist, so only reuse them when
    the cached artist is not a generic playlist label needing it."""
    if not cached or cached.get("mtime") != track["mtime"] \
            or cached.get("size") != track["size"]:
        return False
    meta = cached.get("meta", {})
    # A cached generic label (incl. GaGP, added Dec 15, 2026) means
    # the entry predates its resolver; re-read those files. Resolved
    # entries cache the real artist, so they stay usable.
    # A curated override added/changed after this entry was
    # cached must re-read, whatever the meta version: the
    # cached fields have to already match the override.
    override = DISPLAY_OVERRIDES.get(
        (track.get("folder", ""), track.get("filename", "")))
    if override:
        for key, value in override.items():
            if value in ("", None, False):
                if key in meta:
                    return False
            elif meta.get(key) != value:
                return False
    # v4 added stamped-art hash detection; generic-labelled tracks
    # cached before it must re-read so the eagle/flag covers are
    # recognised (and genuine covers on those tracks kept).
    if meta.get("generic_artist") and meta.get("v", 0) < 4:
        return False
    # v5 added the embedded-art hash; AI tracks cached before it
    # must re-read so shared Suno Sessions covers are recognised
    # (and genuine one-off AI covers kept).
    if re.match(r"^0\d\s*-\s+", meta.get("title", "")):
        return False
    if meta.get("v", 0) < 7 and re.match(
            r"(?i)(EDM|SCORE)__", track.get("filename", "")):
        return False
    if meta.get("v", 0) < 5 and is_ai_track(
            {"artist": meta.get("artist", "")}):
        return False
    return not is_generic_artist(meta.get("artist", ""))


def enriched_art_path(track, legacy=False):
    vgm_key = vgm_art_key(track)
    if vgm_key:
        return os.path.join(ART_CACHE_DIR, f"vgm-{vgm_key}.jpg")
    # Display artist keys the cache: album_artist is AcoustID-
    # mistagged on dozens of Heyboer tracks (Tim McGraw filed
    # under Yelawolf, Lee Ann Womack under Ramones, Dec 19,
    # 2026), which both hid covers and poisoned lookup. The
    # legacy album-artist key stays readable so covers fetched
    # under it keep serving.
    if legacy:
        artist = track.get("album_artist") or track.get("artist", "")
    else:
        artist = track.get("artist", "") or track.get("album_artist", "")
    if is_generic_artist(artist):
        artist = track.get("artist", "")
    album = track.get("album", "")
    if compilation_album(track) and not track.get("replace_art"):
        album = ""  # key by song, never by compilation sleeve
    if not artist:
        if track.get("title") and track.get("duration"):
            ident = (f"titleonly|{norm_text(track['title'])}|"
                     f"{round(track['duration'])}")
            key = hashlib.sha1(ident.encode()).hexdigest()[:20]
            return os.path.join(ART_CACHE_DIR, key + ".jpg")
        return None
    if album:
        ident = f"{norm_text(primary_artist(artist))}|{norm_album(album)}"
        # Album keys predating primary-artist normalization used the full
        # artist string; for non-featured artists they are identical.
        if primary_artist(artist) == artist:
            ident = f"{norm_text(artist)}|{norm_album(album)}"
    elif track.get("title"):
        ident = f"song|{norm_text(primary_artist(artist))}|{norm_text(track['title'])}"
    else:
        return None
    key = hashlib.sha1(ident.encode()).hexdigest()[:20]
    return os.path.join(ART_CACHE_DIR, key + ".jpg")


def apply_borrowed_art(tracks):
    """Tracks missing art borrow the embedded cover of a sibling track
    with the same artist+album (another copy of the album in the
    library often has it). Files are never touched. Returns count."""
    donors = {}
    song_donors = {}
    for t in tracks:
        if t.get("embedded_art") and not needs_real_art(t) \
                and not uses_generated_ai_cover(t) and t.get("artist"):
            if t.get("album"):
                key = (norm_text(primary_artist(t["artist"])),
                       norm_album(t["album"]))
                donors.setdefault(key, t["id"])
            if t.get("title"):
                # Same artist+title copy elsewhere in the library
                # (Chris Tomlin "Track 06" is "I Will Rise" in the
                # Heyboer subfolder, Dec 19, 2026).
                skey = (norm_text(primary_artist(t["artist"])),
                        norm_text(t["title"]))
                song_donors.setdefault(skey, t)
    borrowed = 0
    for t in tracks:
        # Recipients: no art at all, or stamped playlist art whose
        # real artist+album resolved (donors are never stamped, so
        # the eagle/flag covers themselves are never borrowed; a
        # generic-labelled track with a genuine cover keeps it).
        if uses_generated_ai_cover(t) \
                or (t.get("art") and not needs_real_art(t)) \
                or not t.get("artist"):
            continue
        donor = None
        if t.get("album"):
            donor = donors.get(
                (norm_text(primary_artist(t["artist"])),
                 norm_album(t["album"])))
        if not donor and t.get("title"):
            cand = song_donors.get(
                (norm_text(primary_artist(t["artist"])),
                 norm_text(t["title"])))
            if cand and cand["id"] != t["id"] and (
                    not t.get("duration") or not cand.get("duration")
                    or abs(t["duration"] - cand["duration"]) <= 2.5):
                donor = cand["id"]
        if donor and donor != t["id"]:
            t["art"] = True
            t["art_from"] = donor
            borrowed += 1
    return borrowed


def has_enriched_art(track):
    for legacy in (False, True):
        path = enriched_art_path(track, legacy=legacy)
        if path and os.path.isfile(path):
            return True
    return False


def choose_artwork(results, artist, album="", title=""):
    """Pick artwork only on an artist match plus an album (or, for
    song results, title) match. Exact normalized match first; a
    relaxed second pass ignores edition/feat./remaster dressing
    only, never a different album or song."""
    for relaxed in (False, True):
        for result in results:
            if not artist_matches(result.get("artistName", ""), artist):
                continue
            if album:
                got = result.get("collectionName", "")
                if relaxed:
                    if norm_album_relaxed(got) != norm_album_relaxed(album):
                        continue
                elif norm_album(got) != norm_album(album):
                    continue
            if title:
                got = result.get("trackName", "")
                if relaxed:
                    if norm_title_relaxed(got) != norm_title_relaxed(title):
                        continue
                elif norm_text(got) != norm_text(title):
                    continue
            url = result.get("artworkUrl100") or result.get("artworkUrl60") or ""
            if url:
                return re.sub(r"/\d+x\d+bb\.", "/600x600bb.", url)
    return ""


def _itunes_search(term, entity):
    query = urllib.parse.urlencode(
        {"term": term, "entity": entity, "limit": 10})
    req = urllib.request.Request(
        f"https://itunes.apple.com/search?{query}",
        headers={"User-Agent": "ONEFIVEJukebox/1.2"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp).get("results", [])


# Artist tags that are really a shelf/movie label, not a
# performer: title+duration identification is the only honest
# lookup for these (Disney soundtrack rips, Dec 19, 2026).
GENERIC_SOUNDTRACK_ARTISTS = {
    "disney", "walt disney", "disney magic", "wedding",
    "dirty dancing", "jungle book", "aladdin", "little mermaid",
    "disney - beauty and the beast", "disney - peter pan",
    "when you wish upon a star", "the lion sleeps tonight",
    "sobe", "bombshell",
}


def _deezer_search(term):
    query = urllib.parse.urlencode({"q": term, "limit": 10})
    req = urllib.request.Request(
        f"https://api.deezer.com/search?{query}",
        headers={"User-Agent": "ONEFIVEJukebox/1.2"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp).get("data", [])


def _deezer_cover_url(track, artist, title_variants, saw_results=None):
    """Deezer song lookup: exact artist + title, duration within
    10s when known. iTunes throttles this NUC to empty result
    sets for long stretches (Dec 19, 2026); Deezer's public API
    answers and carries the same album covers, so it goes first
    for song lookup and iTunes remains the album fallback."""
    for variant in title_variants:
        results = _deezer_search(f"{artist} {variant}")
        if results and saw_results is not None:
            saw_results.append(True)
        for result in results:
            if not artist_matches(
                    (result.get("artist") or {}).get("name", ""), artist):
                continue
            got = norm_title_relaxed(result.get("title", ""))
            want = norm_title_relaxed(variant)
            # Truncated tag titles ("My Baby Loves Me Just the
            # Way", "California King") prefix-match the full
            # catalogue title; artist + duration still gate.
            if got != want and not (
                    len(want) >= 12 and got.startswith(want)):
                continue
            if track.get("duration") and result.get("duration") and \
                    abs(result["duration"] - track["duration"]) > 10:
                continue
            cover = (result.get("album") or {}).get("cover_big") or \
                (result.get("album") or {}).get("cover_xl") or ""
            if cover:
                return cover
    return ""


def fetch_album_art(track):
    """Real cover art for a playlist-stamped track, b'' if no
    confident match, or None when every lookup came back empty
    (iTunes throttling returns empty result sets; that is not a
    no-match and must not be negative-cached -- it poisoned
    Kenny Chesney / Tim McGraw covers Dec 19, 2026). Album
    lookup first, then exact song lookup."""
    artist = track.get("artist", "")
    if is_generic_artist(artist) or not artist:
        artist = track.get("album_artist", "") or artist
    artist = alias_artist(artist.strip())
    album_artist = alias_artist(
        (track.get("album_artist") or "").strip())
    album = track.get("album", "")
    if album.lower() in ("not found", "<undefined>", "unknown album"):
        album = ""
    if vgm_art_key(track):
        return fetch_vgm_art(track)
    if compilation_album(track) and not track.get("replace_art"):
        album = ""  # exact song lookup, not the compilation
    saw_results = []

    def search(term, entity):
        results = _itunes_search(term, entity)
        if results:
            saw_results.append(True)
        return results

    url = ""
    # Full artist first (duos: Brooks & Dunn, Ferrante &
    # Teicher), primary-artist fallback for feat. credits.
    artist_variants = []
    for cand in (artist, primary_artist(artist), album_artist,
                 primary_artist(album_artist)):
        if cand and cand not in artist_variants \
                and not is_generic_artist(cand):
            artist_variants.append(cand)
    if artist and track.get("title") and \
            artist.strip().lower() not in GENERIC_SOUNDTRACK_ARTISTS:
        title = re.sub(r"\s*\(feat\..*?\)\s*$", "", track["title"],
                       flags=re.IGNORECASE)
        title = re.sub(r"_\d+$", "", title)
        variants = [title]
        if re.match(r"(?i)^i ", title):
            variants.append(title[2:])
        bare = re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()
        if bare and bare not in variants:
            variants.append(bare)
        for cand in artist_variants:
            if url:
                break
            try:
                url = _deezer_cover_url(track, cand, variants, saw_results)
            except Exception:
                url = ""  # Deezer down: iTunes path below stands
            if url:
                saw_results.append(True)
    for cand in artist_variants:
        if url:
            break
        if album:
            url = choose_artwork(
                search(f"{cand} {album}", "album"), cand, album=album)
        if not url and album and track.get("title"):
            # Album absent from album search (Breaking Benjamin
            # "Ember") still appears as a song result's collection.
            url = choose_artwork(
                search(f"{cand} {track['title']}", "song"),
                cand, album=album)
    if not url and artist and track.get("title"):
        title = re.sub(r"\s*\(feat\..*?\)\s*$", "", track["title"],
                       flags=re.IGNORECASE)
        title = re.sub(r"_\d+$", "", title)
        title_variants = [title]
        # "I Only Wanna Be With You" is catalogued as "Only
        # Wanna Be With You"; artist match still gates it.
        if re.match(r"(?i)^i ", title):
            title_variants.append(title[2:])
        bare = re.sub(r"\s*\([^)]*\)\s*$", "", title).strip()
        if bare and bare not in title_variants:
            title_variants.append(bare)
        for cand in artist_variants:
            for variant in title_variants:
                if url:
                    break
                url = choose_artwork(
                    search(f"{cand} {variant}", "song"),
                    cand, title=variant)
    if not url and track.get("title") and track.get("duration") and (
            not artist
            or artist.strip().lower() in GENERIC_SOUNDTRACK_ARTISTS):
        # No performer anywhere (or only a movie/shelf label):
        # exact title + duration (within 2.5s) on iTunes is a
        # confident identification. Ambiguous multi-artist
        # matches stay missing rather than wrong.
        title = re.sub(r"^\d+\s*-\s+", "", track["title"])
        title = re.sub(r"_\d+$", "", title)
        # "Aladin - Prince Ali" catalogues under the song half;
        # "When You Wish Upon A Star - Jiminy Cricket" under
        # the first half. Try both, duration still gates.
        variants = [title]
        if " - " in title:
            variants += [part.strip() for part in title.split(" - ")
                         if part.strip()]
        for variant in variants:
            if url:
                break
            try:
                dhits = {}
                dresults = _deezer_search(variant)
                if dresults:
                    saw_results.append(True)
                for result in dresults:
                    if norm_title_relaxed(
                            result.get("title", "")).replace(
                            " ", "") != norm_title_relaxed(
                            variant).replace(" ", ""):
                        continue
                    if abs((result.get("duration") or 0)
                           - track["duration"]) > 2.5:
                        continue
                    cover = (result.get("album") or {}).get(
                        "cover_big") or ""
                    if cover:
                        dhits[(result.get("artist") or {}).get(
                            "name", "")] = cover
                if len(dhits) == 1:
                    url = next(iter(dhits.values()))
                    saw_results.append(True)
                    break
            except Exception:
                pass
            hits = {}
            for result in search(variant, "song"):
                if norm_title_relaxed(
                        result.get("trackName", "")).replace(
                        " ", "") != norm_title_relaxed(variant).replace(
                        " ", ""):
                    continue
                millis = result.get("trackTimeMillis") or 0
                if abs(millis / 1000 - track["duration"]) > 2.5:
                    continue
                art = result.get("artworkUrl100") or ""
                if art:
                    hits[result.get("artistName", "")] = re.sub(
                        r"/\d+x\d+bb\.", "/600x600bb.", art)
            if len(hits) == 1:
                url = next(iter(hits.values()))
    if not url:
        return b"" if saw_results else None
    req = urllib.request.Request(
        url, headers={"User-Agent": "ONEFIVEJukebox/1.2"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = resp.read()
    return data if data[:3] == b"\xff\xd8\xff" else b""


# --- VGM cover art fetched from the internet (v1.2.39) ---------------
# Andrew, Dec 16, 2026: the VGM shelves had no album art at all --
# every one of the 419 tracks on "VGM - Full" / "VGM NF & EDM"
# showed the generic music-note placeholder, Project M included.
# iTunes exact matching can never fix these (artist tags are slot
# codes like "A20"/"N12", album tags are empty, and Nintendo
# soundtracks mostly are not on iTunes), so VGM tracks are mapped
# by game/franchise -- from folder, subpath, title, and filename --
# to that game's box art, fetched from Wikipedia's summary API
# (which returns the infobox cover) and cached presentation-side
# in .art-cache/vgm-<game>.jpg. Files are never rewritten. One
# cover per game: the whole 338-track Project M / Brawl OST folder
# shares the Project M art Andrew pointed at (seeded into the
# cache from his title-screen image; the Wikipedia Project M logo
# is the fetch fallback if the cache is ever cleared). Deca Sports
# has no Wikipedia cover at all, so it falls back to the Wii Sports
# sleeve rather than the placeholder -- Andrew's rule was art over
# no art, even snagged off the internet. The Lensko EDM singles on
# the same shelf fetch their real single covers from iTunes by
# cleaned title. Ambient "Nintendo music to..." compilations map
# to the closest game cover (Galaxy / Wii Music).
VGM_FOLDERS = {"VGM - Full", "VGM NF & EDM"}
VGM_ART_WIKI = {
    "project-m": "Project M (video game)",
    "brawl": "Super Smash Bros. Brawl",
    "ultimate": "Super Smash Bros. Ultimate",
    "deca-sports": "Wii Sports",
    "bowsers-fury": "Bowser's Fury",
    "mario-kart-8": "Mario Kart 8 Deluxe",
    "mario-kart-7": "Mario Kart 7",
    "mario-kart-wii": "Mario Kart Wii",
    "mario-galaxy-2": "Super Mario Galaxy 2",
    "mario-galaxy": "Super Mario Galaxy",
    "nsmb-2": "New Super Mario Bros. 2",
    "nsmb-u": "New Super Mario Bros. U",
    "nsmb-wii": "New Super Mario Bros. Wii",
    "mario-3d-world": "Super Mario 3D World",
    "mario-odyssey": "Super Mario Odyssey",
    "mario-wonder": "Super Mario Bros. Wonder",
    "mario-run": "Super Mario Run",
    "flingsmash": "FlingSmash",
    "fifa-09": "FIFA 09",
    "madden-13": "Madden NFL 13",
    "sonic-2": "Sonic the Hedgehog 2",
    "wipeout": "Wipeout (video game)",
    "wii-sports-resort": "Wii Sports Resort",
    "switch-sports": "Nintendo Switch Sports",
    "wii-music": "Wii Music",
}
# Ordered: first match wins, so specific games precede franchises
# (Galaxy 2 before Galaxy, Project M before Brawl).
VGM_ART_RULES = [
    (("project m", "projectm"), "project-m"),
    (("deca sports", "decasports"), "deca-sports"),
    (("smash bros ultimate", "ashley s song"), "ultimate"),
    (("smash bros brawl", "ssb main"), "brawl"),
    (("bowser s fury",), "bowsers-fury"),
    (("mario kart 8",), "mario-kart-8"),
    (("mario kart 7",), "mario-kart-7"),
    (("mario kart wii", "toad s factory"), "mario-kart-wii"),
    (("mario galaxy 2",), "mario-galaxy-2"),
    (("new super mario bros 2",), "nsmb-2"),
    (("new super mario bros u",), "nsmb-u"),
    (("super mario bros wii",), "nsmb-wii"),
    (("mario 3d world",), "mario-3d-world"),
    (("mario odyssey",), "mario-odyssey"),
    (("mario wonder", "mario bros wonder"), "mario-wonder"),
    (("mario run",), "mario-run"),
    (("flingsmash",), "flingsmash"),
    (("fifa 09",), "fifa-09"),
    (("madden nfl 13",), "madden-13"),
    (("sonic the hedgehog 2",), "sonic-2"),
    (("wipeout",), "wipeout"),
    (("wii sports resort",), "wii-sports-resort"),
    (("nintendo switch sports",), "switch-sports"),
    (("wii music",), "wii-music"),
    (("mario galaxy", "float away"), "mario-galaxy"),
    (("nintendo music", "nostalgic nintendo"), "wii-music"),
]


def vgm_art_key(track):
    """Game-cover key for a VGM-shelf track, or '' if unmapped."""
    # FIFA 09 soundtrack rips live on PVIII - S, not a VGM shelf
    # (Andrew's "1ne" screenshot, Dec 19, 2026): the album tag
    # alone maps them to the already-cached FIFA 09 cover.
    if norm_album(track.get("album", "")) in (
            "fifa 09 original soundtrack", "fifa 09 soundtrack",
            "fifa 09"):
        return "fifa-09"
    if track.get("folder") not in VGM_FOLDERS:
        return ""
    if (track.get("artist") or "").strip().lower() == "lensko":
        title = norm_text(track.get("title", "")).split()
        return "lensko-" + (title[0] if title else "single")
    hay = norm_text(" ".join(str(track.get(k, "")) for k in
                             ("title", "artist", "filename",
                              "subpath", "album")))
    for needles, key in VGM_ART_RULES:
        if any(n in hay for n in needles):
            return key
    return ""


def _to_jpeg(data):
    """Normalize fetched art (PNG box art, logos) to JPEG via
    ImageMagick, max 600px, aspect kept. b'' if it cannot."""
    if data[:3] == b"\xff\xd8\xff":
        return data
    try:
        proc = subprocess.run(
            ["magick", "-", "-resize", "600x600>", "jpg:-"],
            input=data, capture_output=True, timeout=30)
        out = proc.stdout
        return out if out[:3] == b"\xff\xd8\xff" else b""
    except Exception:
        return b""


def fetch_vgm_art(track):
    """Box art for a VGM track's game, or b'' if unmapped/no cover."""
    key = vgm_art_key(track)
    if not key:
        return b""
    url = ""
    if key.startswith("lensko-"):
        title = re.split(r"\s*[\|\uff5c\[]", track.get("title", ""))[0].strip()
        url = choose_artwork(
            _itunes_search(f"Lensko {title}", "song"),
            "Lensko", title=title)
    else:
        wiki = VGM_ART_WIKI[key]
        summary = ("https://en.wikipedia.org/api/rest_v1/page/summary/"
                   + urllib.parse.quote(wiki.replace(" ", "_"),
                                        safe="()"))
        req = urllib.request.Request(
            summary, headers={"User-Agent": "ONEFIVEJukebox/1.2"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            url = (json.load(resp).get("thumbnail") or {}).get(
                "source", "")
        # Strip tracking params. Keep Wikimedia's own thumbnail
        # size: rewriting to 600px gets a 400 for files whose
        # allowed thumb sizes do not include it (Mario Kart 7).
        url = url.split("?")[0]
    if not url:
        return b""
    req = urllib.request.Request(
        url, headers={"User-Agent": "ONEFIVEJukebox/1.2"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return _to_jpeg(resp.read())


def stamped_art_suppressed(track):
    """Stamped playlist covers (eagle/flag, hash-matched) never
    show anywhere -- the Study shelf included, after Andrew's
    Dec 15, 2026 screenshot of a wall of eagles there.
    Borrowed/fetched real art still shows everywhere, and a
    genuine embedded cover on a generic-labelled track is not
    stamped art and keeps showing."""
    return bool(track.get("stamped_art"))


# --- Generated covers for Andrew's AI songs (v1.2.33) -----------------
# Audited Dec 16, 2026: 413 of 419 tracks on "01. Non Study Music -
# AI" embed the exact same cover image, all 532 "Study Music: The
# Suno Sessions" tracks embed one other shared cover, and 283 more
# Suno tracks on the Study shelf carry only the stamped eagle
# playlist cover, which is suppressed -- no usable cover at all. Andrew asked
# for a uniquely generated cover per song, based on the title (his
# example: "5G" big inside the art for 5G Everywhere). The six AI
# tracks with genuine one-off embedded covers keep them: generation
# only replaces the two known shared covers (hash-matched, like the
# stamped playlist covers above) or missing art. Files are never
# rewritten; the cover is drawn presentation-side as SVG (instant,
# crisp at any size, new AI songs get one automatically), with a
# cached PNG rendering for Media Session lock-screen artwork, which
# does not reliably accept SVG. The drawing is deterministic per
# track, so duplicate titles / alternate takes still differ.
AI_GENERIC_ART_HASHES = {
    # Shared "Non-Study Music: The Suno Sessions" cover (122,381
    # bytes, on 413 tracks).
    "bd519a17ecfa141b3aebabf8a353ace675fdd379915681ce43e4e9c0902da1c1",
    # Shared "Study Music: The Suno Sessions" cover (90,426 bytes,
    # on 532 tracks).
    "9af9bf8f00be6135693fb1a0eac90dbab46e347daa4fd7b3162cece8f413701c",
}
AI_COVER_VERSION = "2"
_AI_PNG_LOCK = threading.Lock()

_AI_PALETTES = [
    ("#1b1035", "#6d28d9", "#ec4899", "#fbbf24"),
    ("#062a33", "#0e7490", "#2dd4bf", "#fde68a"),
    ("#2b0a12", "#be123c", "#fb7185", "#fde68a"),
    ("#101827", "#2563eb", "#38bdf8", "#a5f3fc"),
    ("#1a2e05", "#4d7c0f", "#a3e635", "#fef08a"),
    ("#2e1065", "#7c3aed", "#c084fc", "#fbcfe8"),
    ("#431407", "#ea580c", "#fbbf24", "#fff7ed"),
    ("#082f2e", "#0f766e", "#5eead4", "#fef9c3"),
    ("#111827", "#475569", "#94a3b8", "#facc15"),
    ("#3b0764", "#9333ea", "#f472b6", "#bfdbfe"),
    ("#0c1a2e", "#0369a1", "#22d3ee", "#fda4af"),
    ("#331a00", "#b45309", "#f59e0b", "#fde68a"),
]
# Title keyword -> motif, first match wins. Word boundaries where a
# substring would lie ("Heartland" is not a heart song).
_AI_MOTIFS = [
    (r"\b[2345]g\b|signal|wireless|digital|electric|circuit|"
     r"windows|computer|machine|robot|pixel|\bcode\b", "signal"),
    (r"coffee|caffeine|\bbrew\b|espresso|latte", "coffee"),
    (r"midnight|\bnight\b|moon|\bstars?\b|dream|sleep|quiet|"
     r"whisper", "moon"),
    (r"\b(love|heart|kiss|valentine)\b", "heart"),
    (r"ocean|\bsea\b|lake|water|rain|river|wave|beach|bayou",
     "waves"),
    (r"fire|flame|sunshine|summer|\bsun\b|golden|\bheat\b", "sun"),
    (r"\broad\b|highway|drive|driving|\bcar\b|truck|journey|"
     r"\bmiles\b", "road"),
    (r"rocket|\bspace\b|orbit|galaxy|astronaut", "orbit"),
    (r"snow|winter|christmas|frost|\bice\b", "snow"),
    (r"\bgod\b|heaven|grace|faith|angel|holy|church|prayer",
     "rays"),
    (r"study|focus|pages|\bbook\b|library|\bmind\b|learn", "book"),
    (r"steam|train|railway", "steam"),
    (r"mountain|forest|\btree\b|garden|flower|spring|meadow",
     "hills"),
    (r"guitar|fiddle|strings|music|\bsong\b|melody|swing|jazz|"
     r"groove|rhythm|dance|baila", "bars"),
]


def is_ai_track(track):
    """Andrew's own AI songs, by artist credit. The two pre-Suno
    rips stamped album-artist "Suno AI" resolve to their composer
    in read_tags, so they are not claimed here."""
    artist = (track.get("artist") or "").strip().lower()
    if "suno ai" in artist or "gemini ai" in artist \
            or artist == "andrewdabeast25":
        return True
    return track.get("folder") == "Study Music XII.VIII" and bool(
        re.match(r"(?i)(EDM|SCORE)__", track.get("filename", "")))


def uses_generated_ai_cover(track):
    """True when the jukebox draws this track's cover itself: an AI
    song whose embedded art is one of the two shared Suno Sessions
    covers, or which has no embedded art at all. A genuine one-off
    embedded cover always wins."""
    if not is_ai_track(track):
        return False
    if not track.get("embedded_art") or track.get("stamped_art"):
        # No cover, or only a stamped playlist cover (the 283
        # Study-shelf Suno tracks wearing the suppressed eagle).
        return True
    return track.get("art_hash", "") in AI_GENERIC_ART_HASHES


def _ai_cover_title(title):
    """(display title, version badge): trailing take markers --
    (v4), (1), (v2, Suno v4), (alt) -- move to a small badge so
    the title itself gets the big type."""
    version = ""
    text = (title or "").strip()
    while True:
        match = re.search(
            r"\s*\((v\d+|alt|\d+|v\d+,\s*Suno v\d+)\)\s*$",
            text, re.IGNORECASE)
        if not match:
            break
        if not version:
            version = match.group(1)
        text = text[:match.start()].rstrip()
    return text or (title or "").strip(), version


def _ai_wrap(text, max_chars):
    lines, cur = [], ""
    for word in text.split():
        if len(word) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word)
        elif not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= max_chars:
            cur += " " + word
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _ai_motif_svg(kind, accent, accent2, seed):
    cx, cy = 300, 215
    parts = []
    if kind == "signal":
        for i, r in enumerate((55, 105, 155)):
            parts.append(
                f'<path d="M {cx-r} {cy+40} A {r} {r} 0 0 1 '
                f'{cx+r} {cy+40}" fill="none" stroke="{accent}" '
                f'stroke-width="22" stroke-linecap="round" '
                f'opacity="{0.95-i*0.25}"/>')
        parts.append(
            f'<circle cx="{cx}" cy="{cy+55}" r="30" '
            f'fill="{accent2}"/>')
    elif kind == "moon":
        parts.append(
            f'<circle cx="{cx+30}" cy="{cy}" r="105" '
            f'fill="{accent2}"/>')
        for dx, dy, r in ((-38, -28, 20), (28, 34, 15),
                          (52, -52, 11), (-8, 62, 12)):
            parts.append(
                f'<circle cx="{cx+30+dx}" cy="{cy+dy}" r="{r}" '
                f'fill="#d97706" opacity="0.18"/>')
        for i in range(14):
            x = 60 + ((seed * (i + 7)) % 480)
            y = 45 + ((seed * (i + 13)) % 300)
            parts.append(
                f'<circle cx="{x}" cy="{y}" r="{3 + (i % 3) * 2}" '
                f'fill="#fff" opacity="0.8"/>')
    elif kind == "heart":
        parts.append(
            f'<path d="M {cx} {cy+130} C {cx-170} {cy+10} '
            f'{cx-120} {cy-130} {cx-45} {cy-130} C {cx-12} {cy-130} '
            f'{cx} {cy-100} {cx} {cy-82} C {cx} {cy-100} '
            f'{cx+12} {cy-130} {cx+45} {cy-130} C {cx+120} {cy-130} '
            f'{cx+170} {cy+10} {cx} {cy+130} Z" fill="{accent}"/>')
        parts.append(
            f'<circle cx="{cx-58}" cy="{cy-62}" r="20" fill="#fff" '
            f'opacity="0.35"/>')
    elif kind == "sun":
        for i in range(12):
            angle = math.radians(i * 30 + (seed % 15))
            x1 = cx + 118 * math.cos(angle)
            y1 = cy + 118 * math.sin(angle)
            x2 = cx + 168 * math.cos(angle)
            y2 = cy + 168 * math.sin(angle)
            parts.append(
                f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" '
                f'y2="{y2:.0f}" stroke="{accent2}" stroke-width="16" '
                f'stroke-linecap="round"/>')
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="95" fill="{accent}"/>')
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="95" fill="{accent2}" '
            f'opacity="0.25"/>')
    elif kind == "waves":
        for i in range(4):
            y = cy - 75 + i * 52
            color = accent if i % 2 == 0 else accent2
            parts.append(
                f'<path d="M 55 {y} Q 140 {y-48} 225 {y} T 395 {y} '
                f'T 565 {y}" fill="none" stroke="{color}" '
                f'stroke-width="20" stroke-linecap="round" '
                f'opacity="{1-i*0.16}"/>')
    elif kind == "road":
        parts.append(
            '<polygon points="255,360 345,360 318,80 282,80" '
            'fill="#0f172a" opacity="0.75"/>')
        for i in range(5):
            y = 110 + i * 52
            w = 5 + i * 3
            parts.append(
                f'<rect x="{300-w/2}" y="{y}" width="{w}" '
                f'height="{22+i*5}" rx="4" fill="{accent2}"/>')
        parts.append(
            f'<circle cx="455" cy="105" r="42" fill="{accent}"/>')
    elif kind == "orbit":
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="72" fill="{accent}"/>')
        parts.append(
            f'<ellipse cx="{cx}" cy="{cy}" rx="185" ry="58" '
            f'fill="none" stroke="{accent2}" stroke-width="15" '
            f'transform="rotate(-18 {cx} {cy})"/>')
        parts.append(
            f'<circle cx="{cx+150}" cy="{cy-92}" r="20" '
            f'fill="#fff"/>')
    elif kind == "snow":
        for i in range(6):
            angle = math.radians(i * 60)
            x = cx + 135 * math.cos(angle)
            y = cy + 135 * math.sin(angle)
            parts.append(
                f'<line x1="{cx}" y1="{cy}" x2="{x:.0f}" '
                f'y2="{y:.0f}" stroke="#fff" stroke-width="15" '
                f'stroke-linecap="round"/>')
            for t in (0.55, 0.8):
                bx = cx + 135 * t * math.cos(angle)
                by = cy + 135 * t * math.sin(angle)
                for da in (-0.7, 0.7):
                    ex = bx + 42 * math.cos(angle + da)
                    ey = by + 42 * math.sin(angle + da)
                    parts.append(
                        f'<line x1="{bx:.0f}" y1="{by:.0f}" '
                        f'x2="{ex:.0f}" y2="{ey:.0f}" '
                        f'stroke="{accent2}" stroke-width="10" '
                        f'stroke-linecap="round"/>')
        parts.append(
            f'<circle cx="{cx}" cy="{cy}" r="24" fill="{accent}"/>')
    elif kind == "rays":
        for i in range(9):
            angle = math.radians(-160 + i * 20)
            x = cx + 210 * math.cos(angle)
            y = 360 + 210 * math.sin(angle)
            parts.append(
                f'<line x1="{cx}" y1="360" x2="{x:.0f}" '
                f'y2="{y:.0f}" stroke="{accent2}" stroke-width="13" '
                f'stroke-linecap="round" opacity="0.75"/>')
        parts.append(
            f'<circle cx="{cx}" cy="360" r="58" fill="{accent}"/>')
    elif kind == "book":
        parts.append(
            f'<path d="M {cx} {cy-95} C {cx-70} {cy-130} '
            f'{cx-140} {cy-120} {cx-175} {cy-95} L {cx-175} {cy+105} '
            f'C {cx-130} {cy+78} {cx-62} {cy+82} {cx} {cy+112} '
            f'C {cx+62} {cy+82} {cx+130} {cy+78} {cx+175} {cy+105} '
            f'L {cx+175} {cy-95} C {cx+140} {cy-120} {cx+70} {cy-130} '
            f'{cx} {cy-95} Z" fill="#fff" opacity="0.94"/>')
        parts.append(
            f'<line x1="{cx}" y1="{cy-95}" x2="{cx}" y2="{cy+112}" '
            f'stroke="{accent}" stroke-width="8"/>')
        for i in range(4):
            y = cy - 48 + i * 36
            parts.append(
                f'<line x1="{cx-140}" y1="{y}" x2="{cx-32}" '
                f'y2="{y-8}" stroke="{accent}" stroke-width="9" '
                f'stroke-linecap="round" opacity="0.65"/>')
            parts.append(
                f'<line x1="{cx+32}" y1="{y-8}" x2="{cx+140}" '
                f'y2="{y}" stroke="{accent}" stroke-width="9" '
                f'stroke-linecap="round" opacity="0.65"/>')
    elif kind == "coffee":
        parts.append(
            f'<path d="M {cx-110} {cy-55} L {cx+110} {cy-55} '
            f'L {cx+82} {cy+105} L {cx-82} {cy+105} Z" fill="#fff" '
            f'opacity="0.95"/>')
        parts.append(
            f'<path d="M {cx+110} {cy-25} C {cx+175} {cy-25} '
            f'{cx+175} {cy+55} {cx+88} {cy+58}" fill="none" '
            f'stroke="#fff" stroke-width="24"/>')
        parts.append(
            f'<rect x="{cx-110}" y="{cy-55}" width="220" '
            f'height="30" fill="{accent}"/>')
        for dx in (-55, 0, 55):
            parts.append(
                f'<path d="M {cx+dx} {cy-95} C {cx+dx-24} {cy-130} '
                f'{cx+dx+24} {cy-150} {cx+dx} {cy-185}" fill="none" '
                f'stroke="{accent2}" stroke-width="13" '
                f'stroke-linecap="round"/>')
    elif kind == "hills":
        parts.append(
            f'<circle cx="450" cy="105" r="48" fill="{accent2}"/>')
        parts.append(
            f'<path d="M 0 360 Q 150 190 320 320 T 600 300 '
            f'L 600 390 L 0 390 Z" fill="{accent}" opacity="0.85"/>')
        parts.append(
            '<path d="M 0 390 Q 200 260 390 365 T 600 350 '
            'L 600 410 L 0 410 Z" fill="#000" opacity="0.25"/>')
        for x, h in ((130, 120), (205, 85), (470, 105)):
            parts.append(
                f'<polygon points="{x},{330-h} {x-38},330 '
                f'{x+38},330" fill="#052e16" opacity="0.8"/>')
    elif kind == "steam":
        for i in range(4):
            x = 150 + i * 95
            color = accent if i % 2 == 0 else accent2
            parts.append(
                f'<path d="M {x} 330 C {x-45} 260 {x+45} 220 '
                f'{x} 140 C {x-35} 85 {x+30} 65 {x} 25" fill="none" '
                f'stroke="{color}" stroke-width="19" '
                f'stroke-linecap="round" opacity="{0.95-i*0.13}"/>')
    else:  # bars: seeded equalizer, the default motif
        heights = [70, 130, 195, 110, 225, 150, 85, 170, 120]
        for i, h in enumerate(heights):
            hh = h * (0.75 + ((seed >> (i % 7)) % 40) / 100)
            x = 92 + i * 48
            color = accent if i % 2 == 0 else accent2
            parts.append(
                f'<rect x="{x}" y="{360-hh:.0f}" width="30" '
                f'height="{hh:.0f}" rx="15" fill="{color}" '
                f'opacity="{0.72 + (i % 3) * 0.12}"/>')
    return "\n".join(parts)


def ai_cover_svg(track):
    """A unique 600x600 cover for one AI song, drawn from its
    title: keyword motif (coffee cup, moon, waves, signal arcs...)
    or a seeded equalizer, a hero token for titles like
    "5G Everywhere" (Andrew's example), the title in big type, and
    a take badge. Deterministic per track id, so the same song
    always shows the same cover and alternate takes differ."""
    title = track.get("title") or os.path.splitext(
        track.get("filename", ""))[0] or "Untitled"
    artist = track.get("artist") or "Andrew Van Ek & Suno AI"
    if artist.strip().lower() == "andrewdabeast25":
        artist = "Andrew Van Ek"
    seed_key = "|".join((track.get("id", ""), title,
                         track.get("filename", "")))
    seed = int(hashlib.sha256(seed_key.encode()).hexdigest()[:12], 16)
    bg, mid, accent, accent2 = _AI_PALETTES[seed % len(_AI_PALETTES)]
    clean, version = _ai_cover_title(title)
    kind = "bars"
    for pattern, name in _AI_MOTIFS:
        if re.search(pattern, clean, re.IGNORECASE):
            kind = name
            break
    # Keyword palettes, so coffee reads warm and midnight reads
    # dark before the title is even legible at thumbnail size.
    # Three variants per keyword palette, seeded per track, so
    # duplicate titles / alternate takes (two "America's Fire")
    # do not come out visually identical.
    keyword_palettes = {
        "coffee": [("#241207", "#7c3f16", "#d97706", "#fde68a"),
                   ("#1c0f14", "#6d28d9", "#c084fc", "#fde68a"),
                   ("#0f1f16", "#166534", "#4ade80", "#fef9c3")],
        "moon": [("#0b1026", "#312e81", "#818cf8", "#fde68a"),
                 ("#04222e", "#155e75", "#22d3ee", "#fef9c3"),
                 ("#1e1033", "#6d28d9", "#c084fc", "#fbcfe8")],
        "waves": [("#04222e", "#0e7490", "#22d3ee", "#a5f3fc"),
                  ("#0c1a2e", "#1d4ed8", "#38bdf8", "#bae6fd"),
                  ("#052e2b", "#0f766e", "#2dd4bf", "#fef9c3")],
        "heart": [("#2b0a18", "#9d174d", "#f43f5e", "#fbcfe8"),
                  ("#2b0a12", "#be123c", "#fb7185", "#fde68a"),
                  ("#33102e", "#a21caf", "#e879f9", "#fbcfe8")],
        "sun": [("#2e1503", "#c2410c", "#f97316", "#fde047"),
                ("#2b0a12", "#be123c", "#fb7185", "#fde68a"),
                ("#331a00", "#b45309", "#f59e0b", "#fff7ed")],
    }
    if kind in keyword_palettes:
        variants = keyword_palettes[kind]
        bg, mid, accent, accent2 = variants[seed % len(variants)]

    font = "Adwaita Sans, DejaVu Sans, Arial, sans-serif"
    hero = ""
    match = re.match(r"^([2345]G)\b", clean, re.IGNORECASE)
    if match:
        hero = match.group(1).upper()

    n = len(clean)
    if n <= 14:
        size, max_chars = 64, 13
    elif n <= 26:
        size, max_chars = 54, 16
    elif n <= 40:
        size, max_chars = 45, 19
    elif n <= 58:
        size, max_chars = 38, 23
    else:
        size, max_chars = 32, 27
    lines = _ai_wrap(clean, max_chars)
    while len(lines) > 3 and size > 26:
        size -= 4
        max_chars += 3
        lines = _ai_wrap(clean, max_chars)
    lines = lines[:3]
    line_h = int(size * 1.12)
    title_y = 600 - 78 - (len(lines) - 1) * line_h

    deco = []
    for i in range(5):
        x = (seed * (i + 11)) % 620 - 10
        y = (seed * (i + 23)) % 430
        r = 35 + (seed * (i + 5)) % 95
        deco.append(
            f'<circle cx="{x}" cy="{y}" r="{r}" fill="{accent}" '
            f'opacity="0.10"/>')
    deco.append(
        '<polygon points="380,0 600,0 600,300 520,0" fill="#fff" '
        'opacity="0.05"/>')

    text = []
    if hero:
        text.append(
            f'<text x="300" y="255" text-anchor="middle" '
            f'font-family="{font}" font-size="185" '
            f'font-weight="800" fill="#ffffff" '
            f'opacity="0.96">{hero}</text>')
        motif = ""
    else:
        motif = _ai_motif_svg(kind, accent, accent2, seed)
    for i, line in enumerate(lines):
        # Shrink a single over-wide line (one very long word)
        # instead of letting it run off the cover.
        line_size = min(size, int(516 / (0.58 * max(len(line), 1))))
        text.append(
            f'<text x="42" y="{title_y + i * line_h}" '
            f'font-family="{font}" font-size="{line_size}" '
            f'font-weight="800" fill="#ffffff">'
            f'{html.escape(line)}</text>')
    text.append(
        f'<text x="42" y="562" font-family="{font}" font-size="21" '
        f'font-weight="600" fill="#ffffff" opacity="0.78">'
        f'{html.escape(artist)}</text>')
    badge = ""
    if version:
        label = "#" + version if version.isdigit() else version
        width = 34 + len(label) * 13
        badge = (
            f'<rect x="{600-42-width}" y="36" width="{width}" '
            f'height="38" rx="19" fill="#000" opacity="0.38"/>'
            f'<text x="{600-42-width/2}" y="62" '
            f'text-anchor="middle" font-family="{font}" '
            f'font-size="20" font-weight="700" fill="#fff">'
            f'{html.escape(label)}</text>')
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="600" '
        'height="600" viewBox="0 0 600 600">\n'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{bg}"/>'
        f'<stop offset="0.58" stop-color="{mid}"/>'
        f'<stop offset="1" stop-color="{accent}"/>'
        '</linearGradient></defs>\n'
        '<rect width="600" height="600" fill="url(#g)"/>\n'
        + "\n".join(deco) + "\n" + motif + "\n"
        '<rect x="0" y="392" width="600" height="208" fill="#000" '
        'opacity="0.24"/>\n'
        + badge + "\n" + "\n".join(text) + "\n</svg>")


def ai_cover_png(track):
    """Cached PNG rendering of the generated cover, for Media
    Session lock-screen artwork (SVG is not reliably accepted
    there). Rendered once per cover design with ImageMagick --
    keyed by the SVG's own hash, so a retitled song re-renders --
    and served from .art-cache/ after that. Returns b"" if the
    render is unavailable; the caller falls back to the SVG."""
    svg = ai_cover_svg(track).encode()
    key = hashlib.sha256(svg).hexdigest()[:20]
    path = os.path.join(ART_CACHE_DIR, f"ai-cover-{key}.png")
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        pass
    with _AI_PNG_LOCK:
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            pass
        try:
            os.makedirs(ART_CACHE_DIR, exist_ok=True)
            proc = subprocess.run(
                ["magick", "svg:-", "-resize", "600x600", "png:-"],
                input=svg, capture_output=True, timeout=30)
            data = proc.stdout
            if proc.returncode != 0 or data[:4] != b"\x89PNG":
                return b""
            tmp = path + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
            return data
        except Exception:
            return b""


# Negative-cache version: bump when the artwork matcher improves
# so old misses are retried once instead of waiting out 30 days.
ART_MISS_VERSION = "9"


def enrich_art():
    """Background album-art filler. Order: (1) borrow a sibling track's
    embedded cover for the same artist+album, (2) exact artist+album
    (or artist+title) lookup on iTunes Search, cached in .art-cache/.
    Covers generic-artist tracks (stamped playlist art) and every track
    with no embedded art. Music files are never touched; no confident
    match means the placeholder stays. Negative results are remembered
    for 30 days so restarts do not re-hammer the lookup service."""
    try:
        os.makedirs(ART_CACHE_DIR, exist_ok=True)
    except OSError:
        ENRICH_STATE["done"] = True
        return
    with LOCK:
        tracks = sorted((TRACKS[i] for i in ORDER),
                        key=title_sort_key)
    ENRICH_STATE["borrowed"] = apply_borrowed_art(tracks)
    queue = {}   # cache path -> [tracks sharing it]
    for track in tracks:
        if uses_generated_ai_cover(track):
            continue
        if track.get("art") and not needs_real_art(track):
            continue
        path = enriched_art_path(track)
        if path:
            queue.setdefault(path, []).append(track)
    ENRICH_STATE["queued"] = len(queue)
    for path, group in queue.items():
        ENRICH_STATE["checked"] += 1
        if os.path.isfile(path) or has_enriched_art(group[0]):
            with LOCK:
                for track in group:
                    track["art"] = True
            continue
        miss = path + ".miss"
        try:
            with open(miss, encoding="utf-8") as fh:
                miss_version = fh.read().strip()
            if miss_version == ART_MISS_VERSION and \
                    time.time() - os.path.getmtime(miss) < 30 * 86400:
                continue
        except OSError:
            pass
        try:
            data = fetch_album_art(group[0])
            if data is None:
                # Every lookup empty = throttling, not a
                # no-match: back off and retry once; if still
                # empty, leave no negative cache so the next
                # restart retries (Dec 19, 2026).
                time.sleep(8.0)
                data = fetch_album_art(group[0])
            if data is None:
                time.sleep(1.2)
                continue
        except Exception:
            # A lookup error (e.g. iTunes 403 rate-limit, seen Dec 15,
            # 2026) is not a no-match: do not negative-cache it for
            # 30 days, and stop the pass instead of hammering a
            # service that is already refusing us. Next restart
            # retries from the cache.
            break
        if data:
            tmp = path + ".tmp"
            try:
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, path)
                ENRICH_STATE["fetched"] += 1
                with LOCK:
                    for track in group:
                        track["art"] = True
            except OSError:
                pass
        else:
            try:
                with open(miss, "w") as fh:
                    fh.write(ART_MISS_VERSION)
            except OSError:
                pass
        time.sleep(1.2)   # Deezer-first; iTunes rarely hit
    with LOCK:
        ENRICH_STATE["missing"] = sum(
            1 for t in TRACKS.values() if not t.get("art"))
    ENRICH_STATE["done"] = True

def indexer():
    cache = load_cache()
    with LOCK:
        ids = list(ORDER)
    INDEX_STATE["total"] = len(ids)
    INDEX_STATE["started"] = time.time()
    done = 0
    dirty = 0
    refresh = []
    for tid in ids:
        with LOCK:
            track = TRACKS.get(tid)
        if track is None:
            continue
        cached = cache.get(tid)
        if cache_usable(cached, track):
            meta = cached.get("meta", {})
            if meta.get("v", 0) < 8:
                # v8 added year + placeholder-art detection.
                # Serve the cached meta now (titles/art stay up)
                # and re-read the file in the refresh pass below
                # instead of blanking 6,000 tracks while every
                # tag is re-read from ONEFIVE.
                refresh.append(tid)
        else:
            meta = read_tags(track)
            cache[tid] = {"mtime": track["mtime"], "size": track["size"], "meta": meta}
            dirty += 1
            if dirty >= 200:
                save_cache(cache)
                dirty = 0
        with LOCK:
            for key in ("title", "artist", "album", "album_artist",
                        "duration", "art", "year"):
                if meta.get(key):
                    track[key] = meta[key]
            if meta.get("generic_artist") and not meta.get("artist"):
                track["artist"] = ""
            if is_generic_artist(track.get("artist", "")):
                track["artist"] = ""
            track["generic_artist"] = bool(meta.get("generic_artist"))
            track["embedded_art"] = bool(meta.get("art"))
            track["art_hash"] = meta.get("art_hash", "")
            track["stamped_art"] = bool(meta.get("stamped_art"))
            track["placeholder_art"] = bool(
                meta.get("placeholder_art"))
            track["compilation_album"] = bool(
                meta.get("compilation_album")
                or is_compilation_album(track.get("album", "")))
            track["replace_art"] = bool(meta.get("replace_art"))
            if meta.get("tag_genre"):
                track["tag_genre"] = meta["tag_genre"]
            if stamped_art_suppressed(track) or needs_real_art(track):
                track["art"] = False
            if has_enriched_art(track):
                track["art"] = True
            if uses_generated_ai_cover(track):
                track["art"] = True
            if curated_art_path(track):
                track["art"] = True
            track["indexed"] = True
        done += 1
        INDEX_STATE["indexed"] = done
    save_cache(cache)
    # Refresh pass: re-read pre-v8 files for year/placeholder
    # flags, updating each track in place as it lands.
    dirty = 0
    for tid in refresh:
        with LOCK:
            track = TRACKS.get(tid)
        if track is None:
            continue
        meta = read_tags(track)
        cache[tid] = {"mtime": track["mtime"],
                      "size": track["size"], "meta": meta}
        dirty += 1
        if dirty >= 200:
            save_cache(cache)
            dirty = 0
        with LOCK:
            for key in ("title", "artist", "album", "album_artist",
                        "duration", "art", "year"):
                if meta.get(key):
                    track[key] = meta[key]
            if meta.get("generic_artist") and not meta.get("artist"):
                track["artist"] = ""
            if is_generic_artist(track.get("artist", "")):
                track["artist"] = ""
            track["generic_artist"] = bool(meta.get("generic_artist"))
            track["embedded_art"] = bool(meta.get("art"))
            track["art_hash"] = meta.get("art_hash", "")
            track["stamped_art"] = bool(meta.get("stamped_art"))
            track["placeholder_art"] = bool(
                meta.get("placeholder_art"))
            track["compilation_album"] = bool(
                meta.get("compilation_album")
                or is_compilation_album(track.get("album", "")))
            track["replace_art"] = bool(meta.get("replace_art"))
            if meta.get("tag_genre"):
                track["tag_genre"] = meta["tag_genre"]
            track["art"] = bool(meta.get("art"))
            if stamped_art_suppressed(track) or needs_real_art(track):
                track["art"] = False
            if has_enriched_art(track):
                track["art"] = True
            if uses_generated_ai_cover(track):
                track["art"] = True
            if curated_art_path(track):
                track["art"] = True
    save_cache(cache)
    INDEX_STATE["done"] = True
    enrich_art()


def public_track(t):
    out = {k: t.get(k) for k in (
        "id", "title", "artist", "album", "album_artist", "genre",
        "folder", "subpath", "filename", "ext", "size", "mtime",
        "duration", "year",
        "art", "indexed")}
    if is_generic_artist(out.get("artist") or ""):
        out["artist"] = ""
    if is_generic_artist(out.get("album_artist") or ""):
        out["album_artist"] = ""
    if is_generic_album(out.get("album") or ""):
        out["album"] = ""
    if compilation_album(t) and not t.get("replace_art"):
        # The compilation name is provenance in the file, not the
        # song's album; the player falls back to the shelf name.
        out["album"] = ""
    # Generated AI covers live at the same /api/art/<id> URL the
    # shared embedded cover used to; art_v busts the browser's
    # day-long art cache so the new cover shows immediately.
    # Compilation-sleeve replacements get their own buster.
    # Long sleep tracks serve a 30-min seamless loop; client
    # sets audio.loop so it plays all night from one small file.
    out["loop"] = is_long_track(t) and t.get("ext") not in TRANSCODE_EXTS
    if has_enriched_art(t):
        # A fetched real cover is servable the moment it lands
        # in .art-cache, even before the enrichment pass flips
        # the track flag (mini-player/list truth, Dec 30, 2026).
        out["art"] = True
    out["art_v"] = (AI_COVER_VERSION
                    if uses_generated_ai_cover(t)
                    else "c2" if has_enriched_art(t)
                    and (needs_real_art(t)
                         or not t.get("embedded_art"))
                    else "c1" if needs_real_art(t)
                    else "vgm1" if vgm_art_key(t) and t.get("art")
                    else "")
    if curated_art_path(t):
        out["art"] = True
        out["art_v"] = "curated" + CURATED_ART_VERSION
    return out



def _search_fields(track):
    """Normalized (title,) for relevance ranking, cached on the
    track keyed by the title it came from, like the search
    haystack in filtered().

    Title only (Andrew, Dec 19, 2026): searching "youre" listed
    every Kutless track from the album "To Know That You're
    Alive" even though none of their titles matched. Album (and
    artist/filename/folder) no longer make a track a search
    result -- only its title does."""
    sig = (track.get("title", ""),)
    if track.get("_rank_sig") == sig:
        return track["_rank_fields"]
    fields = tuple(norm_search(value) for value in sig)
    track["_rank_sig"] = sig
    track["_rank_fields"] = fields
    return fields


def search_relevance(track, words, close=None):
    """How closely a track matches the typed search, higher first.

    Andrew, Dec 16, 2026: searching "project m" buried the actual
    Project M tracks under a wall of Project 86 songs, because
    search results were alphabetical by title and the match test
    is substring-based -- "project" matched the artist and the
    letter "m" matched somewhere in every haystack. Static lists
    (All songs, folders, Favorites) stay alphabetical; search
    results rank by closeness instead: the typed phrase in the
    title beats scattered words, whole words beat prefixes,
    prefixes beat substrings, and a one-letter word only counts
    as a whole word, never as a substring. Search is title-only
    (Dec 19, 2026), so ranking reads the title alone, and the
    alphabetical title key breaks ties, so equal matches still
    list A-Z. `close` is the typo pass's word->close-tokens map,
    so fuzzy results rank by where the near-miss landed too."""
    phrase = " ".join(words)
    weights = (100,)  # title only
    fields = _search_fields(track)
    # Each signal counts once, at its best field.
    phrase_score = 0
    word_scores = [0] * len(words)
    all_tokens = set()
    for field, weight in zip(fields, weights):
        if not field:
            continue
        tokens = field.split()
        token_set = set(tokens)
        all_tokens |= token_set
        if field == phrase:
            phrase_score = max(phrase_score, weight * 12)
        elif len(words) > 1:
            if field.startswith(phrase + " "):
                phrase_score = max(phrase_score, weight * 9)
            elif " " + phrase + " " in " " + field + " ":
                phrase_score = max(phrase_score, weight * 7)
            elif phrase in field:
                phrase_score = max(phrase_score, weight * 3)
        for i, word in enumerate(words):
            if word in token_set:
                word_scores[i] = max(word_scores[i], weight * 2)
            elif len(word) >= 2 and any(
                    token.startswith(word) for token in tokens):
                word_scores[i] = max(word_scores[i], weight)
            elif close and not close.get(word, set()).isdisjoint(
                    token_set):
                word_scores[i] = max(word_scores[i], weight // 2)
            elif len(word) >= 3 and word in field:
                word_scores[i] = max(word_scores[i], weight // 4)
    score = phrase_score + sum(word_scores)
    if all(word in all_tokens for word in words):
        score += 250
    return score


def filtered(q, folder, return_fuzzy=False):
    words = norm_search(q).split()
    with LOCK:
        tracks = [TRACKS[i] for i in ORDER]
    candidates = []
    for t in tracks:
        if folder and t["folder"] != folder:
            continue
        hay = ""
        if words:
            # Cache the search haystack on the track (keyed by the
            # fields it came from, so indexer updates invalidate
            # it): rebuilding 5,000+ normalized haystacks made
            # every search take ~0.4s before any matching ran.
            # Title only (Andrew, Dec 19, 2026): an album name
            # matching the query ("To Know That You're Alive"
            # for "youre") must not pull in tracks whose titles
            # do not match. Artist/filename/folder likewise do
            # not make a result.
            sig = (t.get("title", ""),)
            if t.get("_hay_sig") == sig:
                hay = t["_hay"]
            else:
                hay = norm_search(" ".join(sig))
                t["_hay_sig"] = sig
                t["_hay"] = hay
        candidates.append((t, hay))
    out = [t for t, hay in candidates
           if all(word in hay for word in words)]
    fuzzy = False
    close = None
    if words and not out:
        # No exact match: forgive typos (v1.2.21) instead of the
        # dead-end "Nothing matches" Andrew hit with "torrero"
        # for "Torero". Exact results are never broadened -- this
        # pass runs only when exact search found nothing, and
        # every typed word must still match exactly or be a close
        # typo of a word on the track.
        fuzzy = True
        # Judge each distinct library word once, not once per
        # track it appears on -- the naive pass took ~3.5s.
        vocab = {token for _, hay in candidates
                 for token in hay.split()}
        close = {word: {token for token in vocab
                        if _word_close(word, token)}
                 for word in words}
        out = [t for t, hay in candidates
               if all(word in hay
                      or not close[word].isdisjoint(hay.split())
                      for word in words)]
    if words:
        # Search results rank by closeness to what was typed
        # (v1.2.24, Andrew's "project m" screenshot), A-Z as the
        # tie-break; the playback queue ids follow the same
        # order, so the queue loops A B C in displayed order.
        out.sort(key=lambda t: (-search_relevance(t, words, close),
                                title_sort_key(t)))
    else:
        # Static lists (All songs, each folder) stay alphabetical
        # by visible title on every page -- pagination slices
        # this sorted list.
        out.sort(key=title_sort_key)
    if return_fuzzy:
        return out, fuzzy
    return out


def embedded_art(track):
    """(data, mime) of a track's embedded cover, or (None, jpeg)."""
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(track["path"])
        if audio is not None:
            if getattr(audio, "pictures", None):
                pic = audio.pictures[0]
                return pic.data, pic.mime or "image/jpeg"
            if audio.tags:
                for key, val in audio.tags.items():
                    if key.startswith("APIC"):
                        return val.data, val.mime or "image/jpeg"
                    if key == "covr" and val:
                        data = bytes(val[0])
                        mime = ("image/png" if data[:4] == b"\x89PNG"
                                else "image/jpeg")
                        return data, mime
    except Exception:
        pass
    return None, "image/jpeg"



def transcode_cache_path(track):
    """Cache file for a track's MP3 transcode, keyed by source
    identity (id + size + mtime) so a replaced source re-transcodes."""
    st = os.stat(track["path"])
    key = hashlib.sha256(
        f"{track['id']}|{st.st_size}|{st.st_mtime_ns}".encode()
    ).hexdigest()[:24]
    return os.path.join(TRANSCODE_CACHE_DIR, key + ".mp3")


def build_transcode(track, dest, bitrate="192k"):
    """Transcode to a temp file then atomically rename into cache.
    Returns True on success. Never touches the source file."""
    os.makedirs(TRANSCODE_CACHE_DIR, exist_ok=True)
    tmp = f"{dest}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", track["path"],
             "-vn", "-codec:a", "libmp3lame", "-b:a", bitrate,
             "-f", "mp3", tmp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            # Giant OSTs (Smash 26h40m, TOTK 11h02m) transcode
            # slower than realtime on the NUC; a flat 30-minute
            # cap killed their cache builds before they landed.
            timeout=max(1800, int((track.get("duration") or 0) * 2), int((track.get("size") or 0) / 100000)))
        if proc.returncode == 0 and os.path.isfile(tmp) \
                and os.path.getsize(tmp) > 0:
            os.replace(tmp, dest)
            return True
    except Exception:
        pass
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return False


def ensure_transcode_async(track):
    """Kick a background cache build if missing; return cached path
    or None. First play of a brand-new Opus/Ogg/WMA track still
    pipes live (no 14s silence waiting on ffmpeg); every play
    after the build lands is a seekable file with a duration."""
    try:
        dest = transcode_cache_path(track)
    except OSError:
        return None
    if os.path.isfile(dest):
        return dest
    with _TRANSCODE_LOCK:
        if dest in _TRANSCODE_BUILDING:
            return None
        _TRANSCODE_BUILDING.add(dest)
    def build():
        try:
            build_transcode(track, dest)
        finally:
            with _TRANSCODE_LOCK:
                _TRANSCODE_BUILDING.discard(dest)
    threading.Thread(target=build, daemon=True).start()
    return None


def wait_for_transcode(track, timeout):
    """Cache path once the build lands, or None on timeout.

    A mid-song Range request (seek / stall recovery / download
    resume) must wait for the seekable file: answering it with
    the live pipe ignores Range and restarts the song from 0
    (Andrew, Dec 31, 2026, This Is Love). First play (no Range
    or bytes=0-) still pipes immediately, no silence up front.
    """
    dest = ensure_transcode_async(track)
    if dest:
        return dest
    try:
        dest = transcode_cache_path(track)
    except OSError:
        return None
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.isfile(dest):
            return dest
        time.sleep(0.25)
    return dest if os.path.isfile(dest) else None


def is_long_track(track):
    """Multi-hour, hundred-megabyte native file: sleep noise and
    giant OSTs. Shorter/lighter tracks stream as-is."""
    return ((track.get("duration") or 0) >= LONG_TRACK_MIN_SECONDS
            and (track.get("size") or 0) >= LONG_TRACK_MIN_BYTES)


def build_long_loop(track, dest):
    """30-minute seamless loop from the head of a long track.

    Filter graph: take L+xf seconds, split; main = [xf, L+xf],
    head = [0, xf]; acrossfade(main, head, xf) ends blended
    back into the head, so looping the file is continuous --
    no click/pop at the seam, which is the whole point for
    sleep noise. Original file untouched."""
    os.makedirs(TRANSCODE_CACHE_DIR, exist_ok=True)
    tmp = f"{dest}.tmp-{os.getpid()}-{threading.get_ident()}"
    L, xf = LONG_LOOP_SECONDS, LONG_LOOP_XFADE
    filt = (f"[0:a]atrim=0:{L + xf},asetpts=PTS-STARTPTS,asplit=2[a][b];"
            f"[a]atrim={xf}:{L + xf},asetpts=PTS-STARTPTS[main];"
            f"[b]atrim=0:{xf},asetpts=PTS-STARTPTS[head];"
            f"[main][head]acrossfade=d={xf}:c1=tri:c2=tri[out]")
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", track["path"],
             "-filter_complex", filt, "-map", "[out]",
             "-codec:a", "libmp3lame", "-b:a", LONG_TRACK_BITRATE,
             "-f", "mp3", tmp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=1800)
        if proc.returncode == 0 and os.path.isfile(tmp) \
                and os.path.getsize(tmp) > 0:
            os.replace(tmp, dest)
            return True
    except Exception:
        pass
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return False


def ensure_long_track_async(track):
    """Cached seamless-loop derived MP3 for a long track, or None while
    it builds (caller serves the original meanwhile). Keyed like
    transcodes but with a distinct suffix so the 192k cache and
    the sleep cache never collide."""
    try:
        st = os.stat(track["path"])
    except OSError:
        return None
    key = hashlib.sha256(
        f"longloop128|{track['id']}|{st.st_size}|{st.st_mtime_ns}".encode()
    ).hexdigest()[:24]
    dest = os.path.join(TRANSCODE_CACHE_DIR, key + ".mp3")
    if os.path.isfile(dest):
        return dest
    with _TRANSCODE_LOCK:
        if dest in _TRANSCODE_BUILDING:
            return None
        _TRANSCODE_BUILDING.add(dest)
    def build():
        try:
            os.nice(10)
            build_long_loop(track, dest)
        finally:
            with _TRANSCODE_LOCK:
                _TRANSCODE_BUILDING.discard(dest)
    threading.Thread(target=build, daemon=True).start()
    return None


def warm_transcodes():
    """Pre-transcode every pipe-format track sequentially at
    startup so Andrew never hits the live pipe: Opus/Ogg/WMA
    first (~26), then FLAC/WAV smallest-first. Niced -- this
    is background catch-up over hours, never in playback's way
    (v1.3.2, Dec 31, 2026)."""
    try:
        os.nice(10)
    except OSError:
        pass
    todo = sorted((tr for tr in list(TRACKS.values())
                   if tr["ext"] in WARM_TRANSCODE_EXTS),
                  key=lambda tr: (tr["ext"] in (".flac", ".wav"),
                                  tr.get("size") or 0))
    done = 0
    for tr in todo:
        try:
            dest = transcode_cache_path(tr)
        except OSError:
            continue
        if os.path.isfile(dest):
            done += 1
            continue
        with _TRANSCODE_LOCK:
            if dest in _TRANSCODE_BUILDING:
                continue
            _TRANSCODE_BUILDING.add(dest)
        try:
            if build_transcode(tr, dest):
                done += 1
        finally:
            with _TRANSCODE_LOCK:
                _TRANSCODE_BUILDING.discard(dest)
    if todo:
        print(f"transcode cache: {done}/{len(todo)} ready", flush=True)


# ---- shared playback state (VanEk Maps mini-player sync, v1.2.93) ----
# The dedicated Jukebox page owns the audio element; Maps mirrors it.
# Owner reports state here; other surfaces read it and post commands
# targeted at the owner session, which polls and executes them. No
# second audio element ever plays the same song twice.
_PLAYBACK_LOCK = threading.Lock()
_PLAYBACK = {"state": None, "commands": [], "seq": 0}
PLAYBACK_FRESH_SEC = 12
_RESUME_LAST_PERSIST = {"at": 0.0, "key": None}

def _load_resume_state():
    try:
        with open(RESUME_PATH) as fh:
            st = json.load(fh)
        if isinstance(st, dict) and (st.get("track") or {}).get("id"):
            return st
    except (OSError, ValueError):
        pass
    return None

def _persist_resume_state(state, force=False):
    """Atomically save resume state; throttled for the 2s reports.

    Pause/seek/track-change reports pass force=True so the exact
    paused timestamp is what survives, even a 1-second scrub.
    """
    key = ((state.get("track") or {}).get("id"), state.get("playing"))
    now = time.time()
    if (not force and key == _RESUME_LAST_PERSIST["key"]
            and now - _RESUME_LAST_PERSIST["at"] < 10):
        return
    try:
        tmp = RESUME_PATH + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(state, fh)
        os.replace(tmp, RESUME_PATH)
        _RESUME_LAST_PERSIST.update(at=now, key=key)
    except OSError:
        pass

_PLAYBACK["state"] = _load_resume_state()

def playback_snapshot():
    with _PLAYBACK_LOCK:
        st = dict(_PLAYBACK["state"]) if _PLAYBACK["state"] else None
    if not st:
        return {"state": None, "fresh": False}
    age = max(0.0, time.time() - st.get("updated_at", 0))
    # Project the playhead forward so a mirror between reports is truthful.
    pos = st.get("position") or 0
    if st.get("playing") and age <= PLAYBACK_FRESH_SEC:
        # Only project while the owner is actually reporting. A
        # stale "playing" state means iOS killed the page mid-song;
        # the stored timestamp is where Andrew left off, not
        # position-plus-hours (v1.2.94).
        pos += age
    dur = st.get("duration") or 0
    if dur:
        pos = min(pos, dur)
    st["position"] = pos
    st["age_sec"] = round(age, 1)
    # Mini-player truth (Dec 30, 2026): the reporting page may
    # hold a stale track object (Creed placeholder counted as
    # art, no art_v cache-buster, no year). Overlay the
    # server's current public track so mirrors render the
    # real cover as soon as it is fetched.
    track = (st.get("track") or {})
    current = TRACKS.get(track.get("id") or "")
    if current is not None:
        pub = public_track(current)
        for key in ("title", "artist", "album", "year", "art",
                    "art_v", "duration", "loop"):
            if key in pub:
                track[key] = pub[key]
        st["track"] = track
    return {"state": st, "fresh": age <= PLAYBACK_FRESH_SEC}

class Handler(BaseHTTPRequestHandler):
    server_version = "ONEFIVEJukebox/1.2.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # -- helpers -----------------------------------------------------
    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_bytes(self, data, content_type, cache="no-cache"):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_file(self, path, content_type, cache="no-cache"):
        try:
            size = os.path.getsize(path)
        except OSError:
            return self.send_json({"error": "not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    # -- routes ------------------------------------------------------
    def do_GET(self):
        self.route()

    def do_POST(self):
        self.route()

    def read_json(self):
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 262144)
        except ValueError:
            length = 0
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return {}

    def do_HEAD(self):
        self.route()

    def route(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        params = parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                return self.send_file(os.path.join(PUBLIC, "index.html"),
                                      "text/html; charset=utf-8")
            if path == "/manifest.webmanifest":
                return self.send_file(os.path.join(PUBLIC, "manifest.webmanifest"),
                                      "application/manifest+json")
            if path in STATIC_FILES:
                filename, ctype = STATIC_FILES[path]
                return self.send_file(os.path.join(PUBLIC, filename), ctype,
                                      cache="public, max-age=86400")
            if path == "/api/playback" and self.command == "GET":
                return self.send_json(playback_snapshot())
            if path == "/api/resume" and self.command == "GET":
                with _PLAYBACK_LOCK:
                    st = (dict(_PLAYBACK["state"])
                          if _PLAYBACK["state"] else None)
                return self.send_json({"state": st})
            if path == "/api/playback" and self.command == "POST":
                d = self.read_json()
                track = d.get("track") or {}
                if not track.get("id"):
                    return self.send_json({"error": "track.id required"}, 400)
                queue = [str(x)[:64] for x in (d.get("queue") or [])][:500]
                def _hist(v):
                    out = []
                    for x in (v or [])[-100:]:
                        if isinstance(x, dict) and x.get("id"):
                            out.append({k: x.get(k) for k in
                                        ("id", "title", "artist", "album",
                                         "filename", "folder", "duration",
                                         "size", "mtime", "art", "art_v",
                                         "year", "loop")})
                    return out
                def _num(v, default=0.0):
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        return default
                state = {
                    "source": str(d.get("source") or "jukebox")[:64],
                    "track": {k: track.get(k) for k in
                              ("id", "title", "artist", "album",
                               "filename", "folder", "duration",
                               "size", "mtime", "art", "art_v",
                               "year", "loop")},
                    "playing": bool(d.get("playing")),
                    "want_playing": bool(d.get("want_playing")),
                    "position": max(0.0, _num(d.get("position"))),
                    "duration": max(0.0, _num(d.get("duration"))),
                    "queue": queue,
                    "history": _hist(d.get("history")),
                    "forward": _hist(d.get("forward")),
                    "queue_pos": int(d.get("queue_pos") or 0),
                    "shuffle": bool(d.get("shuffle")),
                    "repeat": int(d.get("repeat") or 0),
                    "updated_at": time.time(),
                }
                with _PLAYBACK_LOCK:
                    _PLAYBACK["state"] = state
                    _persist_resume_state(state,
                                          force=bool(d.get("force")))
                return self.send_json({"ok": True})
            if path == "/api/playback/command" and self.command == "POST":
                d = self.read_json()
                action = str(d.get("action") or "")
                if action not in ("play", "pause", "toggle", "next", "prev"):
                    return self.send_json({"error": "bad action"}, 400)
                with _PLAYBACK_LOCK:
                    _PLAYBACK["seq"] += 1
                    cmd = {"seq": _PLAYBACK["seq"], "action": action,
                           "target": str(d.get("target") or "")[:64],
                           "at": time.time()}
                    _PLAYBACK["commands"] = (
                        _PLAYBACK["commands"] + [cmd])[-20:]
                return self.send_json({"ok": True, "seq": cmd["seq"]})
            if path == "/api/playback/commands" and self.command == "GET":
                try:
                    since = int(params.get("since", ["0"])[0])
                except ValueError:
                    since = 0
                target = params.get("target", [""])[0]
                with _PLAYBACK_LOCK:
                    cmds = [c for c in _PLAYBACK["commands"]
                            if c["seq"] > since
                            and (not c["target"] or c["target"] == target)]
                    seq = _PLAYBACK["seq"]
                return self.send_json({"commands": cmds, "seq": seq})
            if path == "/api/stats":
                return self.send_json({
                    "total": len(TRACKS), "folders": len(FOLDERS),
                    "indexed": INDEX_STATE["indexed"],
                    "index_total": INDEX_STATE["total"],
                    "index_done": INDEX_STATE["done"],
                    "art_enriched": ENRICH_STATE["fetched"],
                    "art_borrowed": ENRICH_STATE["borrowed"],
                    "art_checked": ENRICH_STATE["checked"],
                    "art_queued": ENRICH_STATE["queued"],
                    "art_missing": ENRICH_STATE["missing"],
                    "art_enrich_done": ENRICH_STATE["done"],
                    "root_present": os.path.isdir(ROOT),
                })
            if path == "/api/folders":
                return self.send_json({"folders": [
                    {"name": k, "count": v}
                    for k, v in sorted(FOLDERS.items(), key=lambda kv: -kv[1])]})
            if path == "/api/tracks":
                q = params.get("q", [""])[0]
                folder = params.get("folder", [""])[0]
                try:
                    limit = min(int(params.get("limit", ["200"])[0]), 1000)
                    offset = max(int(params.get("offset", ["0"])[0]), 0)
                except ValueError:
                    limit, offset = 200, 0
                matches, fuzzy = filtered(q, folder,
                                          return_fuzzy=True)
                page = matches[offset:offset + limit]
                return self.send_json({
                    "total": len(matches), "offset": offset,
                    "fuzzy": fuzzy,
                    "tracks": [public_track(t) for t in page]})
            if path == "/api/ids":
                q = params.get("q", [""])[0]
                folder = params.get("folder", [""])[0]
                matches, fuzzy = filtered(q, folder,
                                          return_fuzzy=True)
                return self.send_json({"ids": [t["id"] for t in matches],
                                       "fuzzy": fuzzy,
                                       "total": len(matches)})
            if path.startswith("/api/track/"):
                track = TRACKS.get(path.rsplit("/", 1)[-1])
                if not track:
                    return self.send_json({"error": "unknown track"}, 404)
                return self.send_json(public_track(track))
            if path.startswith("/api/stream/"):
                return self.stream(path.rsplit("/", 1)[-1])
            if path.startswith("/api/art/"):
                return self.art(path.rsplit("/", 1)[-1], params)
            return self.send_json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _range_start(self):
        """First byte of a Range request; suffix ranges count as
        mid-song (they ask for the tail, not the head)."""
        header = self.headers.get("Range", "") or ""
        m = re.match(r"bytes=(\d+)-", header)
        if m:
            return int(m.group(1))
        return 1 if re.match(r"bytes=-\d+", header) else 0

    def stream(self, tid):
        track = TRACKS.get(tid)
        if not track or not os.path.isfile(track["path"]):
            return self.send_json({"error": "unknown track"}, 404)
        if track["ext"] in TRANSCODE_EXTS:
            cached = ensure_transcode_async(track)
            if not cached and self._range_start() > 0:
                # Seek / stall-recovery / resume into a track
                # whose transcode is still building: wait for
                # the file and answer the Range exactly,
                # instead of piping from 0 and restarting the
                # song (Andrew, Dec 31, 2026, This Is Love).
                cached = wait_for_transcode(
                    track,
                    timeout=min(600, max(
                        90, int((track.get("duration") or 0) * 1.5))))
            if cached:
                return self.serve_range(cached, "audio/mpeg",
                                        label=f"cache {tid}")
            return self.transcode(track)
        if is_long_track(track):
            derived = ensure_long_track_async(track)
            if derived:
                return self.serve_range(derived, "audio/mpeg",
                                        label=f"longloop {tid}")
        return self.serve_range(
            track["path"],
            CONTENT_TYPES.get(track["ext"], "application/octet-stream"),
            label=f"native {tid}")

    def serve_range(self, path, ctype, label=""):
        size = os.path.getsize(path)
        range_header = self.headers.get("Range", "")
        start, end = 0, size - 1
        status = 200
        m = re.match(r"bytes=(\d*)-(\d*)", range_header or "")
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:  # suffix range
                start = max(size - int(m.group(2)), 0)
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        # Stream URLs carry size+mtime, so a day-long private
        # cache is safe and lets iOS keep buffered audio across
        # lock/unlock instead of revalidating mid-sleep.
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        if self.command == "HEAD":
            return
        sent = 0
        t0 = time.time()
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(131072, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    sent += len(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        # One line per stream response (Dec 21, 2026 white-noise
        # crackle): range churn / aborted pulls are invisible
        # without it, and lock-screen underruns are exactly the
        # kind of bug that needs receipts.
        print(f"stream {label} {status} range={start}-{end}/{size} "
              f"sent={sent} secs={time.time()-t0:.1f} "
              f"ua={self.headers.get('User-Agent','')[:60]}",
              flush=True)

    def transcode(self, track):
        """WMA/Opus/Ogg -> live MP3 pipe, only until the cached
        transcode lands (see ensure_transcode_async). No duration
        or seeking on a pipe -- that is the bug the cache fixes."""
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", track["path"],
             "-vn", "-codec:a", "libmp3lame", "-b:a", "192k", "-f", "mp3", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        sent = 0
        t0 = time.time()
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                sent += len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            proc.kill()
        finally:
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        print(f"stream pipe {track['id']} sent={sent} "
              f"secs={time.time()-t0:.1f} "
              f"ua={self.headers.get('User-Agent','')[:60]}",
              flush=True)

    def art(self, tid, params=None):
        track = TRACKS.get(tid)
        if not track:
            return self.send_json({"error": "unknown track"}, 404)
        if uses_generated_ai_cover(track):
            # Andrew's AI songs get a unique drawn cover per song
            # (see ai_cover_svg). SVG for the list/player; ?png=1
            # is the cached PNG rendering Media Session lock-screen
            # artwork needs. The shared embedded cover underneath
            # is never served for these tracks.
            if params and params.get("png"):
                data = ai_cover_png(track)
                if data:
                    return self.send_bytes(
                        data, "image/png",
                        cache="private, max-age=86400")
            return self.send_bytes(
                ai_cover_svg(track).encode(), "image/svg+xml",
                cache="private, max-age=86400")
        curated = curated_art_path(track)
        if curated:
            return self.send_file(curated, "image/jpeg",
                                  cache="private, max-age=86400")
        for legacy in (False, True):
            enriched = enriched_art_path(track, legacy=legacy)
            if enriched and os.path.isfile(enriched):
                return self.send_file(enriched, "image/jpeg",
                                      cache="private, max-age=86400")
        source = track
        if track.get("art_from") and track["art_from"] in TRACKS:
            source = TRACKS[track["art_from"]]
        elif needs_real_art(track):
            # Never serve a stamped playlist cover or a various-
            # artist compilation sleeve; placeholder until the
            # real cover is fetched/borrowed.
            return self.send_json({"error": "no art"}, 404)
        data, mime = embedded_art(source)
        if not data or is_placeholder_art(data) \
                or hashlib.sha256(data).hexdigest() \
                in STAMPED_ART_HASHES:
            # Hash check as belt-and-braces: the eagle/flag covers
            # are never served even if a track's metadata path
            # missed the stamp.
            return self.send_json({"error": "no art"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

def main():
    global TRACKS, ORDER, FOLDERS
    TRACKS, FOLDERS = scan_library()
    ORDER = sorted(TRACKS, key=lambda i: (TRACKS[i]["folder"].lower(),
                                          TRACKS[i]["rel"].lower()))
    print(f"ONEFIVE Jukebox: {len(TRACKS)} tracks, {len(FOLDERS)} folders, "
          f"root={ROOT}, http://{HOST}:{PORT}", flush=True)
    threading.Thread(target=indexer, daemon=True).start()
    if not os.environ.get("JUKEBOX_NO_WARM"):
        threading.Thread(target=warm_transcodes, daemon=True).start()
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
