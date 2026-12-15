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
AUDIO_EXTS = {".mp3", ".m4a", ".flac", ".wav", ".ogg", ".opus", ".wma", ".aac"}
# Formats iOS Safari cannot play natively: transcode to MP3 on the fly.
TRANSCODE_EXTS = {".wma", ".opus", ".ogg"}
SKIP_DIRS = {"Quarantine 2", "_quarantine_dupes", "$RECYCLE.BIN", "System Volume Information"}
CONTENT_TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
    ".flac": "audio/flac", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".opus": "audio/opus", ".wma": "audio/x-ms-wma",
}

TRACKS = {}          # id -> track dict
ORDER = []           # ids sorted by folder/path
FOLDERS = {}         # top folder -> count
INDEX_STATE = {"indexed": 0, "total": 0, "done": False, "started": None}
LOCK = threading.Lock()


def track_id(rel):
    return hashlib.sha1(rel.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def guess_title_artist(filename):
    stem = os.path.splitext(filename)[0]
    stem = re.sub(r"^\d{1,3}[\s.\-_]+", "", stem).strip()
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return title.strip(), artist.strip()
    return stem, ""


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
            folder = parts[0] if len(parts) > 1 else "Loose files"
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
                "genre": folder, "duration": None, "art": False,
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
        meta["artist"] = _first(tags, ["TPE1", "\xa9ART", "aART", "artist", "ARTIST"])
        meta["album"] = _first(tags, ["TALB", "\xa9alb", "album", "ALBUM"])
        genre = _first(tags, ["TCON", "\xa9gen", "genre", "GENRE"])
        if genre:
            meta["tag_genre"] = genre
        # Cover art presence
        try:
            keys = list(tags.keys())
        except Exception:
            keys = []
        if any(k.startswith("APIC") or k == "covr" for k in keys):
            meta["art"] = True
    if getattr(audio, "pictures", None):
        meta["art"] = True
    return {k: v for k, v in meta.items() if v not in ("", None)}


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
        if cached and cached.get("mtime") == track["mtime"] and cached.get("size") == track["size"]:
            meta = cached.get("meta", {})
        else:
            meta = read_tags(track)
            cache[tid] = {"mtime": track["mtime"], "size": track["size"], "meta": meta}
            dirty += 1
            if dirty >= 200:
                save_cache(cache)
                dirty = 0
        with LOCK:
            for key in ("title", "artist", "album", "duration", "art"):
                if meta.get(key):
                    track[key] = meta[key]
            if meta.get("tag_genre"):
                track["tag_genre"] = meta["tag_genre"]
            track["indexed"] = True
        done += 1
        INDEX_STATE["indexed"] = done
    save_cache(cache)
    INDEX_STATE["done"] = True


def public_track(t):
    return {k: t[k] for k in (
        "id", "title", "artist", "album", "genre", "folder", "subpath",
        "filename", "ext", "size", "duration", "art", "indexed")}


def filtered(q, folder):
    q = (q or "").strip().lower()
    out = []
    with LOCK:
        tracks = [TRACKS[i] for i in ORDER]
    for t in tracks:
        if folder and t["folder"] != folder:
            continue
        if q:
            hay = " ".join([t["title"], t["artist"], t["album"],
                            t["folder"], t["filename"]]).lower()
            if not all(word in hay for word in q.split()):
                continue
        out.append(t)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "ONEFIVEJukebox/1.0"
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
            if path == "/api/stats":
                return self.send_json({
                    "total": len(TRACKS), "folders": len(FOLDERS),
                    "indexed": INDEX_STATE["indexed"],
                    "index_total": INDEX_STATE["total"],
                    "index_done": INDEX_STATE["done"],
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
                matches = filtered(q, folder)
                page = matches[offset:offset + limit]
                return self.send_json({
                    "total": len(matches), "offset": offset,
                    "tracks": [public_track(t) for t in page]})
            if path == "/api/ids":
                q = params.get("q", [""])[0]
                folder = params.get("folder", [""])[0]
                matches = filtered(q, folder)
                return self.send_json({"ids": [t["id"] for t in matches],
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
            return self.transcode(track)
        size = os.path.getsize(track["path"])
        ctype = CONTENT_TYPES.get(track["ext"], "application/octet-stream")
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
        with open(track["path"], "rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(131072, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def transcode(self, track):
        """WMA/Opus/Ogg -> MP3 pipe for iOS Safari. No seeking, honestly."""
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
        data, mime = None, "image/jpeg"
        try:
            from mutagen import File as MutagenFile
            audio = MutagenFile(track["path"])
            if audio is not None:
                if getattr(audio, "pictures", None):
                    pic = audio.pictures[0]
                    data, mime = pic.data, pic.mime or mime
                elif audio.tags:
                    for key, val in audio.tags.items():
                        if key.startswith("APIC"):
                            data, mime = val.data, val.mime or mime
                            break
                        if key == "covr" and val:
                            data = bytes(val[0])
                            mime = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
                            break
        except Exception:
            pass
        if not data:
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
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
