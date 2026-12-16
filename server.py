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
import json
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
ART_CACHE_DIR = os.path.join(APP_DIR, ".art-cache")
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
# Formats iOS Safari cannot play natively: transcode to MP3 on the fly.
TRANSCODE_EXTS = {".wma", ".opus", ".ogg"}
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
}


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


def artist_matches(result_artist, artist):
    want = {norm_text(artist), norm_text(primary_artist(artist))}
    got = {norm_text(result_artist),
           norm_text(primary_artist(result_artist))}
    return bool(want & got) and "" not in (want & got)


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
        return title.strip(), artist.strip()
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
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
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
            tid = track_id(rel)
            tracks[tid] = {
                "id": tid, "rel": rel, "path": full, "folder": folder,
                "subpath": os.path.dirname(rel), "filename": name, "ext": ext,
                "size": st.st_size, "mtime": int(st.st_mtime),
                "title": title, "artist": artist, "album": "",
                "album_artist": "", "generic_artist": False,
                "genre": folder, "duration": None, "art": False,
                "embedded_art": False, "stamped_art": False,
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
        genre = _first(tags, ["TCON", "\xa9gen", "genre", "GENRE"])
        if genre:
            meta["tag_genre"] = genre
    # Cover art presence, and whether it is one of the stamped
    # playlist covers (hash-matched, so genuine covers on
    # generic-labelled tracks survive).
    art_data = _embedded_art_data(audio)
    if art_data:
        meta["art"] = True
        if hashlib.sha256(art_data).hexdigest() in STAMPED_ART_HASHES:
            meta["stamped_art"] = True
    # A leading track number baked into the title tag ("03 You
    # Really Got Me", "07 - Wearing White") is not part of the
    # song name; real numeric titles ("21 Guns", "15 Minutes")
    # have no leading zero / dash and are preserved.
    if meta.get("title"):
        meta["title"] = re.sub(r"^(?:0\d|\d+\s*-)\s+", "",
                               meta["title"]).strip() or meta["title"]
    override = DISPLAY_OVERRIDES.get(
        (track.get("folder", ""), track.get("filename", "")))
    if override:
        meta.update(override)
    meta["v"] = 4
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
    if (track.get("folder", ""), track.get("filename", "")) \
            in DISPLAY_OVERRIDES and meta.get("v", 0) < 4:
        return False
    # v4 added stamped-art hash detection; generic-labelled tracks
    # cached before it must re-read so the eagle/flag covers are
    # recognised (and genuine covers on those tracks kept).
    if meta.get("generic_artist") and meta.get("v", 0) < 4:
        return False
    return not is_generic_artist(meta.get("artist", ""))


def enriched_art_path(track):
    artist = track.get("album_artist") or track.get("artist", "")
    if is_generic_artist(artist):
        artist = track.get("artist", "")
    album = track.get("album", "")
    if not artist:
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
    for t in tracks:
        if t.get("embedded_art") and not t.get("stamped_art") \
                and t.get("artist") and t.get("album"):
            key = (norm_text(primary_artist(t["artist"])),
                   norm_album(t["album"]))
            donors.setdefault(key, t["id"])
    borrowed = 0
    for t in tracks:
        # Recipients: no art at all, or stamped playlist art whose
        # real artist+album resolved (donors are never stamped, so
        # the eagle/flag covers themselves are never borrowed; a
        # generic-labelled track with a genuine cover keeps it).
        if (t.get("art") and not t.get("stamped_art")) \
                or not t.get("artist") or not t.get("album"):
            continue
        donor = donors.get((norm_text(primary_artist(t["artist"])),
                            norm_album(t["album"])))
        if donor and donor != t["id"]:
            t["art"] = True
            t["art_from"] = donor
            borrowed += 1
    return borrowed


def has_enriched_art(track):
    path = enriched_art_path(track)
    return bool(path and os.path.isfile(path))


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


def fetch_album_art(track):
    """Real cover art for a playlist-stamped track, or b'' if no
    confident match. Album lookup first, then exact song lookup."""
    artist = track.get("album_artist") or track.get("artist", "")
    if is_generic_artist(artist):
        artist = track.get("artist", "")
    artist = primary_artist(artist)
    album = track.get("album", "")
    url = ""
    if artist and album:
        url = choose_artwork(
            _itunes_search(f"{artist} {album}", "album"), artist, album=album)
    if not url and artist and track.get("title"):
        title = re.sub(r"\s*\(feat\..*?\)\s*$", "", track["title"],
                       flags=re.IGNORECASE)
        url = choose_artwork(
            _itunes_search(f"{artist} {title}", "song"),
            artist, title=title)
    if not url:
        return b""
    req = urllib.request.Request(
        url, headers={"User-Agent": "ONEFIVEJukebox/1.2"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = resp.read()
    return data if data[:3] == b"\xff\xd8\xff" else b""


def stamped_art_suppressed(track):
    """Stamped playlist covers (eagle/flag, hash-matched) never
    show anywhere -- the Study shelf included, after Andrew's
    Dec 15, 2026 screenshot of a wall of eagles there.
    Borrowed/fetched real art still shows everywhere, and a
    genuine embedded cover on a generic-labelled track is not
    stamped art and keeps showing."""
    return bool(track.get("stamped_art"))


# Negative-cache version: bump when the artwork matcher improves
# so old misses are retried once instead of waiting out 30 days.
ART_MISS_VERSION = "3"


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
        if track.get("art") and not track.get("stamped_art"):
            continue
        path = enriched_art_path(track)
        if path:
            queue.setdefault(path, []).append(track)
    ENRICH_STATE["queued"] = len(queue)
    for path, group in queue.items():
        ENRICH_STATE["checked"] += 1
        if os.path.isfile(path):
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
        time.sleep(1.0)   # stay polite with the lookup service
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
    for tid in ids:
        with LOCK:
            track = TRACKS.get(tid)
        if track is None:
            continue
        cached = cache.get(tid)
        if cache_usable(cached, track):
            meta = cached.get("meta", {})
        else:
            meta = read_tags(track)
            cache[tid] = {"mtime": track["mtime"], "size": track["size"], "meta": meta}
            dirty += 1
            if dirty >= 200:
                save_cache(cache)
                dirty = 0
        with LOCK:
            for key in ("title", "artist", "album", "album_artist",
                        "duration", "art"):
                if meta.get(key):
                    track[key] = meta[key]
            if meta.get("generic_artist") and not meta.get("artist"):
                track["artist"] = ""
            if is_generic_artist(track.get("artist", "")):
                track["artist"] = ""
            track["generic_artist"] = bool(meta.get("generic_artist"))
            track["embedded_art"] = bool(meta.get("art"))
            track["stamped_art"] = bool(meta.get("stamped_art"))
            if meta.get("tag_genre"):
                track["tag_genre"] = meta["tag_genre"]
            if stamped_art_suppressed(track):
                track["art"] = False
            if has_enriched_art(track):
                track["art"] = True
            track["indexed"] = True
        done += 1
        INDEX_STATE["indexed"] = done
    save_cache(cache)
    INDEX_STATE["done"] = True
    enrich_art()


def public_track(t):
    out = {k: t.get(k) for k in (
        "id", "title", "artist", "album", "album_artist", "genre",
        "folder", "subpath", "filename", "ext", "size", "duration",
        "art", "indexed")}
    if is_generic_artist(out.get("artist") or ""):
        out["artist"] = ""
    if is_generic_artist(out.get("album_artist") or ""):
        out["album_artist"] = ""
    if is_generic_album(out.get("album") or ""):
        out["album"] = ""
    return out



def _search_fields(track):
    """Normalized (title, artist, album, filename, folder) for
    relevance ranking, cached on the track keyed by the fields it
    came from, like the search haystack in filtered()."""
    sig = (track.get("title", ""), track.get("artist", ""),
           track.get("album", ""), track.get("filename", ""),
           track.get("folder", ""))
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
    title/artist beats scattered words, whole words beat
    prefixes, prefixes beat substrings, and a one-letter word
    only counts as a whole word, never as a substring. Title
    outweighs artist outweighs album/filename/folder, and the
    alphabetical title key breaks ties, so equal matches still
    list A-Z. `close` is the typo pass's word->close-tokens map,
    so fuzzy results rank by where the near-miss landed too."""
    phrase = " ".join(words)
    weights = (100, 80, 55, 45, 15)  # title artist album file folder
    fields = _search_fields(track)
    # Each signal counts once, at its best field: summing fields
    # let an album name mentioning the artist ("The Best of
    # MercyMe") shuffle an artist search out of A-Z order.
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
            sig = (t.get("title", ""), t.get("artist", ""),
                   t.get("album", ""), t.get("folder", ""),
                   t.get("filename", ""))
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


def build_transcode(track, dest):
    """Transcode to a temp file then atomically rename into cache.
    Returns True on success. Never touches the source file."""
    os.makedirs(TRANSCODE_CACHE_DIR, exist_ok=True)
    tmp = f"{dest}.tmp-{os.getpid()}-{threading.get_ident()}"
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", track["path"],
             "-vn", "-codec:a", "libmp3lame", "-b:a", "192k",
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


def warm_transcodes():
    """Pre-transcode every Opus/Ogg/WMA track sequentially at
    startup (~22 tracks) so Andrew never hits the live pipe."""
    todo = [tr for tr in list(TRACKS.values())
            if tr["ext"] in TRANSCODE_EXTS]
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
                return self.art(path.rsplit("/", 1)[-1])
            return self.send_json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def stream(self, tid):
        track = TRACKS.get(tid)
        if not track or not os.path.isfile(track["path"]):
            return self.send_json({"error": "unknown track"}, 404)
        if track["ext"] in TRANSCODE_EXTS:
            cached = ensure_transcode_async(track)
            if cached:
                return self.serve_range(cached, "audio/mpeg")
            return self.transcode(track)
        return self.serve_range(
            track["path"],
            CONTENT_TYPES.get(track["ext"], "application/octet-stream"))

    def serve_range(self, path, ctype):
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
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(131072, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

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
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            proc.kill()
        finally:
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    def art(self, tid):
        track = TRACKS.get(tid)
        if not track:
            return self.send_json({"error": "unknown track"}, 404)
        enriched = enriched_art_path(track)
        if enriched and os.path.isfile(enriched):
            return self.send_file(enriched, "image/jpeg",
                                  cache="private, max-age=86400")
        source = track
        if track.get("art_from") and track["art_from"] in TRACKS:
            source = TRACKS[track["art_from"]]
        elif stamped_art_suppressed(track):
            # Never serve a stamped playlist cover, Study shelf
            # included; placeholder until real art is fetched.
            return self.send_json({"error": "no art"}, 404)
        data, mime = embedded_art(source)
        if not data or hashlib.sha256(data).hexdigest() \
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
    threading.Thread(target=warm_transcodes, daemon=True).start()
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
