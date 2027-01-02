#!/usr/bin/env python3
# Domik – © 2026 Dennis Hermann. Alle Rechte vorbehalten.
"""
Domik – dein eigener Musik-Streamingdienst.

Läuft auf dem Mac mini, liest deinen Ordner „Musik“
aus deinem iCloud Drive und streamt sie an iPhone, MacBook und PC.
Nur Python-Standardbibliothek, keine Installation nötig.

Start:  python3 domik.py
        python3 domik.py --passwort geheim --port 8642
        python3 domik.py --ordner "/anderer/Pfad"   (statt iCloud Drive)
"""

import argparse
import cmath
import hashlib
import hmac
import json
import mimetypes
import base64
import gzip
import os
import re
import secrets
import signal
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import array
import difflib
import math
import tempfile
import wave
import unicodedata
import urllib.parse
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "Domik"
VERSION = "2.95"
HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "web")

ICLOUD_DIR = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
DATA_DIR = os.path.expanduser(
    "~/Library/Application Support/Domik" if sys.platform == "darwin" else "~/.domik"
)

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".aiff", ".aif", ".alac", ".ogg", ".opus"}
IMAGE_NAMES = ["cover", "folder", "front", "poster", "album", "artwork"]
IMAGE_EXT = [".jpg", ".jpeg", ".png", ".webp"]

SF_DATALESS = 0x40000000  # macOS: Datei liegt nur in iCloud (noch nicht geladen)

mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/aac", ".aac")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def short_id(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:14]


# ---------------------------------------------------------------------------
# Tag-Leser (ID3, MP4/M4A, FLAC) – reine Standardbibliothek
# ---------------------------------------------------------------------------

def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _decode_text(enc, data):
    try:
        if enc == 0:
            s = data.decode("latin-1")
        elif enc == 1:
            s = data.decode("utf-16")
        elif enc == 2:
            s = data.decode("utf-16-be")
        else:
            s = data.decode("utf-8")
    except Exception:
        s = data.decode("utf-8", "replace")
    return s.replace("\x00", "/").strip("/ ").strip()


def _split_terminator(enc, data):
    """Teilt bei Null-Terminator (1 Byte bzw. 2 Byte bei UTF-16)."""
    if enc in (1, 2):
        i = 0
        while i + 1 < len(data):
            if data[i] == 0 and data[i + 1] == 0:
                return data[:i], data[i + 2:]
            i += 2
        return data, b""
    i = data.find(b"\x00")
    return (data, b"") if i < 0 else (data[:i], data[i + 1:])


def read_id3(f, want_cover=False):
    f.seek(0)
    head = f.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        return {}
    ver = head[3]
    flags = head[5]
    size = _syncsafe(head[6:10])
    data = f.read(min(size, 30 * 1024 * 1024 if want_cover else 2 * 1024 * 1024))
    if flags & 0x80:  # Unsynchronisation
        data = data.replace(b"\xff\x00", b"\xff")
    pos = 0
    if flags & 0x40 and ver >= 3:  # erweiterter Header
        if ver == 4:
            pos = _syncsafe(data[0:4])
        else:
            pos = struct.unpack(">I", data[0:4])[0] + 4
    tags = {}
    if ver == 2:
        id_len, hdr_len = 3, 6
        names = {"TT2": "title", "TP1": "artist", "TAL": "album", "TRK": "track",
                 "TP2": "albumartist", "TPA": "disc", "TYE": "year", "TCO": "genre", "PIC": "_pic"}
    else:
        id_len, hdr_len = 4, 10
        names = {"TIT2": "title", "TPE1": "artist", "TALB": "album", "TRCK": "track",
                 "TPE2": "albumartist", "TPOS": "disc", "TYER": "year", "TDRC": "year", "TCON": "genre",
                 "APIC": "_pic"}
    while pos + hdr_len <= len(data):
        fid = data[pos:pos + id_len]
        if not fid.strip(b"\x00") or not re.match(rb"^[A-Z0-9]+$", fid):
            break
        if ver == 2:
            fsize = int.from_bytes(data[pos + 3:pos + 6], "big")
        elif ver == 4:
            fsize = _syncsafe(data[pos + 4:pos + 8])
        else:
            fsize = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        body = data[pos + hdr_len:pos + hdr_len + fsize]
        pos += hdr_len + fsize
        key = names.get(fid.decode("ascii", "ignore"))
        if not key or not body:
            continue
        if key == "_pic":
            if not want_cover or "_pic" in tags:
                tags.setdefault("hascover", True)
                continue
            enc = body[0]
            if ver == 2:
                mime = "image/png" if body[1:4].upper() == b"PNG" else "image/jpeg"
                rest = body[5:]
            else:
                end = body.find(b"\x00", 1)
                mime = body[1:end].decode("latin-1") or "image/jpeg"
                if "/" not in mime:
                    mime = "image/" + mime.lower().replace("jpg", "jpeg")
                rest = body[end + 2:]
            _, img = _split_terminator(enc, rest)
            tags["_pic"] = (mime, img)
            tags["hascover"] = True
        else:
            tags[key] = _decode_text(body[0], body[1:])
    return tags


def _mp4_atoms(f, start, end):
    pos = start
    while pos + 8 <= end:
        f.seek(pos)
        h = f.read(8)
        if len(h) < 8:
            return
        size, typ = struct.unpack(">I4s", h)
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", f.read(8))[0]
            hdr = 16
        elif size == 0:
            size = end - pos
        if size < hdr:
            return
        yield typ, pos + hdr, pos + size
        pos += size


def read_mp4(f, want_cover=False):
    f.seek(0, 2)
    total = f.tell()
    tags = {}

    def find(start, end, path):
        for typ, s, e in _mp4_atoms(f, start, end):
            if typ == path[0]:
                if len(path) == 1:
                    return s, e
                if typ == b"meta":
                    s += 4  # Version/Flags
                return find(s, e, path[1:])
        return None

    ilst = find(0, total, [b"moov", b"udta", b"meta", b"ilst"])
    if not ilst:
        return tags
    names = {b"\xa9nam": "title", b"\xa9ART": "artist", b"\xa9alb": "album",
             b"aART": "albumartist", b"\xa9day": "year", b"trkn": "track",
             b"disk": "disc", b"covr": "_pic", b"\xa9gen": "genre", b"gnre": "gnre"}
    for typ, s, e in _mp4_atoms(f, *ilst):
        key = names.get(typ)
        if not key:
            continue
        for dtyp, ds, de in _mp4_atoms(f, s, e):
            if dtyp != b"data":
                continue
            f.seek(ds)
            kind = struct.unpack(">I", f.read(4))[0] & 0xFFFFFF
            f.read(4)
            if key == "_pic":
                tags["hascover"] = True
                if want_cover:
                    img = f.read(de - ds - 8)
                    tags["_pic"] = ("image/png" if kind == 14 else "image/jpeg", img)
            elif key == "gnre":
                raw = f.read(2)
                if len(raw) == 2:
                    tags["genre"] = "(%d)" % (struct.unpack(">H", raw)[0] - 1)
            elif key in ("track", "disc"):
                raw = f.read(min(de - ds - 8, 16))
                if len(raw) >= 4:
                    tags[key] = str(struct.unpack(">H", raw[2:4])[0])
            else:
                tags[key] = f.read(min(de - ds - 8, 4096)).decode("utf-8", "replace").strip()
            break
    return tags


def read_flac(f, want_cover=False):
    f.seek(0)
    if f.read(4) != b"fLaC":
        return {}
    tags = {}
    while True:
        h = f.read(4)
        if len(h) < 4:
            break
        last = h[0] & 0x80
        btype = h[0] & 0x7F
        length = int.from_bytes(h[1:4], "big")
        if btype == 4:
            d = f.read(length)
            vlen = struct.unpack("<I", d[:4])[0]
            n = struct.unpack("<I", d[4 + vlen:8 + vlen])[0]
            p = 8 + vlen
            for _ in range(n):
                ln = struct.unpack("<I", d[p:p + 4])[0]
                kv = d[p + 4:p + 4 + ln].decode("utf-8", "replace")
                p += 4 + ln
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    k = k.lower()
                    m = {"title": "title", "artist": "artist", "album": "album",
                         "albumartist": "albumartist", "album artist": "albumartist",
                         "tracknumber": "track", "discnumber": "disc", "date": "year", "genre": "genre"}
                    if k in m and m[k] not in tags:
                        tags[m[k]] = v.strip()
        elif btype == 6:
            tags["hascover"] = True
            if want_cover and "_pic" not in tags:
                d = f.read(length)
                p = 4
                ml = struct.unpack(">I", d[p:p + 4])[0]
                mime = d[p + 4:p + 4 + ml].decode("ascii", "ignore") or "image/jpeg"
                p += 4 + ml
                dl = struct.unpack(">I", d[p:p + 4])[0]
                p += 4 + dl + 16
                il = struct.unpack(">I", d[p:p + 4])[0]
                tags["_pic"] = (mime, d[p + 4:p + 4 + il])
            else:
                f.seek(length, 1)
        else:
            f.seek(length, 1)
        if last:
            break
    return tags


ID3_GENRES = ["Blues", "Classic Rock", "Country", "Dance", "Disco", "Funk", "Grunge", "Hip-Hop", "Jazz",
    "Metal", "New Age", "Oldies", "Other", "Pop", "R&B", "Rap", "Reggae", "Rock", "Techno", "Industrial",
    "Alternative", "Ska", "Death Metal", "Pranks", "Soundtrack", "Euro-Techno", "Ambient", "Trip-Hop",
    "Vocal", "Jazz+Funk", "Fusion", "Trance", "Classical", "Instrumental", "Acid", "House", "Game",
    "Sound Clip", "Gospel", "Noise", "Alternative Rock", "Bass", "Soul", "Punk", "Space", "Meditative",
    "Instrumental Pop", "Instrumental Rock", "Ethnic", "Gothic", "Darkwave", "Techno-Industrial",
    "Electronic", "Pop-Folk", "Eurodance", "Dream", "Southern Rock", "Comedy", "Cult", "Gangsta",
    "Top 40", "Christian Rap", "Pop/Funk", "Jungle", "Native American", "Cabaret", "New Wave",
    "Psychedelic", "Rave", "Showtunes", "Trailer", "Lo-Fi", "Tribal", "Acid Punk", "Acid Jazz", "Polka",
    "Retro", "Musical", "Rock & Roll", "Hard Rock"]


def clean_genre(g):
    g = str(g or "").strip()
    if not g:
        return ""
    m = re.match(r"^\((\d+)\)(.*)$", g)
    if m:
        rest = m.group(2).strip()
        if rest:
            return rest
        i = int(m.group(1))
        return ID3_GENRES[i] if 0 <= i < len(ID3_GENRES) else ""
    if g.isdigit():
        i = int(g)
        return ID3_GENRES[i] if i < len(ID3_GENRES) else ""
    g = g.split("/")[0].split(";")[0].strip()
    return g[:1].upper() + g[1:] if g else ""


_CYR = re.compile(r"[\u0400-\u04FF]")


def fix_mojibake(s):
    """Repariert kyrillische Tags, die als Latin-1/CP1252 gelesen wurden (z. B. „Ñîôèÿ“ -> „София“)."""
    if not isinstance(s, str) or not s or _CYR.search(s):
        return s
    letters = [c for c in s if c.isalpha()]
    high = [c for c in letters if "\u00c0" <= c <= "\u00ff"]
    if len(high) < 2 or len(high) < 0.5 * len(letters):
        return s
    for src in ("cp1252", "latin-1"):
        try:
            raw = s.encode(src)
        except UnicodeEncodeError:
            continue
        for dst in ("utf-8", "cp1251"):
            try:
                out = raw.decode(dst)
            except UnicodeDecodeError:
                continue
            cyr = len(_CYR.findall(out))
            if cyr and cyr >= 0.5 * len([c for c in out if c.isalpha()]):
                return out
    return s


def fix_tags(tags):
    return {k: fix_mojibake(v) if k in ("title", "artist", "album", "albumartist", "genre") else v
            for k, v in tags.items()}


def read_tags(path, want_cover=False):
    ext = os.path.splitext(path)[1].lower()
    try:
        with open(path, "rb") as f:
            if ext == ".mp3":
                return read_id3(f, want_cover)
            if ext in (".m4a", ".aac", ".alac", ".mp4"):
                t = read_mp4(f, want_cover)
                return t or read_id3(f, want_cover)
            if ext == ".flac":
                return read_flac(f, want_cover)
            return read_id3(f, want_cover)
    except Exception as e:
        log("Tags nicht lesbar:", os.path.basename(path), e)
        return {}


# ---------------------------------------------------------------------------
# Bibliothek
# ---------------------------------------------------------------------------

def is_cloud_only(path, st):
    flags = getattr(st, "st_flags", 0)
    if flags & SF_DATALESS:
        return True
    return False


def clean_title(name):
    t = os.path.splitext(name)[0]
    t = re.sub(r"^\s*\d{1,3}\s*[-._)]\s*", "", t)  # "01 - Titel"
    t = re.sub(r"^\s*\d{1,2}-\d{1,3}\s+", "", t)   # "1-01 Titel"
    t = t.replace("_", " ").strip()
    return t or os.path.splitext(name)[0]


def num(v, default=0):
    m = re.match(r"\s*(\d+)", str(v or ""))
    return int(m.group(1)) if m else default


def find_folder_image(folder):
    try:
        entries = os.listdir(folder)
    except OSError:
        return None
    lower = {e.lower(): e for e in entries}
    for n in IMAGE_NAMES:
        for ext in IMAGE_EXT:
            if n + ext in lower:
                return os.path.join(folder, lower[n + ext])
    return None


SIPS = shutil.which("sips") if sys.platform == "darwin" else None
RESIZE_SEM = threading.Semaphore(2)


def make_small_cover(img, key, size):
    """Verkleinert ein Cover (schont ältere iPhones). Nutzt sips (macOS) oder Pillow, sonst None."""
    d = os.path.join(DATA_DIR, "klein")
    os.makedirs(d, exist_ok=True)
    out = os.path.join(d, "%s-%d.jpg" % (key, size))
    if os.path.exists(out):
        with open(out, "rb") as fh:
            return fh.read()
    with RESIZE_SEM:
        tmp = out + ".src"
        try:
            if SIPS:
                with open(tmp, "wb") as fh:
                    fh.write(img)
                subprocess.run([SIPS, "-s", "format", "jpeg", "-s", "formatOptions", "82", "-Z", str(size), tmp, "--out", out],
                               capture_output=True, timeout=30)
            else:
                try:
                    from PIL import Image
                    import io
                    im = Image.open(io.BytesIO(img)).convert("RGB")
                    im.thumbnail((size, size))
                    im.save(out, "JPEG", quality=82)
                except Exception:
                    return None
        except Exception:
            return None
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    if os.path.exists(out) and os.path.getsize(out) > 0:
        with open(out, "rb") as fh:
            return fh.read()
    return None


class Library:
    def __init__(self, root, folders):
        self.root = root
        self.folders = folders  # {"music": ["Musik", ...]}
        self.lock = threading.Lock()
        self.files = {}      # id -> absoluter Pfad
        self.covers = {}     # albumId -> (Bilddatei | Track-Pfad)
        self.data = {"music": {"tracks": [], "albums": []}, "scannedAt": 0, "folders": {}}
        self.tag_cache_file = os.path.join(DATA_DIR, "tags.json")
        try:
            with open(self.tag_cache_file, encoding="utf-8") as fh:
                self.tag_cache = json.load(fh)
        except Exception:
            self.tag_cache = {}
        self.scanning = False
        self.write_lock = threading.Lock()   # nie gleichzeitig einlesen und Dateien schreiben
        self.file_lock = threading.Lock()    # nie gleichzeitig dieselbe Datei ändern und verschieben
        self.dropped = {}    # gerade gelöschte Titel: id -> Pfad
        self.keys = {}       # Titel-ID -> Schlüssel (Pfad|Größe|Datum) für die Klanganalyse
        self.snap_file = os.path.join(DATA_DIR, "bibliothek.json")
        self.load_snapshot()

    def load_snapshot(self):
        """Stand vom letzten Mal: So ist die Musik beim Start sofort da, eingelesen wird im Hintergrund."""
        try:
            with open(self.snap_file, encoding="utf-8") as fh:
                d = json.load(fh)
            if d["format"] != 1 or d["root"] != self.root or d["folders"] != self.folders:
                return
            d["data"]["music"]["tracks"], d["data"]["music"]["albums"]   # vollständig?
            self.files, self.keys = d["files"], d["keys"]
            self.covers = {k: tuple(v) for k, v in d["covers"].items()}
            self.data = d["data"]
        except Exception:
            pass

    def save_snapshot(self):
        with self.lock:
            d = {"format": 1, "root": self.root, "folders": self.folders, "data": self.data,
                 "files": self.files, "covers": self.covers, "keys": self.keys}
        tmp = "%s.%d.tmp" % (self.snap_file, threading.get_ident())
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(d, ensure_ascii=False))
            os.replace(tmp, self.snap_file)
        except OSError:
            pass

    def save_soon(self):
        """Beim Löschen vieler Titel nicht nach jedem Paket alles neu auf die Platte schreiben."""
        old = getattr(self, "snap_timer", None)
        if old:
            old.cancel()
        self.snap_timer = threading.Timer(4, self.save_snapshot)
        self.snap_timer.daemon = True
        self.snap_timer.start()

    def hide(self, ids):
        """Lieder sofort ausblenden. Die Dateien bleiben, wo sie sind."""
        ids = set(ids)
        with self.lock:
            files, keys = self.files, self.keys
            new = [{"id": t["id"], "title": t["title"], "artist": t["artist"], "album": t["album"]}
                   for t in self.data["music"]["tracks"] if t["id"] in ids]
        self.drop([t["id"] for t in new], hidden=True)
        with self.lock:
            for t in new:                     # Datei bleibt bekannt, damit man das Lied später noch löschen kann
                self.files[t["id"]] = files[t["id"]]
                if t["id"] in keys:
                    self.keys[t["id"]] = keys[t["id"]]
            self.data["hiddenTracks"] = (self.data.get("hiddenTracks") or []) + new
        self.save_soon()

    def unhide(self, ids):
        ids = set(ids)
        with self.lock:
            self.data = dict(self.data, hiddenTracks=[t for t in self.data.get("hiddenTracks") or [] if t["id"] not in ids])
        busy = self.scanning

        def run():
            while busy and self.scanning:     # läuft gerade ein Einlesen, kennt es die Änderung noch nicht
                time.sleep(.5)
            self.scan()
        threading.Thread(target=run, daemon=True).start()

    def drop(self, ids, hidden=False):
        """Gelöschte Titel sofort aus der Liste nehmen – ohne die ganze Musik neu einzulesen."""
        ids = set(ids)
        with self.lock:
            for tid in ids if not hidden else ():
                self.dropped[tid] = self.files.get(tid) or self.dropped.get(tid)
            files = {k: v for k, v in self.files.items() if k not in ids}
            covers, albums = dict(self.covers), []
            for a in self.data["music"]["albums"]:
                if ids.intersection(a["tracks"]):
                    a = dict(a, tracks=[i for i in a["tracks"] if i not in ids])
                    if not a["tracks"]:
                        covers.pop(a["id"], None)
                        continue
                    src = covers.get(a["id"])
                    if src and src[0] == "tag" and not os.path.exists(src[1]):   # Cover steckte in der gelöschten Datei
                        covers[a["id"]] = ("tag", files[a["tracks"][0]])
                albums.append(a)
            self.files, self.covers = files, covers
            self.keys = {k: v for k, v in self.keys.items() if k not in ids}
            self.data = dict(self.data, music=dict(self.data["music"], albums=albums,
                                                   tracks=[t for t in self.data["music"]["tracks"] if t["id"] not in ids]),
                             hiddenTracks=[t for t in self.data.get("hiddenTracks") or [] if t["id"] not in ids])

    def resolve(self, rel):
        p = rel if os.path.isabs(rel) else os.path.join(self.root, rel)
        return os.path.normpath(p)

    def roots(self, key):
        out, seen = [], set()
        for rel in self.folders.get(key, []):
            p = self.resolve(rel)
            if os.path.isdir(p) and p not in seen:
                seen.add(p)
                out.append(p)
        return out

    def _walk(self, base, exts):
        out = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                full = os.path.join(dirpath, fn)
                stub = False
                if fn.startswith(".") and fn.endswith(".icloud"):
                    # ältere macOS-Versionen: Platzhalter „.Name.mp3.icloud“
                    fn = fn[1:-7]
                    full = os.path.join(dirpath, fn)
                    stub = True
                elif fn.startswith("."):
                    continue
                if os.path.splitext(fn)[1].lower() not in exts:
                    continue
                out.append((full, fn, stub))
        return out

    def first_seen(self, found):
        """Merkt sich, wann ein Titel zum ersten Mal da war. found: id -> (Dateidatum, Größe, Erstellzeit)

        Beim allerersten Mal gilt das Dateidatum. Danach zählt der Tag, an dem Domik den Titel entdeckt,
        denn kopierte Dateien behalten auf dem Mac ihr altes Datum. Verschobene Dateien behalten ihr Datum."""
        path = os.path.join(DATA_DIR, "hinzugefuegt.json")
        try:
            with open(path, encoding="utf-8") as fh:
                known = json.load(fh)
        except Exception:
            known = {}
        first, now = not known, int(time.time())
        gone = {}
        for tid, v in known.items():
            if tid not in found and v[1]:
                gone.setdefault((v[1], v[2]), []).append(tid)
        out = dict(known)
        for tid, (added, size, birth) in found.items():
            if tid in known:
                when = known[tid][0] or added
            elif first:
                when = added
            else:
                old = gone.get((size, birth)) if size else None
                when = out.pop(old.pop())[0] if old else now
            out[tid] = [when, size, birth]
        if out != known:
            try:
                with open(path + ".tmp", "w", encoding="utf-8") as fh:
                    json.dump(out, fh)
                os.replace(path + ".tmp", path)
            except OSError:
                pass
        return {tid: out[tid][0] for tid in found}

    def scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.write_lock.acquire()
        t0 = time.time()
        try:
            files, covers, keys = {}, {}, {}
            hidden_set = set(USER.data["hidden"]) if USER else set()
            hidden_tracks = []
            own_dir = os.path.join(DATA_DIR, "eigene-cover")
            status = {}
            # ---------------- Musik ----------------
            mroots = self.roots("music")
            status["music"] = bool(mroots)
            denied = False
            for r in [self.root] + mroots:            # darf Domik die Ordner überhaupt lesen?
                try:
                    os.listdir(r)
                except PermissionError:
                    denied = True
            status["denied"] = denied
            if denied:
                log("⚠ Kein Zugriff auf iCloud Drive – bitte Festplattenvollzugriff für python3 erlauben (siehe Anleitung)")
            tracks = []
            albums = {}
            new_cache = {}
            found = {}
            folder_img = {}      # Ordner -> Bild: jeden Ordner nur einmal durchsehen
            for mroot in mroots:
                for full, fn, stub in self._walk(mroot, AUDIO_EXT):
                    rel = os.path.relpath(full, self.root)
                    tid = short_id("m:" + rel)
                    cloud = stub
                    tags = {}
                    added = size = birth = 0
                    if not stub:
                        try:
                            st = os.stat(full)
                        except OSError:
                            continue
                        cloud = is_cloud_only(full, st)
                        added = birth = int(getattr(st, "st_birthtime", 0) or st.st_mtime)
                        size = st.st_size
                        if WRITER:
                            added = WRITER.d["added"].get(tid, added)
                        ck = "v2|%s|%d|%d" % (rel, st.st_size, int(st.st_mtime))
                        if ck in self.tag_cache:
                            tags = self.tag_cache[ck]
                        elif not cloud:
                            tags = {k: v for k, v in read_tags(full).items() if k != "_pic"}
                        if not cloud:
                            new_cache[ck] = tags
                            keys[tid] = ck
                    found[tid] = (added, size, birth)
                    tags = fix_tags(tags)
                    ov = USER.data["overrides"].get(tid) if USER else None
                    if ov:                                   # eigene Korrekturen aus dem Tag-Editor
                        tags = dict(tags, **ov)
                    if USER and tid in hidden_set:          # ausgeblendete Doppelte
                        files[tid] = full
                        hidden_tracks.append({"id": tid, "title": tags.get("title") or clean_title(fn),
                                              "artist": tags.get("artist") or "", "album": tags.get("album") or ""})
                        continue
                    parts = os.path.relpath(full, mroot).split(os.sep)
                    folder_artist = parts[0] if len(parts) >= 3 else ""
                    folder_album = parts[-2] if len(parts) >= 2 else ""
                    artist = tags.get("artist") or folder_artist or "Unbekannt"
                    album_artist = tags.get("albumartist") or tags.get("artist") or folder_artist or artist
                    album = tags.get("album") or folder_album or "Einzelne Titel"
                    title = tags.get("title") or clean_title(fn)
                    tno = num(tags.get("track")) or num(fn)
                    disc = num(tags.get("disc"), 1)
                    genre = clean_genre(tags.get("genre"))
                    year = str(tags.get("year", ""))[:4]
                    aid = short_id("a:" + album_artist.lower() + "|" + album.lower())
                    if aid not in albums:
                        albums[aid] = {"id": aid, "title": album, "artist": album_artist,
                                       "year": str(tags.get("year", ""))[:4], "tracks": [],
                                       "cover": False, "added": 0, "_genres": {}}
                    a = albums[aid]
                    a["added"] = max(a["added"], added)
                    if genre:
                        a["_genres"][genre] = a["_genres"].get(genre, 0) + 1
                    if not a["year"] and tags.get("year"):
                        a["year"] = str(tags["year"])[:4]
                    if aid not in covers and os.path.exists(os.path.join(own_dir, aid + ".jpg")):
                        covers[aid] = ("file", os.path.join(own_dir, aid + ".jpg"))
                        albums[aid]["hd"] = True
                    if aid not in covers:
                        fdir = os.path.dirname(full)
                        if fdir not in folder_img:
                            folder_img[fdir] = find_folder_image(fdir)
                        img = folder_img[fdir]
                        if img:
                            covers[aid] = ("file", img)
                        elif tags.get("hascover"):
                            covers[aid] = ("tag", full)
                    files[tid] = full
                    tracks.append({"id": tid, "title": title, "artist": artist, "album": album,
                                   "albumId": aid, "track": tno, "disc": disc, "cloud": cloud,
                                   "genre": genre, "year": year, "added": added,
                                   "ext": os.path.splitext(fn)[1].lower()[1:]})
                    a["tracks"].append(tid)
                tindex = {t["id"]: t for t in tracks}
                for a in albums.values():
                    a["tracks"].sort(key=lambda i: (tindex[i]["disc"], tindex[i]["track"], tindex[i]["title"].lower()))
                    if a["id"] not in covers:
                        oc = ONLINE.cached("album", a["artist"], a["title"])
                        if oc:
                            covers[a["id"]] = ("file", oc)
                    a["cover"] = a["id"] in covers
                    g = a.pop("_genres", {})
                    a["genre"] = max(g, key=g.get) if g else ""
            dates = self.first_seen(found)
            for t in tracks:
                t["added"] = dates[t["id"]]
            tdates = {t["id"]: t["added"] for t in tracks}
            for a in albums.values():
                a["added"] = max([tdates[i] for i in a["tracks"]] or [0])
            with self.lock:
                self.files, self.covers, self.keys = files, covers, keys
                Handler.cover_cache.clear()
                self.data = {
                    "music": {"tracks": tracks,
                              "albums": sorted(albums.values(), key=lambda a: (a["artist"].lower(), a["year"], a["title"].lower()))},
                    "scannedAt": int(time.time()), "hiddenTracks": hidden_tracks,
                    "folders": status, "names": self.folders,
                }
            # Während des Einlesens gelöscht? Dann nicht wieder auftauchen lassen
            stale = [t for t, p in list(self.dropped.items()) if t in files and not os.path.exists(files[t])]
            self.dropped = {}
            if stale:
                self.drop(stale)
            late = (set(USER.data["hidden"]) if USER else set()) - hidden_set
            if late:                          # während des Einlesens ausgeblendet
                self.hide(late)
            if tracks:
                self.save_snapshot()
            self.tag_cache = new_cache
            try:
                with open(self.tag_cache_file, "w", encoding="utf-8") as fh:
                    json.dump(new_cache, fh)
            except OSError:
                pass
            self.scan_secs = round(time.time() - t0, 1)
            log("Bibliothek: %d Titel, %d Alben (%.1fs)" % (len(tracks), len(albums), time.time() - t0))
            ONLINE.plan(self)
            ANALYZER.plan(self)
        finally:
            self.write_lock.release()
            self.scanning = False
        if WRITER:
            WRITER.wake.set()


# ---------------------------------------------------------------------------
# Cover aus dem Internet (kostenlose iTunes-Suche von Apple, ohne Anmeldung)
# ---------------------------------------------------------------------------

def norm(t):
    t = unicodedata.normalize("NFKD", str(t).lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\((?:deluxe|remaster|bonus|expanded|special|anniversary)[^)]*\)|\[[^\]]*\]", " ", t)
    t = re.sub(r"\s+-\s+(?:ep|single)$", " ", t)
    t = re.sub(r"[^\w]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def similar(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()




class OnlineCovers:
    SETTINGS = os.path.join(DATA_DIR, "einstellungen.json")

    def __init__(self):
        self.dir = os.path.join(DATA_DIR, "online")
        os.makedirs(self.dir, exist_ok=True)
        self.lock = threading.Lock()
        self.jobs = []
        self.wake = threading.Event()
        self.lib = None
        try:
            with open(self.SETTINGS, encoding="utf-8") as fh:
                self.enabled = bool(json.load(fh).get("online", True))
        except Exception:
            self.enabled = True
        threading.Thread(target=self._worker, daemon=True).start()

    def set_enabled(self, on):
        self.enabled = bool(on)
        try:
            with open(self.SETTINGS, "w", encoding="utf-8") as fh:
                json.dump({"online": self.enabled}, fh)
        except OSError:
            pass
        if self.enabled and self.lib:
            self.plan(self.lib)

    def _key(self, kind, *parts):
        return os.path.join(self.dir, kind + "-" + short_id(kind + "|" + "|".join(norm(p) for p in parts)))

    def cached(self, kind, *parts):
        p = self._key(kind, *parts) + ".jpg"
        return p if os.path.exists(p) else None

    def _tried(self, kind, *parts):
        p = self._key(kind, *parts) + ".none"
        try:
            return time.time() - os.path.getmtime(p) < 30 * 86400  # nach 30 Tagen erneut versuchen
        except OSError:
            return False

    def retry(self):
        for f in os.listdir(self.dir):
            if f.endswith(".none"):
                try:
                    os.remove(os.path.join(self.dir, f))
                except OSError:
                    pass
        if self.lib:
            self.plan(self.lib)

    @property
    def pending(self):
        return len(self.jobs)

    def plan(self, lib):
        self.lib = lib
        if not self.enabled:
            with self.lock:
                self.jobs = []
            return
        jobs = []
        with lib.lock:
            d = lib.data
            for a in d["music"]["albums"]:
                if not a["cover"] and a["title"] not in ("Einzelne Titel",) and not self._tried("album", a["artist"], a["title"]):
                    jobs.append(("album", a["id"], (a["artist"], a["title"])))
        with self.lock:
            self.jobs = jobs
        if jobs:
            log("Suche %d fehlende Cover im Internet …" % len(jobs))
            self.wake.set()

    # ---- Netz ----
    def _get(self, url):
        headers = {"User-Agent": "Domik/" + VERSION}
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""
        except Exception:
            # Fallback (z. B. fehlende Zertifikate bei manchen Python-Installationen): curl von macOS
            try:
                out = subprocess.run(["curl", "-sfL", "--max-time", "20", "-A", headers["User-Agent"], url],
                                     capture_output=True, timeout=25)
                return (200, out.stdout) if out.returncode == 0 else (0, b"")
            except Exception:
                return 0, b""

    def _search(self, params):
        params = dict({"country": "de", "limit": "15"}, **params)
        code, body = self._get("https://itunes.apple.com/search?" + urllib.parse.urlencode(params))
        if code == 403 or code == 429:
            return None  # zu viele Anfragen
        if code != 200:
            return []
        try:
            return json.loads(body.decode("utf-8")).get("results", [])
        except Exception:
            return []

    def _find(self, kind, parts):
        if kind == "album":
            artist, album = parts
            unknown = norm(artist) in ("unbekannt", "")
            # 1. Apple (iTunes)
            res = self._search({"term": album if unknown else artist + " " + album, "media": "music", "entity": "album"})
            if res is None:
                return None
            best, score = None, 0
            for r in res:
                sa = similar(r.get("collectionName", ""), album)
                sb = 1.0 if unknown else similar(r.get("artistName", ""), artist)
                if sa >= (0.9 if unknown else 0.75) and sb >= 0.6 and sa + sb > score:
                    best, score = r, sa + sb
            if best and best.get("artworkUrl100"):
                return best["artworkUrl100"], "1000x1000"
            # 2. Deezer (öffentliche API, ohne Schlüssel)
            url = self._deezer_cover(artist, album, unknown)
            if url:
                return url, ""
            # 3. MusicBrainz + Cover Art Archive
            return self._caa_cover(artist, album, unknown) or "", ""
        return "", ""

    @staticmethod
    def _good_match(sa, sb, unknown):
        return sa >= (0.9 if unknown else 0.75) and sb >= 0.6

    def _deezer_cover(self, artist, album, unknown):
        q = album if unknown else artist + " " + album
        code, body = self._get("https://api.deezer.com/search/album?" + urllib.parse.urlencode({"q": q, "limit": "15"}))
        if code != 200:
            return None
        try:
            res = json.loads(body.decode("utf-8")).get("data", [])
        except Exception:
            return None
        best, score = None, 0
        for r in res:
            sa = similar(r.get("title", ""), album)
            sb = 1.0 if unknown else similar((r.get("artist") or {}).get("name", ""), artist)
            if self._good_match(sa, sb, unknown) and sa + sb > score and (r.get("cover_xl") or r.get("cover_big")):
                best, score = r, sa + sb
        return (best or {}).get("cover_xl") or (best or {}).get("cover_big")

    def _caa_cover(self, artist, album, unknown):
        def lucene(t):
            return '"%s"' % t.replace('"', " ").strip()
        q = ("release:%s" % lucene(album)) + ("" if unknown else " AND artist:%s" % lucene(artist))
        code, body = self._get("https://musicbrainz.org/ws/2/release/?" + urllib.parse.urlencode({"query": q, "fmt": "json", "limit": "5"}))
        if code != 200:
            return None
        try:
            rels = json.loads(body.decode("utf-8")).get("releases", [])
        except Exception:
            return None
        for r in rels:
            if int(r.get("score", 0)) < 90 or not r.get("id"):
                continue
            credit = "".join(c.get("name", "") for c in r.get("artist-credit", []) if isinstance(c, dict))
            sa = similar(r.get("title", ""), album)
            sb = 1.0 if unknown else similar(credit, artist)
            if self._good_match(sa, sb, unknown):
                return "https://coverartarchive.org/release/%s/front-1200" % r["id"]
        return None

    def _apply(self, kind, ident, path):
        lib = self.lib
        with lib.lock:
            lib.covers[ident] = ("file", path)
            for a in lib.data["music"]["albums"]:
                if a["id"] == ident:
                    a["cover"] = True
            Handler.lib_rev += 1
        for k in [k for k in Handler.cover_cache if k[0] == ident]:
            Handler.cover_cache.pop(k, None)

    def _worker(self):
        while True:
            self.wake.wait()
            while True:
                with self.lock:
                    if not self.jobs or not self.enabled:
                        self.jobs = []
                        self.wake.clear()
                        break
                    kind, ident, parts = self.jobs[0]
                found = self._find(kind, parts)
                if found is None:
                    log("Cover-Suche: Apple bremst, kurze Pause …")
                    time.sleep(90)
                    continue
                url, size = found
                base = self._key(kind, *parts)
                ok = False
                if url:
                    if size:
                        url = re.sub(r"/\d+x\d+bb\.(jpg|png)$", "/%sbb.jpg" % size, url)
                    code, img = self._get(url)
                    if code == 200 and len(img) > 1000:
                        with open(base + ".jpg", "wb") as fh:
                            fh.write(img)
                        self._apply(kind, ident, base + ".jpg")
                        ok = True
                if not ok:
                    open(base + ".none", "w").close()
                with self.lock:
                    if self.jobs and self.jobs[0][1] == ident:
                        self.jobs.pop(0)
                time.sleep(3.5)  # Apple erlaubt ca. 20 Anfragen pro Minute


# ---------------------------------------------------------------------------
# Klanganalyse – hört jeden Titel kurz an (lokal auf dem Mac, nichts geht ins Internet)
# Ergebnis je Titel: [Tempo in BPM, Energie 0–1, Helligkeit 0–1, Rhythmus/Tanzbarkeit 0–1]
# ---------------------------------------------------------------------------

AFCONVERT = shutil.which("afconvert") if sys.platform == "darwin" else None
FFMPEG = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if os.path.exists(p)), None)
SR = 11025


def _pcm(raw):
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    return a


def decode_mono(path):
    """Dekodiert eine Audiodatei zu Mono-16-Bit-Samples (11025 Hz)."""
    ext = os.path.splitext(path)[1].lower()
    if AFCONVERT and ext not in (".ogg", ".opus"):
        fd, tmp = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            r = subprocess.run(["nice", "-n", "10", AFCONVERT, "-f", "WAVE", "-d", "LEI16@%d" % SR, "-c", "1", path, tmp],
                               capture_output=True, timeout=180)
            if r.returncode == 0:
                with wave.open(tmp, "rb") as w:
                    if w.getsampwidth() == 2 and w.getnchannels() == 1:
                        return _pcm(w.readframes(w.getnframes()))
        except Exception:
            pass
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    if FFMPEG:
        try:
            r = subprocess.run(["nice", "-n", "10", FFMPEG, "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                               capture_output=True, timeout=180)
            if r.returncode == 0 and r.stdout:
                return _pcm(r.stdout)
        except Exception:
            pass
    return None


def analyze_samples(x):
    n = len(x)
    if n < SR * 6:
        return None
    seglen = min(n, SR * 45)
    start = int((n - seglen) * 0.35)
    seg = x[start:start + seglen]
    hop = 256
    fps = SR / hop
    fr = []
    tot = 0.0
    for i in range(0, len(seg) - hop, hop):
        e = sum(v * v for v in seg[i:i + hop])
        tot += e
        fr.append(e / hop)
    if not fr or tot <= 0:
        return None
    rms_db = 10 * math.log10(tot / (len(fr) * hop) / (32768.0 ** 2) + 1e-12)
    zc = 0
    sub = seg[::2]
    prev = sub[0] < 0
    for v in sub:
        cur = v < 0
        if cur != prev:
            zc += 1
        prev = cur
    zcr = zc / len(sub)
    le = [math.log10(e + 1.0) for e in fr]
    on = [max(0.0, le[i] - le[i - 1]) for i in range(1, len(le))]
    m = sum(on) / len(on)
    on = [v - m for v in on]
    ac0 = sum(v * v for v in on) or 1e-9
    N = len(on)
    lo, hi = max(2, int(fps * 60 / 190)), min(int(fps * 60 / 55) + 1, N // 2)
    acs = {lag: sum(on[i] * on[i + lag] for i in range(0, N - lag)) / ac0 for lag in range(lo, hi)}
    if not acs:
        return None
    best_lag, bestscore = lo, -1e9
    for lag, ac in acs.items():
        # Nachbar-Lags mitzählen (Tempo liegt oft zwischen zwei ganzen Lags)
        sm = ac + 0.5 * max(acs.get(lag - 1, 0), acs.get(lag + 1, 0))
        w = math.exp(-0.5 * (math.log2(60.0 * fps / lag / 118.0) / 0.85) ** 2)
        if sm * w > bestscore:
            bestscore, best_lag = sm * w, lag
    bestac = acs[best_lag]
    a1, a2 = acs.get(best_lag - 1), acs.get(best_lag + 1)
    if a1 is not None and a2 is not None:               # Feinabstimmung zwischen den Lags
        den = a1 - 2 * bestac + a2
        if den < 0:
            best_lag = best_lag + max(-0.5, min(0.5, 0.5 * (a1 - a2) / den))
    # Oktav-Prüfung: halbes Tempo erkannt? Dann doppelt so schnell nehmen
    if 60.0 * fps / best_lag < 95:
        half = max(acs.get(int(best_lag) // 2, 0), acs.get((int(best_lag) + 1) // 2, 0))
        if half >= 0.55 * bestac and 120.0 * fps / best_lag <= 185:
            best_lag = best_lag / 2.0
    best = 60.0 * fps / best_lag
    clamp = lambda v: round(max(0.0, min(1.0, v)), 2)
    strength = clamp(math.sqrt(ac0 / N) / 0.04)          # wie deutlich sind Einsätze überhaupt
    return [int(round(best)), clamp((rms_db + 30) / 20), clamp((zcr - 0.015) / 0.17), clamp(bestac * 2.6 * strength)]


def _fft(a):
    n = len(a)
    if n == 1:
        return a
    e, o, w = _fft(a[::2]), _fft(a[1::2]), _TW[n]
    t = [x * y for x, y in zip(w, o)]
    return [x + y for x, y in zip(e, t)] + [x - y for x, y in zip(e, t)]


_TW = {n: [cmath.exp(-2j * math.pi * k / n) for k in range(n // 2)] for n in (2, 4, 8, 16, 32, 64, 128, 256, 512)}


class Spectrum:
    """Equalizer-Daten je Titel: 20 Tonbereiche, 15 Bilder pro Sekunde, 4 Bit je Wert.
    Wird beim ersten Abspielen auf dem Mac berechnet und zwischengespeichert (höchstens 400 Titel)."""
    BANDS, FPS, N, KEEP = 20, 15, 512, 400

    def __init__(self):
        self.dir = os.path.join(DATA_DIR, "spektrum")
        self.lock = threading.Lock()
        edges = [45 * (4800 / 45) ** (i / self.BANDS) for i in range(self.BANDS + 1)]
        self.bins, last = [], 1
        for i in range(self.BANDS):
            lo = max(last, int(edges[i] * self.N / SR))
            hi = max(lo + 1, int(edges[i + 1] * self.N / SR))
            self.bins.append((lo, hi))
            last = hi
        self.win = [0.5 - 0.5 * math.cos(2 * math.pi * i / self.N) for i in range(self.N)]

    def profile(self, x):
        """Klangprofil: Pegel und Bewegung in 20 Tonbereichen, aus drei Ausschnitten. 40 Zeichen."""
        rows, n = [], len(x)
        if n < SR * 6:
            return ""
        for part in (0.22, 0.48, 0.74):
            i = int(n * part)
            for _ in range(42):
                a, b = x[i:i + self.N], x[i + 1400:i + 1400 + self.N]
                if len(b) < self.N:
                    break
                z = _fft([complex(u * w, v * w) for u, v, w in zip(a, b, self.win)])
                ra, rb = [], []
                for lo, hi in self.bins:
                    pa = pb = 0.0
                    for k in range(lo, hi):
                        c, d = z[k], z[self.N - k].conjugate()
                        u, v = c + d, c - d
                        pa += u.real * u.real + u.imag * u.imag
                        pb += v.real * v.real + v.imag * v.imag
                    ra.append(10 * math.log10(pa / (hi - lo) + 1))
                    rb.append(10 * math.log10(pb / (hi - lo) + 1))
                rows += [ra, rb]
                i += 2800
        if len(rows) < 40:
            return ""
        mean = [sum(r[b] for r in rows) / len(rows) for b in range(self.BANDS)]
        dev = [math.sqrt(sum((r[b] - mean[b]) ** 2 for r in rows) / len(rows)) for b in range(self.BANDS)]
        mid = sum(mean) / self.BANDS
        q = lambda v: chr(48 + max(0, min(63, int(round(v)))))
        return "".join(q(32 + (m - mid)) for m in mean) + "".join(q(d * 3) for d in dev)

    def compute(self, x):
        frames = int(len(x) / SR * self.FPS)
        rows = []
        for f in range(0, frames, 2):            # zwei Bilder je Transformation (Real- und Imaginärteil)
            i = int(f * SR / self.FPS)
            a = x[i:i + self.N]
            j = int((f + 1) * SR / self.FPS)
            b = x[j:j + self.N]
            if len(b) < self.N:
                break
            z = _fft([complex(u * w, v * w) for u, v, w in zip(a, b, self.win)])
            ra, rb = [], []
            for lo, hi in self.bins:
                pa = pb = 0.0
                for k in range(lo, hi):
                    c, d = z[k], z[self.N - k].conjugate()
                    u, v = c + d, c - d
                    pa = max(pa, u.real * u.real + u.imag * u.imag)
                    pb = max(pb, v.real * v.real + v.imag * v.imag)
                ra.append(10 * math.log10(pa + 1))
                rb.append(10 * math.log10(pb + 1))
            rows += [ra, rb]
            if f % 60 == 0:
                time.sleep(0.002)                # Musik-Streaming hat Vorrang
        if len(rows) < self.FPS:
            return None
        tops = []
        for b in range(self.BANDS):
            col = sorted(r[b] for r in rows)
            tops.append(col[int(len(col) * 0.97)])
        peak = max(tops)
        tops = [max(t, peak - 38) for t in tops]
        out = bytearray((self.FPS, self.BANDS))
        for r in rows:
            v = [max(0, min(15, int(round((r[b] - tops[b] + 26) / 26 * 15)))) for b in range(self.BANDS)]
            out += bytes(v[i] << 4 | v[i + 1] for i in range(0, self.BANDS, 2))
        return bytes(out)

    def _name(self, key):
        return os.path.join(self.dir, hashlib.md5(str(key).encode("utf-8")).hexdigest() + ".bin")

    def move(self, old, new):
        try:
            os.replace(self._name(old), self._name(new))
        except OSError:
            pass

    def get(self, key, path):
        name = self._name(key)
        with self.lock:
            try:
                with open(name, "rb") as fh:
                    data = fh.read()
                os.utime(name)
                return data
            except OSError:
                pass
            x = decode_mono(path)
            if x is None or len(x) > SR * 60 * 15:   # Hörspiele und lange Mixe überspringen
                return None
            data = self.compute(x)
            if data:
                os.makedirs(self.dir, exist_ok=True)
                with open(name, "wb") as fh:
                    fh.write(data)
                old = sorted((e.stat().st_mtime, e.path) for e in os.scandir(self.dir))
                for _, q in old[:-self.KEEP]:
                    os.remove(q)
            return data


SPECTRUM = Spectrum()


class SoundProfiles:
    """Erstellt im Hintergrund ein Klangprofil je Titel – Grundlage für „Ähnlich wie deine Lieblinge“."""

    def __init__(self):
        self.file = os.path.join(DATA_DIR, "klangprofile.json")
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.data = json.load(fh)
        except Exception:
            self.data = {}
        self.lock = threading.Lock()
        threading.Thread(target=self._worker, daemon=True).start()

    def _save(self):
        with self.lock:
            d = dict(self.data)
        tmp = self.file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh)
        os.replace(tmp, self.file)

    def view(self, lib):
        with lib.lock:
            keys = dict(lib.keys)
        with self.lock:
            p = {t: self.data[k] for t, k in keys.items() if self.data.get(k)}
            done = sum(1 for k in keys.values() if k in self.data)
        return {"p": p, "done": done, "total": len(keys)}

    def _worker(self):
        said = False
        while True:
            time.sleep(5)
            a = ANALYZER
            if not a or not a.lib or not a.enabled or not a.available or a.jobs:
                continue
            with a.lib.lock:
                jobs = [(t, a.lib.files[t]) for t, k in a.lib.keys.items() if k not in self.data and t in a.lib.files]
            if not jobs:
                continue
            if not said or len(jobs) > 50:
                log("Klangprofile: %d Titel werden im Hintergrund verglichen …" % len(jobs))
                said = True
            for i, (tid, path) in enumerate(jobs):
                if not a.enabled or a.jobs:
                    break
                try:
                    x = decode_mono(path)
                    res = SPECTRUM.profile(x) if x is not None else ""
                except Exception:
                    res = ""
                key = a.lib.keys.get(tid)
                if key:
                    with self.lock:
                        self.data[key] = res
                if i % 25 == 24:
                    self._save()
                time.sleep(0.15)
            else:
                log("Klangprofile fertig.")
            self._save()


class Analyzer:
    def __init__(self):
        self.file = os.path.join(DATA_DIR, "klanganalyse.json")
        self.settings = os.path.join(DATA_DIR, "einstellungen-analyse.json")
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.jobs = []
        self.lib = None
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.features = json.load(fh)
        except Exception:
            self.features = {}
        try:
            with open(self.settings, encoding="utf-8") as fh:
                self.enabled = bool(json.load(fh).get("on", True))
        except Exception:
            self.enabled = True
        self.available = bool(AFCONVERT or FFMPEG)
        threading.Thread(target=self._worker, daemon=True).start()

    def status(self):
        keys = list(self.lib.keys.values()) if self.lib else []
        return {"on": self.enabled, "available": self.available,
                "done": sum(1 for k in keys if k in self.features), "total": len(keys), "pending": len(self.jobs)}

    def set_enabled(self, on):
        self.enabled = bool(on)
        with open(self.settings, "w", encoding="utf-8") as fh:
            json.dump({"on": self.enabled}, fh)
        if self.lib:
            self.plan(self.lib)

    def restart(self):
        with self.lock:
            self.features = {}
        self._save()
        if self.lib:
            self.plan(self.lib)

    def plan(self, lib):
        self.lib = lib
        with lib.lock:
            jobs = [(k, lib.files[t]) for t, k in lib.keys.items() if k not in self.features and t in lib.files]
        with self.lock:
            self.jobs = jobs if (self.enabled and self.available) else []
        if self.jobs:
            log("Klanganalyse: %d Titel werden im Hintergrund angehört …" % len(self.jobs))
            self.wake.set()

    def _save(self):
        with self.lock:
            data = dict(self.features)
        tmp = self.file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.file)

    def _worker(self):
        count = 0
        while True:
            self.wake.wait()
            while True:
                with self.lock:
                    if not self.jobs or not self.enabled:
                        self.jobs = []
                        self.wake.clear()
                        break
                    key, path = self.jobs[0]
                res = None
                try:
                    x = decode_mono(path)
                    res = analyze_samples(x) if x is not None else None
                except Exception as e:
                    log("Analyse fehlgeschlagen:", os.path.basename(path), e)
                with self.lock:
                    self.features[key] = res
                    Handler.lib_rev += 1
                    if self.jobs and self.jobs[0][0] == key:
                        self.jobs.pop(0)
                    left = len(self.jobs)
                count += 1
                if count % 15 == 0 or not left:
                    self._save()
                if not left:
                    log("Klanganalyse fertig.")
                time.sleep(0.05)


# ---------------------------------------------------------------------------
# Playlists, Favoriten, Wiedergaben – geräteübergreifend auf dem Mac
# ---------------------------------------------------------------------------

class UserData:
    """Profile, Playlists (auch Familien-Playlists), Favoriten, Verlauf, Hörspiel-Stellen, Korrekturen."""

    def __init__(self):
        self.file = os.path.join(DATA_DIR, "mediathek.json")
        self.lock = threading.Lock()
        try:
            with open(self.file, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            d = {}
        if d.get("version") != 2:  # alte Version (ein Benutzer) übernehmen
            old = d
            d = {"version": 2, "profiles": [{"id": "ich", "name": "Ich", "emoji": "🎧", "color": 340}],
                 "users": {"ich": {"favorites": old.get("favorites", []), "playlists": old.get("playlists", []),
                                   "plays": old.get("plays", {}), "resume": {}, "history": []}},
                 "shared": [], "moods": old.get("moods", {}), "overrides": {}, "hidden": []}
        for k, v in (("profiles", []), ("users", {}), ("shared", []), ("moods", {}), ("overrides", {}), ("hidden", [])):
            d.setdefault(k, v)
        if not d["profiles"]:
            d["profiles"] = [{"id": "ich", "name": "Ich", "emoji": "🎧", "color": 340}]
        for p in d["profiles"]:
            self._user(d, p["id"])
        d.setdefault("secret", secrets.token_hex(16))
        self.data = d
        self.fails = {}
        self.save()

    @staticmethod
    def _user(d, pid):
        u = d["users"].setdefault(pid, {})
        for k, v in (("favorites", []), ("playlists", []), ("plays", {}), ("resume", {}), ("history", []), ("dislikes", [])):
            u.setdefault(k, v)
        return u

    def pid(self, pid):
        ids = [p["id"] for p in self.data["profiles"]]
        return pid if pid in ids else self.open_pid()

    def open_pid(self):
        """Erstes Profil ohne PIN (Standard, wenn kein gültiges Profil gewählt ist)."""
        for p in self.data["profiles"]:
            if not p.get("pin") and not p.get("hidden"):
                return p["id"]
        for p in self.data["profiles"]:
            if not p.get("pin"):
                return p["id"]
        return None   # alle Profile haben eine PIN – erst entsperren

    @staticmethod
    def _pinhash(secret, pid, pin):
        return hashlib.sha256((secret + "|" + pid + "|" + str(pin)).encode("utf-8")).hexdigest()

    def token_for(self, p):
        return hmac.new(self.data["secret"].encode(), (p["id"] + "|" + (p.get("pin") or "")).encode(), hashlib.sha256).hexdigest()[:32]

    def authorized(self, pid, token):
        """Gibt die Profil-ID zurück, wenn sie benutzt werden darf, sonst das Standardprofil."""
        with self.lock:
            for p in self.data["profiles"]:
                if p["id"] == pid:
                    if not p.get("pin") or hmac.compare_digest(self.token_for(p), token or ""):
                        return pid
                    break
            return self.open_pid()

    # ---- Admin: genau ein Profil, nur mit PIN. Der Code zum Freischalten steht nur im Terminal am Mac.
    admin_code = None

    def has_admin(self):
        return any(p.get("admin") and p.get("pin") for p in self.data["profiles"])

    def is_admin(self, pid, token):
        with self.lock:
            return any(p["id"] == pid and p.get("admin") and p.get("pin") and hmac.compare_digest(self.token_for(p), token or "")
                       for p in self.data["profiles"])

    def new_admin_code(self):
        UserData.admin_code = "%06d" % secrets.randbelow(1000000)
        return UserData.admin_code

    def claim_admin(self, pid, token, code):
        f = self.fails.get("admin", [0, 0])
        if f[0] >= 5 and time.time() - f[1] < 60:
            return {"error": "Zu viele Versuche – bitte eine Minute warten"}
        with self.lock:
            if self.has_admin():
                return {"error": "Es gibt schon einen Admin"}
            p = next((x for x in self.data["profiles"] if x["id"] == pid), None)
            if not p or not p.get("pin") or not hmac.compare_digest(self.token_for(p), token or ""):
                return {"error": "Gib deinem Profil zuerst eine PIN"}
            if self.admin_code and hmac.compare_digest(self.admin_code, str(code or "").strip()):
                for x in self.data["profiles"]:
                    x.pop("admin", None)
                p["admin"] = True
                UserData.admin_code = None
                self.fails.pop("admin", None)
                self.save()
                log("Admin ist jetzt:", p["name"])
                return {"ok": True}
        time.sleep(0.8)
        self.fails["admin"] = [f[0] + 1 if time.time() - f[1] < 60 else 1, time.time()]
        return {"error": "Falscher Code"}

    def replace_tracks(self, pairs):
        """Viele auf einmal, gespeichert wird nur einmal."""
        for old, new in pairs:
            self.replace_track(old, new, False)
        with self.lock:
            self.save()

    def replace_track(self, old, new, save=True):
        """Herzen, Playlists und Zähler vom gelöschten Duplikat auf den behaltenen Titel übertragen."""
        def swap(lst):
            out = []
            for x in lst:
                x = new if x == old else x
                if x not in out:
                    out.append(x)
            return out
        with self.lock:
            pls = list(self.data["shared"])
            for u in self.data["users"].values():
                if old in u["favorites"]:
                    u["favorites"] = swap(u["favorites"])
                a, b = u["plays"].pop(old, None), u["plays"].get(new)
                if a:
                    u["plays"][new] = {"n": a.get("n", 0) + (b or {}).get("n", 0), "t": max(a.get("t", 0), (b or {}).get("t", 0))}
                pls += u["playlists"]
            for pl in pls:
                if old in pl.get("tracks", []):
                    pl["tracks"] = swap(pl["tracks"])
            if save:
                self.save()

    def public_profiles(self, current):
        out = []
        for p in self.data["profiles"]:
            if p.get("hidden") and p["id"] != current:
                continue
            out.append({"id": p["id"], "name": p["name"], "emoji": p["emoji"], "color": p["color"],
                        "locked": bool(p.get("pin")), "hidden": bool(p.get("hidden")), "photo": p.get("photo") or ""})
        return out

    def unlock(self, b, ip):
        f = self.fails.get(ip, [0, 0])
        if f[0] >= 5 and time.time() - f[1] < 60:
            return {"error": "Zu viele Versuche – bitte eine Minute warten"}
        pin = str(b.get("pin") or "")
        with self.lock:
            cands = self.data["profiles"]
            if b.get("id"):
                cands = [p for p in cands if p["id"] == b.get("id")]
            else:
                name = str(b.get("name") or "").strip().lower()
                cands = [p for p in cands if p["name"].strip().lower() == name]
            for p in cands:
                if p.get("pin") and hmac.compare_digest(p["pin"], self._pinhash(self.data["secret"], p["id"], pin)):
                    self.fails.pop(ip, None)
                    return {"id": p["id"], "token": self.token_for(p)}
        time.sleep(0.8)
        self.fails[ip] = [f[0] + 1 if time.time() - f[1] < 60 else 1, time.time()]
        return {"error": "Falsche PIN" if b.get("id") else "Name oder PIN falsch"}

    def save(self):
        tmp = self.file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False)
        os.replace(tmp, self.file)

    def view(self, pid):
        with self.lock:
            d = self.data
            pid = self.pid(pid)
            if pid is None:
                return {"profile": None, "profiles": self.public_profiles(None), "me": {}, "shared": [],
                        "moods": {}, "overrides": d["overrides"], "hidden": d["hidden"], "locked": True}
            u = d["users"][pid]
            me = {k: v for k, v in u.items() if k != "history"}
            me["historyCount"] = len(u["history"])
            return {"admin": any(p["id"] == pid and p.get("admin") and p.get("pin") for p in d["profiles"]), "hasAdmin": self.has_admin(),
                    "profile": pid, "profiles": self.public_profiles(pid), "me": me, "shared": d["shared"],
                    "moods": d["moods"], "overrides": d["overrides"], "hidden": d["hidden"]}

    def _find_pl(self, u, plid):
        for lst, shared in ((u["playlists"], False), (self.data["shared"], True)):
            for pl in lst:
                if pl["id"] == plid:
                    return pl, lst
        return None, None

    def handle(self, op, b, pid):
        ids = lambda v: [str(x) for x in (v or []) if re.match(r"^[0-9a-f]{6,20}$", str(x))]
        with self.lock:
            d = self.data
            pid = self.pid(pid)
            if pid is None:
                return {"error": "Für dieses Profil ist die PIN nötig"}
            u = d["users"][pid]
            now = int(time.time())
            if op == "fav":
                tid = str(b.get("id", ""))
                if tid in u["favorites"]:
                    u["favorites"].remove(tid)
                if b.get("on"):
                    u["favorites"].insert(0, tid)
            elif op == "dislike":
                tid = str(b.get("id", ""))
                if tid in u["dislikes"]:
                    u["dislikes"].remove(tid)
                if b.get("on", True):
                    u["dislikes"].append(tid)
                    if tid in u["favorites"]:
                        u["favorites"].remove(tid)
            elif op == "played":
                tid = str(b.get("id", ""))
                p = u["plays"].setdefault(tid, {"n": 0, "t": 0})
                p["n"] += 1
                p["t"] = now
                secs = max(0, min(7200, int(float(b.get("secs") or 0))))
                u["history"].append([now, tid, secs])
                if len(u["history"]) > 100000:
                    del u["history"][:10000]
            elif op == "resume":
                tid = str(b.get("id", ""))
                pos = float(b.get("pos") or 0)
                if pos > 5 and not b.get("done"):
                    u["resume"][tid] = {"pos": round(pos, 1), "dur": round(float(b.get("dur") or 0), 1), "t": now}
                else:
                    u["resume"].pop(tid, None)
            elif op == "mood":
                tid, mood, state = str(b.get("id", "")), str(b.get("mood", ""))[:20], b.get("state")
                lst = [m for m in d["moods"].get(tid, []) if m.lstrip("-") != mood]
                if state == "on":
                    lst.append(mood)
                elif state == "off":
                    lst.append("-" + mood)
                if lst:
                    d["moods"][tid] = lst
                else:
                    d["moods"].pop(tid, None)
            elif op == "create":
                pl = {"id": secrets.token_hex(6), "name": str(b.get("name") or "Neue Playlist")[:80],
                      "tracks": ids(b.get("tracks")), "created": now, "updated": now, "owner": pid}
                (d["shared"] if b.get("shared") else u["playlists"]).insert(0, pl)
                self.save()
                return pl
            elif op in ("update", "add"):
                pl, lst = self._find_pl(u, b.get("id"))
                if not pl:
                    return None
                if op == "add":
                    pl["tracks"] += ids(b.get("tracks"))
                else:
                    if "name" in b:
                        pl["name"] = str(b["name"] or pl["name"])[:80]
                    if "tracks" in b:
                        pl["tracks"] = ids(b["tracks"])
                    if "shared" in b and bool(b["shared"]) != (lst is d["shared"]):
                        lst.remove(pl)
                        (d["shared"] if b["shared"] else u["playlists"]).insert(0, pl)
                pl["updated"] = now
                self.save()
                return pl
            elif op == "delete":
                pl, lst = self._find_pl(u, b.get("id"))
                if pl:
                    lst.remove(pl)
            else:
                return None
            self.save()
            return {"ok": True}

    def _apply_lock(self, d, p, b):
        if "pin" in b:
            pin = str(b.get("pin") or "")
            if pin and not re.match(r"^\d{4,8}$", pin):
                return "Die PIN muss aus 4 bis 8 Ziffern bestehen"
            if pin:
                p["pin"] = self._pinhash(d["secret"], p["id"], pin)
            elif p.get("admin"):
                return "Das Admin-Profil braucht eine PIN"
            else:
                p.pop("pin", None)
        if "hidden" in b:
            if b.get("hidden") and not p.get("pin"):
                return "Ein verstecktes Profil braucht eine PIN"
            p["hidden"] = bool(b.get("hidden"))
        if not p.get("pin"):
            p.pop("hidden", None)
        return None

    @staticmethod
    def photo_path(name):
        return os.path.join(DATA_DIR, "profilbilder", name + ".jpg")

    def _photo(self, p, b):
        """Eigenes Foto speichern (kommt fertig zugeschnitten als JPEG) oder entfernen."""
        if "photo" not in b:
            return None
        new = ""
        if b["photo"]:
            m = re.match(r"^data:image/jpeg;base64,([A-Za-z0-9+/=]+)$", str(b["photo"]))
            try:
                img = base64.b64decode(m.group(1), validate=True) if m else b""
            except ValueError:
                img = b""
            if img[:3] != b"\xff\xd8\xff" or len(img) > 600_000:
                return "Das Foto konnte nicht gespeichert werden"
            new = secrets.token_hex(12)
            os.makedirs(os.path.join(DATA_DIR, "profilbilder"), exist_ok=True)
            with open(self.photo_path(new), "wb") as fh:
                fh.write(img)
        self._drop_photo(p)
        if new:
            p["photo"] = new
        return None

    def _drop_photo(self, p):
        old = p.pop("photo", None)
        if old:
            try:
                os.remove(self.photo_path(old))
            except OSError:
                pass

    def profile_op(self, op, b, token=""):
        with self.lock:
            d = self.data
            if op == "create":
                p = {"id": "p" + secrets.token_hex(4), "name": str(b.get("name") or "Profil")[:30],
                     "emoji": str(b.get("emoji") or "🙂")[:12], "color": int(b.get("color") or 200) % 360}
                d["profiles"].append(p)
                err = self._apply_lock(d, p, b) or self._photo(p, b)
                if err:
                    d["profiles"].remove(p)
                    return {"error": err}
                self._user(d, p["id"])
                self.save()
                return dict(self.public_profiles(p["id"])[-1], token=self.token_for(p))
            for p in d["profiles"]:
                if p["id"] == b.get("id"):
                    if p.get("pin") and not hmac.compare_digest(self.token_for(p), token or ""):
                        return {"error": "Für dieses Profil ist die PIN nötig"}
                    if op == "update":
                        for k in ("name", "emoji"):
                            if b.get(k):
                                p[k] = str(b[k])[:30 if k == "name" else 12]
                        if "color" in b:
                            p["color"] = int(b["color"]) % 360
                        err = self._apply_lock(d, p, b) or self._photo(p, b)
                        if err:
                            return {"error": err}
                    elif op == "delete":
                        if len(d["profiles"]) < 2:
                            return {"error": "Das letzte Profil kann nicht gelöscht werden"}
                        self._drop_photo(p)
                        d["profiles"].remove(p)
                        d["users"].pop(p["id"], None)
                    self.save()
                    out = {q["id"]: q for q in self.public_profiles(p["id"])}.get(p["id"], {"id": p["id"]})
                    return dict(out, token=self.token_for(p)) if op == "update" else out
            return None

    def set_override(self, tid, fields):
        allowed = ("title", "artist", "album", "albumartist", "year", "genre", "track", "disc")
        with self.lock:
            clean = {k: str(v).strip()[:200] for k, v in (fields or {}).items() if k in allowed and str(v).strip()}
            if clean:
                self.data["overrides"][tid] = clean
            else:
                self.data["overrides"].pop(tid, None)
            self.save()

    def dup_ok(self, groups, on):
        """Duplikate, die der Admin geprüft hat und behalten will: Titel -> Gruppe."""
        with self.lock:
            m = self.data.setdefault("dupok", {})
            for g in groups if isinstance(groups, list) else ():
                gid = secrets.token_hex(4)
                for tid in [str(x)[:40] for x in g][:200] if isinstance(g, list) else ():
                    if on:
                        m[tid] = gid
                    else:
                        m.pop(tid, None)
            if groups:
                self.save()
            return dict(m)

    def set_hidden(self, tids, on):
        with self.lock:
            h = set(self.data["hidden"])
            h = h | set(tids) if on else h - set(tids)
            self.data["hidden"] = sorted(h)
            self.save()

    def review(self, pid, year, lib):
        """Jahresrückblick aus dem Verlauf."""
        with self.lock:
            u = self.data["users"].get(self.pid(pid) or "", {})
            hist = list(u.get("history", []))
        with lib.lock:
            tracks = {t["id"]: t for t in lib.data["music"]["tracks"]}
            albums = {a["id"]: a for a in lib.data["music"]["albums"]}
        start = time.mktime((year, 1, 1, 0, 0, 0, 0, 0, -1))
        end = time.mktime((year + 1, 1, 1, 0, 0, 0, 0, 0, -1))
        ev = [(ts, tid, secs) for ts, tid, secs in hist if start <= ts < end and tid in tracks]
        cnt, secs_t, art, alb, gen, months, days, hours = {}, {}, {}, {}, {}, [0] * 12, set(), [0] * 24
        total = 0
        for ts, tid, secs in ev:
            t = tracks[tid]
            s = secs or 180
            total += s
            cnt[tid] = cnt.get(tid, 0) + 1
            secs_t[tid] = secs_t.get(tid, 0) + s
            art[t["artist"]] = art.get(t["artist"], 0) + s
            alb[t["albumId"]] = alb.get(t["albumId"], 0) + s
            if t.get("genre"):
                gen[t["genre"]] = gen.get(t["genre"], 0) + s
            lt = time.localtime(ts)
            months[lt.tm_mon - 1] += s
            hours[lt.tm_hour] += s
            days.add((lt.tm_mon, lt.tm_mday))
        top = lambda dct, n: [k for k, _ in sorted(dct.items(), key=lambda kv: -kv[1])[:n]]
        return {"year": year, "plays": len(ev), "minutes": int(total / 60), "days": len(days),
                "tracks": [{"id": i, "n": cnt[i], "min": int(secs_t[i] / 60)} for i in top(cnt, 10)],
                "artists": [{"name": a, "min": int(art[a] / 60)} for a in top(art, 5)],
                "albums": [{"id": a, "min": int(alb[a] / 60)} for a in top(alb, 5) if a in albums],
                "genres": [{"name": g, "min": int(gen[g] / 60)} for g in top(gen, 5)],
                "months": [int(m / 60) for m in months], "hours": [int(h / 60) for h in hours],
                "first": ev[0][1] if ev else None}


# ---------------------------------------------------------------------------
# Liedtexte (lrclib.net – kostenlos, ohne Anmeldung), auf dem Mac zwischengespeichert
# ---------------------------------------------------------------------------

class Lyrics:
    def __init__(self):
        self.dir = os.path.join(DATA_DIR, "liedtexte")
        os.makedirs(self.dir, exist_ok=True)
        self.sem = threading.Semaphore(2)

    def get(self, t, album, dur):
        key = short_id("ly|" + norm(t["artist"]) + "|" + norm(t["title"]))
        f = os.path.join(self.dir, key + ".json")
        try:
            with open(f, encoding="utf-8") as fh:
                c = json.load(fh)
            if not c.get("none") or time.time() - c.get("t", 0) < 14 * 86400:
                return c
        except Exception:
            pass
        with self.sem:
            res = self._fetch(t, album, dur)
        res["t"] = int(time.time())
        if res.get("offline"):
            return res                                    # Netzproblem: nicht merken, später neu versuchen
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False)
        return res

    def _fetch(self, t, album, dur):
        base = "https://lrclib.net/api/"
        q = {"artist_name": t["artist"], "track_name": t["title"]}
        if album:
            q["album_name"] = album
        if dur:
            q["duration"] = str(int(dur))
        code, body = ONLINE._get(base + "get?" + urllib.parse.urlencode(q))
        codes = [code]
        hit = None
        if code == 200:
            try:
                hit = json.loads(body.decode("utf-8"))
            except Exception:
                hit = None
        if not hit:
            code, body = ONLINE._get(base + "search?" + urllib.parse.urlencode({"track_name": t["title"], "artist_name": t["artist"]}))
            codes.append(code)
            try:
                res = json.loads(body.decode("utf-8")) if code == 200 else []
            except Exception:
                res = []
            cands = [r for r in res if similar(r.get("trackName", ""), t["title"]) >= 0.8 and similar(r.get("artistName", ""), t["artist"]) >= 0.6]
            if dur:
                cands.sort(key=lambda r: abs((r.get("duration") or 0) - dur))
            hit = cands[0] if cands else None
        if not hit:
            return {"offline": True} if all(c == 0 for c in codes) else {"none": True}
        if hit.get("instrumental"):
            return {"instrumental": True}
        return {"synced": hit.get("syncedLyrics") or "", "plain": hit.get("plainLyrics") or ""}


# ---------------------------------------------------------------------------
# Wiedergabe direkt am Mac (Fernbedienung vom iPhone aus) + Wecker
# ---------------------------------------------------------------------------

class MacPlayer:
    def __init__(self):
        custom = os.environ.get("DOMIK_PLAYER")          # nur zum Testen
        self.cmd = custom.split() if custom else (["afplay"] if shutil.which("afplay") else None)
        self.available = bool(self.cmd)
        self.lock = threading.Lock()
        self.queue, self.idx, self.proc = [], -1, None
        self.paused, self.t0, self.pause_at, self.gen = False, 0.0, 0.0, 0
        self.lib = None

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            try:
                if self.paused:
                    os.kill(self.proc.pid, signal.SIGCONT)
                self.proc.terminate()
            except Exception:
                pass
        self.proc = None

    def _start(self):
        self._kill()
        self.gen += 1
        gen = self.gen
        if not (0 <= self.idx < len(self.queue)):
            return
        path = self.lib.files.get(self.queue[self.idx]) if self.lib else None
        if not path:
            return
        try:
            self.proc = subprocess.Popen(self.cmd + [path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            self.proc = None
            return
        self.paused, self.t0 = False, time.time()
        proc = self.proc

        def watch():
            proc.wait()
            with self.lock:
                if gen == self.gen and self.proc is proc:     # Titel ist zu Ende gelaufen
                    self.idx += 1
                    if self.idx < len(self.queue):
                        self._start()
                    else:
                        self.proc = None
        threading.Thread(target=watch, daemon=True).start()

    def command(self, b):
        cmd = b.get("cmd")
        with self.lock:
            if cmd == "play":
                ids = [i for i in (b.get("ids") or []) if self.lib and i in self.lib.files]
                if ids:
                    self.queue, self.idx = ids, max(0, min(int(b.get("index") or 0), len(ids) - 1))
                    self._start()
            elif cmd == "pause" and self.proc and not self.paused:
                os.kill(self.proc.pid, signal.SIGSTOP)
                self.paused, self.pause_at = True, time.time()
            elif cmd == "resume" and self.proc and self.paused:
                os.kill(self.proc.pid, signal.SIGCONT)
                self.t0 += time.time() - self.pause_at
                self.paused = False
            elif cmd == "next" and self.queue:
                self.idx = min(self.idx + 1, len(self.queue) - 1)
                self._start()
            elif cmd == "prev" and self.queue:
                self.idx = max(0, self.idx - 1)
                self._start()
            elif cmd == "stop":
                self.gen += 1
                self._kill()
                self.queue, self.idx = [], -1
        if cmd == "volume":
            self.set_volume(int(b.get("v", 50)))
        return self.status()

    @staticmethod
    def set_volume(v):
        if sys.platform == "darwin":
            subprocess.run(["osascript", "-e", "set volume output volume %d" % max(0, min(100, v))], capture_output=True, timeout=5)

    @staticmethod
    def get_volume():
        if sys.platform != "darwin":
            return None
        try:
            r = subprocess.run(["osascript", "-e", "output volume of (get volume settings)"], capture_output=True, text=True, timeout=5)
            return int(r.stdout.strip())
        except Exception:
            return None

    def status(self):
        playing = self.proc is not None and self.proc.poll() is None
        cur = self.queue[self.idx] if playing and 0 <= self.idx < len(self.queue) else None
        pos = (self.pause_at if self.paused else time.time()) - self.t0 if cur else 0
        return {"available": self.available, "id": cur, "paused": self.paused, "pos": round(pos, 1),
                "index": self.idx, "count": len(self.queue), "volume": self.get_volume()}


class Alarm:
    def __init__(self, player):
        self.file = os.path.join(DATA_DIR, "wecker.json")
        self.player = player
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.cfg = json.load(fh)
        except Exception:
            self.cfg = {"on": False, "time": "07:00", "days": [1, 2, 3, 4, 5], "ids": [], "label": "Gute Laune",
                        "fade": 10, "vol": 45}
        self.fired = ""
        threading.Thread(target=self._loop, daemon=True).start()

    def set(self, b):
        c = self.cfg
        if "on" in b:
            c["on"] = bool(b["on"])
        if re.match(r"^\d{2}:\d{2}$", str(b.get("time", ""))):
            c["time"] = b["time"]
        if isinstance(b.get("days"), list):
            c["days"] = sorted({int(x) for x in b["days"] if 1 <= int(x) <= 7})
        if isinstance(b.get("ids"), list):
            c["ids"] = [str(x) for x in b["ids"]][:300]
        for k, lo, hi in (("fade", 0, 30), ("vol", 5, 100)):
            if k in b:
                c[k] = max(lo, min(hi, int(b[k])))
        if b.get("label"):
            c["label"] = str(b["label"])[:40]
        if b.get("src"):
            c["src"] = str(b["src"])[:40]
        with open(self.file, "w", encoding="utf-8") as fh:
            json.dump(c, fh, ensure_ascii=False)
        return c

    def fire(self):
        c = self.cfg
        ids = list(c.get("ids") or [])
        if not ids or not self.player.available:
            return
        import random
        random.shuffle(ids)
        log("Wecker: guten Morgen! (%s)" % c.get("label"))
        fade = c.get("fade", 10)
        self.player.set_volume(5 if fade else c.get("vol", 45))
        self.player.command({"cmd": "play", "ids": ids})
        if fade:
            steps = max(1, fade * 4)
            for i in range(1, steps + 1):
                time.sleep(15)
                if self.player.status()["id"] is None:
                    break
                self.player.set_volume(int(5 + (c.get("vol", 45) - 5) * i / steps))

    def _loop(self):
        while True:
            time.sleep(15)
            c = self.cfg
            if not c.get("on"):
                continue
            lt = time.localtime()
            key = time.strftime("%Y-%m-%d", lt)
            if time.strftime("%H:%M", lt) == c.get("time") and (lt.tm_wday + 1) in c.get("days", []) and self.fired != key:
                self.fired = key
                threading.Thread(target=self.fire, daemon=True).start()


# ---------------------------------------------------------------------------
# Bibliothek verbessern: Abgleich mit dem iTunes-Katalog (Tags + hochauflösende Cover)
# Ergebnisse sind Vorschläge – übernommen wird nur, was der Nutzer bestätigt.
# ---------------------------------------------------------------------------

def image_size(b):
    """Breite/Höhe aus PNG- oder JPEG-Daten lesen (ohne Bibliothek)."""
    try:
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", b[16:24])
        if b[:2] == b"\xff\xd8":
            i = 2
            while i < len(b) - 9:
                if b[i] != 0xFF:
                    i += 1
                    continue
                marker = b[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", b[i + 5:i + 9])
                    return w, h
                i += 2 + struct.unpack(">H", b[i + 2:i + 4])[0]
    except Exception:
        pass
    return None


CYR = re.compile(r"[Ѐ-ӿ]")
GENERIC_TITLE = re.compile(r"^(track|titel|audio|unbekannt|unknown|untitled)?\s*\d*$", re.I)


def album_id(album_artist, album):
    return short_id("a:" + album_artist.lower() + "|" + album.lower())


def clean_coll(name):
    return re.sub(r"\s+-\s+(EP|Single)$", "", str(name or "")).strip()


class Enricher:
    def __init__(self):
        self.file = os.path.join(DATA_DIR, "vorschlaege.json")
        self.lock = threading.Lock()
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.data = json.load(fh)
        except Exception:
            self.data = {}
        for k, v in (("albums", {}), ("tracks", {}), ("ignored", []), ("done", []), ("applied", {})):
            self.data.setdefault(k, v)
        self.running, self.total, self.count, self.current = False, 0, 0, ""
        self.lib = None

    def save(self):
        with self.lock:
            tmp = self.file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False)
            os.replace(tmp, self.file)

    def start(self, lib, redo=False):
        if self.running:
            return
        self.lib = lib
        with lib.lock:
            albums = [dict(a) for a in lib.data["music"]["albums"]]
            tracks = {t["id"]: dict(t) for t in lib.data["music"]["tracks"]}
        if redo:
            self.data["done"], self.data["applied"] = [], {}
        jobs = [a for a in albums if a["id"] not in self.data["done"]]
        self.total, self.count, self.running = len(jobs), 0, True
        threading.Thread(target=self._run, args=(jobs, tracks), daemon=True).start()

    def _search(self, params, cyr):
        res = None
        for country in (["ru", "de"] if cyr else ["de", "us"]):
            r = None
            for _ in range(3):
                r = ONLINE._search(dict(params, country=country))
                if r is not None:
                    break
                time.sleep(60)                     # Apple bremst – kurz warten
            time.sleep(3.2)
            if r:
                res = (res or []) + r
                if any(True for _ in r):
                    break
        return res or []

    def _lookup(self, cid, cyr):
        for country in (["ru", "de"] if cyr else ["de", "us"]):
            code, body = ONLINE._get("https://itunes.apple.com/lookup?" + urllib.parse.urlencode(
                {"id": cid, "entity": "song", "country": country, "limit": "200"}))
            time.sleep(3.2)
            if code == 200:
                try:
                    songs = [r for r in json.loads(body.decode("utf-8")).get("results", []) if r.get("wrapperType") == "track"]
                    if songs:
                        return songs
                except Exception:
                    pass
        return []

    @staticmethod
    def _fields(song, coll=None):
        f = {"title": song.get("trackName", ""), "artist": song.get("artistName", ""),
             "album": clean_coll(song.get("collectionName", "")),
             "albumartist": (coll or {}).get("artistName") or song.get("collectionArtistName") or song.get("artistName", ""),
             "year": (song.get("releaseDate") or "")[:4], "genre": song.get("primaryGenreName", "")}
        if song.get("trackNumber"):
            f["track"] = str(song["trackNumber"])
        if song.get("discCount", 1) > 1 and song.get("discNumber"):
            f["disc"] = str(song["discNumber"])
        return {k: v for k, v in f.items() if v}

    def _cover_px(self, aid):
        src = self.lib.covers.get(aid)
        if not src:
            return 0
        kind, p = src
        try:
            if kind == "file":
                with open(p, "rb") as fh:
                    b = fh.read(200000)
            else:
                b = read_tags(p, want_cover=True).get("_pic", (None, b""))[1][:200000]
            s = image_size(b)
            return min(s) if s else 0
        except Exception:
            return 0

    def _run(self, jobs, tracks):
        try:
            for a in jobs:
                self.current = "%s – %s" % (a["artist"], a["title"])
                try:
                    self._album(a, [tracks[i] for i in a["tracks"] if i in tracks])
                except Exception as e:
                    log("Abgleich fehlgeschlagen:", a["title"], e)
                with self.lock:
                    self.data["done"].append(a["id"])
                self.count += 1
                if self.count % 5 == 0:
                    self.save()
        finally:
            self.running, self.current = False, ""
            self.save()
            log("Bibliothek verbessern: Abgleich fertig.")

    def _album(self, a, tlist):
        if not tlist:
            return
        g = str(a.get("genre", "")).lower()
        if any(x in g for x in ("hörspiel", "hörbuch", "audiobook", "spoken")):
            return
        cyr = bool(CYR.search(a["artist"] + a["title"]))
        unknown_artist = norm(a["artist"]) in ("unbekannt", "unknown", "")
        single_mode = unknown_artist or a["title"] in ("Einzelne Titel", "") or len(tlist) == 1
        if not single_mode:
            res = self._search({"term": a["artist"] + " " + a["title"], "media": "music", "entity": "album", "limit": "15"}, cyr)
            best, score = None, 0
            for r in res:
                sa = similar(clean_coll(r.get("collectionName")), a["title"])
                sb = similar(r.get("artistName", ""), a["artist"])
                tc = 1 - min(1, abs((r.get("trackCount") or 0) - len(tlist)) / max(len(tlist), 1))
                sc = 0.5 * sa + 0.35 * sb + 0.15 * tc
                if sa >= 0.6 and sb >= 0.5 and sc > score:
                    best, score = r, sc
            if best and score >= 0.72:
                songs = self._lookup(best["collectionId"], cyr)
                cover = re.sub(r"/\d+x\d+bb\.(jpg|png)$", "/1400x1400bb.jpg", best.get("artworkUrl100") or "")
                with self.lock:
                    self.data["albums"][a["id"]] = {"score": round(score, 2), "cover": cover, "px": self._cover_px(a["id"]),
                                                    "name": clean_coll(best.get("collectionName")), "artist": best.get("artistName", ""),
                                                    "year": (best.get("releaseDate") or "")[:4]}
                used = set()
                for t in tlist:
                    bm, bs = None, 0
                    for s in songs:
                        if s.get("trackId") in used:
                            continue
                        st = similar(s.get("trackName", ""), t["title"])
                        num = t.get("track") and s.get("trackNumber") == t["track"] and (s.get("discNumber") or 1) == (t.get("disc") or 1)
                        sc = st * 0.7 + (0.3 if num else 0)
                        if GENERIC_TITLE.match(t["title"]) and num:
                            sc = max(sc, 0.8)
                        if sc > bs:
                            bm, bs = s, sc
                    if bm and bs >= 0.55:
                        used.add(bm.get("trackId"))
                        with self.lock:
                            self.data["tracks"][t["id"]] = {"score": round(bs * score, 2), "f": self._fields(bm, best)}
                return
        if not single_mode:
            if self._mb_album(a, tlist):
                return
            # Deezer: nur ein Cover-Vorschlag, die Titel werden weiter einzeln gesucht
            cover = ONLINE._deezer_cover(a["artist"], a["title"], unknown_artist)
            if cover:
                with self.lock:
                    self.data["albums"][a["id"]] = {"score": 0.7, "cover": cover, "px": self._cover_px(a["id"]),
                                                    "name": a["title"], "artist": a["artist"], "year": ""}
        # einzelne Titel suchen
        for t in tlist[:40]:
            term = t["title"] if unknown_artist else t["artist"] + " " + t["title"]
            res = self._search({"term": term, "media": "music", "entity": "song", "limit": "10"}, bool(CYR.search(term)))
            best, score = None, 0
            for r in res:
                st = similar(r.get("trackName", ""), t["title"])
                sb = 1.0 if unknown_artist else similar(r.get("artistName", ""), t["artist"])
                sc = 0.65 * st + 0.35 * sb
                if st >= 0.85 and sb >= 0.7 and sc > score:
                    best, score = r, sc
            if best:
                f = self._fields(best)
                if a["title"] == "Einzelne Titel" or len(tlist) == 1:
                    with self.lock:
                        self.data["tracks"][t["id"]] = {"score": round(score * (0.85 if unknown_artist else 1), 2), "f": f,
                                                        "cover": re.sub(r"/\d+x\d+bb\.(jpg|png)$", "/1400x1400bb.jpg", best.get("artworkUrl100") or "")}

    @staticmethod
    def _mb_credit(obj):
        return "".join(c.get("name", "") for c in (obj or []) if isinstance(c, dict))

    def _mb_album(self, a, tlist):
        """Zweite Quelle (MusicBrainz): Album, Jahr, Interpret, Tracknummern. Cover kommt aus dem Cover Art Archive."""
        def q(t):
            return '"%s"' % t.replace('"', " ").strip()
        code, body = ONLINE._get("https://musicbrainz.org/ws/2/release/?" + urllib.parse.urlencode(
            {"query": "release:%s AND artist:%s" % (q(a["title"]), q(a["artist"])), "fmt": "json", "limit": "5"}))
        time.sleep(1.1)  # MusicBrainz: höchstens eine Anfrage pro Sekunde
        if code != 200:
            return False
        try:
            rels = json.loads(body.decode("utf-8")).get("releases", [])
        except Exception:
            return False
        best, score = None, 0
        for r in rels:
            if int(r.get("score", 0)) < 90 or not r.get("id"):
                continue
            sa = similar(r.get("title", ""), a["title"])
            sb = similar(self._mb_credit(r.get("artist-credit")), a["artist"])
            tc = 1 - min(1, abs((r.get("track-count") or 0) - len(tlist)) / max(len(tlist), 1))
            sc = 0.5 * sa + 0.35 * sb + 0.15 * tc
            if sa >= 0.75 and sb >= 0.6 and sc > score:
                best, score = r, sc
        if not best or score < 0.72:
            return False
        code, body = ONLINE._get("https://musicbrainz.org/ws/2/release/%s?inc=recordings+artist-credits&fmt=json" % best["id"])
        time.sleep(1.1)
        if code != 200:
            return False
        try:
            rel = json.loads(body.decode("utf-8"))
        except Exception:
            return False
        album_credit = self._mb_credit(rel.get("artist-credit")) or self._mb_credit(best.get("artist-credit"))
        year = (rel.get("date") or "")[:4]
        multi_disc = len(rel.get("media") or []) > 1
        songs = []
        for m in rel.get("media") or []:
            for t in m.get("tracks") or []:
                songs.append({"title": t.get("title") or (t.get("recording") or {}).get("title", ""),
                              "number": str(t.get("position") or ""), "disc": str(m.get("position") or 1),
                              "artist": self._mb_credit(t.get("artist-credit")) or album_credit})
        with self.lock:
            self.data["albums"][a["id"]] = {"score": round(score, 2), "cover": "https://coverartarchive.org/release/%s/front-1200" % best["id"],
                                            "px": self._cover_px(a["id"]), "name": rel.get("title", ""), "artist": album_credit, "year": year}
        used = set()
        for t in tlist:
            bm, bs = None, 0
            for s in songs:
                if id(s) in used:
                    continue
                st = similar(s["title"], t["title"])
                num = bool(t.get("track")) and s["number"] == t["track"] and s["disc"] == (t.get("disc") or "1")
                sc = st * 0.7 + (0.3 if num else 0)
                if sc > bs:
                    bm, bs = s, sc
            if bm and bs >= 0.55:
                used.add(id(bm))
                f = {"title": bm["title"], "artist": bm["artist"], "album": rel.get("title", ""), "albumartist": album_credit, "year": year}
                if bm["number"]:
                    f["track"] = bm["number"]
                if multi_disc:
                    f["disc"] = bm["disc"]
                with self.lock:
                    self.data["tracks"][t["id"]] = {"score": round(bs * score, 2), "f": {k: v for k, v in f.items() if v}}
        return True

    @staticmethod
    def _value(k, v):
        """Wert so, wie ihn die Bibliothek nach dem Einlesen zeigt – sonst käme derselbe Vorschlag immer wieder."""
        v = " ".join(str(v or "").split())[:200].strip()
        if k == "genre":
            return clean_genre(v)                      # „Hip-Hop/Rap“ → „Hip-Hop“
        if k == "year":
            return v[:4]
        if k in ("track", "disc"):
            return str(num(v) or "")
        return v

    @staticmethod
    def _sig(s):
        return short_id(json.dumps(s.get("f") or {}, sort_keys=True, ensure_ascii=False))

    def view(self, lib):
        """Vorschläge, verglichen mit dem aktuellen Stand (Übernommenes verschwindet automatisch)."""
        with lib.lock:
            tracks = {t["id"]: t for t in lib.data["music"]["tracks"]}
            albums = {a["id"]: a for a in lib.data["music"]["albums"]}
        ign = set(self.data["ignored"])
        out_t = {}
        for tid, s in list(self.data["tracks"].items()):
            t = tracks.get(tid)
            if not t or tid in ign or self.data["applied"].get(tid) == self._sig(s):
                continue
            a = albums.get(t["albumId"], {})
            cur = {"title": t["title"], "artist": t["artist"], "album": t["album"], "albumartist": a.get("artist", ""),
                   "year": str(t.get("year") or a.get("year") or ""), "genre": t.get("genre", ""),
                   "track": str(t.get("track") or ""), "disc": str(t.get("disc") or "1")}
            want = {k: self._value(k, v) for k, v in s["f"].items()}
            diff = {k: v for k, v in want.items() if v and v != self._value(k, cur.get(k, "")) and not (k == "disc" and v == "1")}
            if diff:
                out_t[tid] = {"score": s["score"], "diff": diff, "cur": {k: cur.get(k, "") for k in diff}}
        out_a = {}
        for aid, s in self.data["albums"].items():
            if aid in albums and aid not in ign and s.get("cover") and (s.get("px", 0) < 1000) and not albums[aid].get("hd"):
                out_a[aid] = {"cover": s["cover"], "px": s.get("px", 0), "score": s["score"]}
        for tid, s in self.data["tracks"].items():      # Cover für einzelne Titel
            t = tracks.get(tid)
            if t and s.get("cover") and tid not in ign and t["albumId"] not in out_a and t["albumId"] in albums and not albums[t["albumId"]].get("cover"):
                out_a[t["albumId"]] = {"cover": s["cover"], "px": 0, "score": s["score"]}
        return {"running": self.running, "total": self.total, "count": self.count, "current": self.current,
                "checked": len(self.data["done"]), "tracks": out_t, "albums": out_a}

    def apply(self, lib, tids, aids):
        with lib.lock:
            tracks = {t["id"]: t for t in lib.data["music"]["tracks"]}
            albums = {a["id"]: a for a in lib.data["music"]["albums"]}
        new_aid = {}
        for tid in tids:
            s = self.data["tracks"].get(tid)
            t = tracks.get(tid)
            if not s or not t:
                continue
            merged = dict(USER.data["overrides"].get(tid, {}), **{k: self._value(k, v) for k, v in s["f"].items() if self._value(k, v)})
            self.data["applied"][tid] = self._sig(s)
            USER.set_override(tid, merged)
            a = albums.get(t["albumId"], {})
            new_aid[t["albumId"]] = album_id(merged.get("albumartist") or merged.get("artist") or a.get("artist", ""),
                                            merged.get("album") or t["album"])
        # Albumangaben auch für Titel übernehmen, die im Katalog nicht gefunden wurden – sonst zerfällt das Album
        album_f = {}
        for tid in tids:
            t, sg = tracks.get(tid), self.data["tracks"].get(tid)
            if t and sg:
                album_f.setdefault(t["albumId"], {k: self._value(k, sg["f"][k]) for k in ("album", "albumartist", "year", "genre") if self._value(k, sg["f"].get(k))})
        for aid, af in album_f.items():
            for tid in (albums.get(aid) or {}).get("tracks", []):
                if tid not in tids and af:
                    USER.set_override(tid, dict(USER.data["overrides"].get(tid, {}), **af))
        own = os.path.join(DATA_DIR, "eigene-cover")
        os.makedirs(own, exist_ok=True)
        got = 0
        for aid in aids:
            url = (self.data["albums"].get(aid) or {}).get("cover")
            if not url:
                url = next((s.get("cover") for tid, s in self.data["tracks"].items() if s.get("cover") and tracks.get(tid, {}).get("albumId") == aid), None)
            if not url:
                continue
            code, img = ONLINE._get(url)
            if code == 200 and len(img) > 5000:
                for target in {aid, new_aid.get(aid, aid)}:
                    with open(os.path.join(own, target + ".jpg"), "wb") as fh:
                        fh.write(img)
                got += 1
            time.sleep(0.5)
        self.save()
        threading.Thread(target=lib.scan, daemon=True).start()
        return {"ok": True, "tracks": len(tids), "covers": got}

    def ignore(self, ids):
        with self.lock:
            self.data["ignored"] = sorted(set(self.data["ignored"]) | set(ids))
        self.save()


ONLINE = None
USER = None
ANALYZER = None
PROFILES = None
WRITER = None
TRASH = None
LYRICS = None
ENRICH = None
MAC = None
ALARM = None
FOLDERS_FILE = os.path.join(DATA_DIR, "ordner.json")


def load_folders(defaults):
    try:
        with open(FOLDERS_FILE, encoding="utf-8") as fh:
            d = json.load(fh)
        return {k: [str(x) for x in d.get(k, defaults[k]) if str(x).strip()] for k in ("music",)}
    except Exception:
        return defaults


def save_folders(folders):
    with open(FOLDERS_FILE, "w", encoding="utf-8") as fh:
        json.dump(folders, fh, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Tags und Cover fest in die Musikdateien schreiben (MP3, M4A, FLAC)
# Immer erst in eine Kopie, dann prüfen (Ton Byte für Byte gleich), dann austauschen.
# ---------------------------------------------------------------------------

class TagSkip(Exception):
    """Datei wird aus Vorsicht nicht angefasst."""


TAG_FIELDS = ("title", "artist", "album", "albumartist", "year", "genre", "track", "disc")
WRITABLE = (".mp3", ".m4a", ".flac")
_ID3_IDS = {"title": b"TIT2", "artist": b"TPE1", "album": b"TALB", "albumartist": b"TPE2",
            "genre": b"TCON", "track": b"TRCK", "disc": b"TPOS"}
_ID3_V22 = {b"TT1": b"TIT1", b"TT2": b"TIT2", b"TT3": b"TIT3", b"TP1": b"TPE1", b"TP2": b"TPE2", b"TP3": b"TPE3",
            b"TP4": b"TPE4", b"TAL": b"TALB", b"TRK": b"TRCK", b"TPA": b"TPOS", b"TYE": b"TYER", b"TCO": b"TCON",
            b"TCM": b"TCOM", b"TBP": b"TBPM", b"TEN": b"TENC", b"TCR": b"TCOP", b"TPB": b"TPUB", b"TLE": b"TLEN",
            b"COM": b"COMM", b"ULT": b"USLT", b"TCP": b"TCMP", b"TXX": b"TXXX", b"TS2": b"TSO2", b"TSA": b"TSOA",
            b"TSP": b"TSOP", b"TST": b"TSOT", b"TSC": b"TSOC", b"WXX": b"WXXX", b"TSS": b"TSSE", b"TLA": b"TLAN"}


def _img_mime(img):
    return "image/png" if img[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"


def _to_syncsafe(n):
    return bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])


def _id3_build(old, fields, img):
    """old = kompletter bisheriger ID3-Block (oder b""), liefert den neuen Block."""
    ver, frames = 3, []
    if old:
        ver, flags = old[3], old[5]
        if ver not in (2, 3, 4):
            raise TagSkip("unbekannte ID3-Version")
        data = old[10:]
        if flags & 0x80 and ver < 4:
            data = data.replace(b"\xff\x00", b"\xff")
        pos = 0
        if ver == 2 and flags & 0x40:
            raise TagSkip("gepackter Tag")
        if flags & 0x40 and ver >= 3:
            pos = _syncsafe(data[0:4]) if ver == 4 else struct.unpack(">I", data[0:4])[0] + 4
        il, hl = (3, 6) if ver == 2 else (4, 10)
        while pos + hl <= len(data):
            fid = data[pos:pos + il]
            if not fid.strip(b"\x00"):
                break
            if not re.match(rb"^[A-Z0-9 ]+$", fid):
                raise TagSkip("Tag beschädigt")
            if ver == 2:
                size, ff = int.from_bytes(data[pos + 3:pos + 6], "big"), b"\0\0"
            else:
                raw = data[pos + 4:pos + 8]
                if ver == 4 and max(raw) > 127:
                    raise TagSkip("Tag beschädigt")
                size = _syncsafe(raw) if ver == 4 else struct.unpack(">I", raw)[0]
                ff = data[pos + 8:pos + 10]
            body = data[pos + hl:pos + hl + size]
            if len(body) != size:
                raise TagSkip("Tag beschädigt")
            nxt = data[pos + hl + size:pos + hl + size + il]
            if nxt.strip(b"\x00") and not re.match(rb"^[A-Z0-9 ]+$", nxt):
                raise TagSkip("Tag beschädigt")
            pos += hl + size
            if ver == 4 and not ff[1] & 0x0C:
                if ff[1] & 0x02 or flags & 0x80:
                    if ff[1] & 0x01:
                        body = body[4:]
                    body = body.replace(b"\xff\x00", b"\xff")
                elif ff[1] & 0x01:
                    body = body[4:]
                ff = bytes([ff[0], ff[1] & 0x40])
            elif ver == 4 and flags & 0x80:
                raise TagSkip("gepackter Tag")
            if ver == 2:
                if fid == b"PIC":
                    mime = b"image/png" if body[1:4].upper() == b"PNG" else b"image/jpeg"
                    fid, body = b"APIC", body[:1] + mime + b"\0" + body[4:]
                elif fid in _ID3_V22:
                    fid = _ID3_V22[fid]
                else:
                    continue
            frames.append((fid, ff, body))
        if ver == 2:
            ver = 3
    drop, new = set(), []
    for k, v in fields.items():
        ids = [_ID3_IDS[k]] if k != "year" else [b"TDRC" if ver == 4 else b"TYER"]
        drop.update(ids if k != "year" else (b"TYER", b"TDRC", b"TDAT") if ver == 4 else (b"TYER", b"TDRC"))
        body = b"\x03" + v.encode("utf-8") if ver == 4 else b"\x01" + v.encode("utf-16")
        new.append((ids[0], b"\0\0", body))
    pics = []
    if img:
        drop.add(b"APIC")
        pics = [(b"APIC", b"\0\0", b"\x00" + _img_mime(img).encode() + b"\0\x03\0" + img)]
    keep = [f for f in frames if f[0] not in drop]
    order = new + [f for f in keep if f[0][:1] == b"T"] + [f for f in keep if f[0][:1] != b"T"] + pics
    out = b"".join(i + (_to_syncsafe(len(b)) if ver == 4 else struct.pack(">I", len(b))) + ff + b for i, ff, b in order)
    out += b"\0" * 1024
    if len(out) >= 1 << 28:
        raise TagSkip("Tag zu groß")
    return b"ID3" + bytes([ver, 0, 0]) + _to_syncsafe(len(out)) + out


def _copy_rest(src, dst, n):
    h = hashlib.sha1()
    while n > 0:
        b = src.read(min(1 << 20, n))
        if not b:
            raise TagSkip("Datei unvollständig")
        dst.write(b)
        h.update(b)
        n -= len(b)
    return h.hexdigest()


def _hash_part(path, start, n):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        f.seek(start)
        while n > 0:
            b = f.read(min(1 << 20, n))
            if not b:
                return ""
            h.update(b)
            n -= len(b)
        return h.hexdigest() if not f.read(1) else ""


def _write_mp3(src, tmp, fields, img):
    total = os.path.getsize(src)
    with open(src, "rb") as f, open(tmp, "wb") as o:
        head = f.read(10)
        old = b""
        if head[:3] == b"ID3":
            n = _syncsafe(head[6:10])
            old = head + f.read(n)
            if len(old) != n + 10:
                raise TagSkip("Tag beschädigt")
            if head[3] == 4 and head[5] & 0x10:
                f.read(10)
            if f.read(3) == b"ID3":
                raise TagSkip("mehrere Tags")
            f.seek(-3, 1)
        else:
            f.seek(0)
        start = f.tell()
        tag = _id3_build(old, fields, img)
        o.write(tag)
        want = _copy_rest(f, o, total - start)
    if _hash_part(tmp, len(tag), total - start) != want:
        raise TagSkip("Prüfung fehlgeschlagen")


def _write_flac(src, tmp, fields, img):
    names = {"title": "TITLE", "artist": "ARTIST", "album": "ALBUM", "albumartist": "ALBUMARTIST",
             "year": "DATE", "genre": "GENRE", "track": "TRACKNUMBER", "disc": "DISCNUMBER"}
    total = os.path.getsize(src)
    with open(src, "rb") as f, open(tmp, "wb") as o:
        if f.read(4) != b"fLaC":
            raise TagSkip("kein reines FLAC")
        blocks = []
        while True:
            h = f.read(4)
            if len(h) < 4:
                raise TagSkip("Datei unvollständig")
            n = int.from_bytes(h[1:4], "big")
            d = f.read(n)
            if len(d) != n:
                raise TagSkip("Datei unvollständig")
            blocks.append((h[0] & 127, d))
            if h[0] & 128:
                break
        start = f.tell()
        vendor, items = b"Domik", []
        for t, d in blocks:
            if t == 4:
                p = 4 + struct.unpack("<I", d[:4])[0]
                vendor = d[4:p]
                cnt = struct.unpack("<I", d[p:p + 4])[0]
                p += 4
                for _ in range(cnt):
                    ln = struct.unpack("<I", d[p:p + 4])[0]
                    items.append(d[p + 4:p + 4 + ln])
                    p += 4 + ln
        gone = {names[k].lower() for k in fields} | ({"album artist"} if "albumartist" in fields else set())
        items = [i for i in items if i.split(b"=", 1)[0].decode("utf-8", "replace").lower() not in gone]
        items += [("%s=%s" % (names[k], v)).encode("utf-8") for k, v in fields.items()]
        vc = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(items)) + b"".join(struct.pack("<I", len(i)) + i for i in items)
        out = [b for b in blocks if b[0] not in (1, 4) and not (img and b[0] == 6)]
        out.insert(1, (4, vc))
        if img:
            mime = _img_mime(img).encode()
            w, h = image_size(img) or (0, 0)
            out.append((6, struct.pack(">II", 3, len(mime)) + mime + struct.pack(">IIIIII", 0, w, h, 24, 0, len(img)) + img))
        out.append((1, b"\0" * 1024))
        if out[0][0] != 0 or any(len(d) >= 1 << 24 for _, d in out):
            raise TagSkip("Aufbau nicht unterstützt")
        meta = b"fLaC" + b"".join(bytes([t | (128 if i == len(out) - 1 else 0)]) + len(d).to_bytes(3, "big") + d for i, (t, d) in enumerate(out))
        o.write(meta)
        want = _copy_rest(f, o, total - start)
    if _hash_part(tmp, len(meta), total - start) != want:
        raise TagSkip("Prüfung fehlgeschlagen")


def _atoms(b):
    out, p = [], 0
    while p + 8 <= len(b):
        n, t = struct.unpack(">I4s", b[p:p + 8])
        if n < 8 or p + n > len(b):
            raise TagSkip("Aufbau nicht unterstützt")
        out.append((t, b[p + 8:p + n]))
        p += n
    if b[p:].strip(b"\0"):
        raise TagSkip("Aufbau nicht unterstützt")
    return out


def _atom(t, d):
    return struct.pack(">I4s", len(d) + 8, t) + d


def _shift_offsets(moov, delta, limit):
    """Verschiebt die Sprungtabellen (stco/co64), wenn der Ton in der Datei nach hinten rückt."""
    out = b""
    for t, d in _atoms(moov):
        if t in (b"trak", b"mdia", b"minf", b"stbl"):
            d = _shift_offsets(d, delta, limit)
        elif t in (b"stco", b"co64"):
            n = struct.unpack(">I", d[4:8])[0]
            f = ">%d%s" % (n, "I" if t == b"stco" else "Q")
            v = [x + delta if x >= limit else x for x in struct.unpack(f, d[8:8 + struct.calcsize(f)])]
            if t == b"stco" and v and max(v) >= 1 << 32:
                raise TagSkip("Datei zu groß")
            d = d[:8] + struct.pack(f, *v)
        out += _atom(t, d)
    return out


def _write_m4a(src, tmp, fields, img):
    names = {"title": b"\xa9nam", "artist": b"\xa9ART", "album": b"\xa9alb", "albumartist": b"aART",
             "year": b"\xa9day", "genre": b"\xa9gen", "track": b"trkn", "disc": b"disk"}
    total = os.path.getsize(src)
    with open(src, "rb") as f, open(tmp, "wb") as o:
        top = []                                             # (Typ, Anfang, Ende)
        p = 0
        while p < total:
            f.seek(p)
            h = f.read(16)
            if len(h) < 8:
                raise TagSkip("Datei unvollständig")
            n, t = struct.unpack(">I4s", h[:8])
            n = struct.unpack(">Q", h[8:16])[0] if n == 1 else total - p if n == 0 else n
            if n < 8 or p + n > total:
                raise TagSkip("Datei unvollständig")
            top.append((t, p, p + n))
            p += n
        kinds = [t for t, _, _ in top]
        if kinds.count(b"moov") != 1 or b"moof" in kinds or b"mdat" not in kinds or kinds[0] != b"ftyp":
            raise TagSkip("Aufbau nicht unterstützt")
        _, ms, me = top[kinds.index(b"moov")]
        f.seek(ms)
        moov = _atoms(f.read(me - ms)[8:])
        udta = next((d for t, d in moov if t == b"udta"), None)
        ul = _atoms(udta) if udta else []
        meta = next((d for t, d in ul if t == b"meta"), None)
        if meta is None:
            ml = [(b"hdlr", b"\0" * 8 + b"mdirappl" + b"\0" * 9), (b"ilst", b"")]
            vf = b"\0" * 4
        else:
            vf, ml = meta[:4], _atoms(meta[4:])
        il = _atoms(next((d for t, d in ml if t == b"ilst"), b""))
        def pair(tag, v):
            m = re.match(r"^\s*(\d+)(?:\s*/\s*(\d+))?", v)
            a = int(m.group(1)) if m else 0
            old = next((d for t, d in il if t == tag), b"")
            b = int(m.group(2)) if m and m.group(2) else struct.unpack(">H", old[20:22])[0] if len(old) >= 22 else 0
            if a > 65535 or b > 65535:
                raise TagSkip("Nummer ungültig")
            return struct.pack(">HHH", 0, a, b) + (b"\0\0" if tag == b"trkn" else b"")
        new = []
        for k, v in fields.items():
            if k in ("track", "disc"):
                new.append((names[k], _atom(b"data", struct.pack(">II", 0, 0) + pair(names[k], v))))
            else:
                new.append((names[k], _atom(b"data", struct.pack(">II", 1, 0) + v.encode("utf-8"))))
        if img:
            new.append((b"covr", _atom(b"data", struct.pack(">II", 14 if _img_mime(img) == "image/png" else 13, 0) + img)))
        gone = {t for t, _ in new} | ({b"gnre"} if "genre" in fields else set())
        ilst = b"".join(_atom(t, d) for t, d in [x for x in il if x[0] not in gone] + new)
        ml = [(t, d) for t, d in ml if t not in (b"ilst", b"free")]
        meta = vf + b"".join(_atom(t, d) for t, d in ml) + _atom(b"ilst", ilst)
        ud = b"".join(_atom(t, d) for t, d in ul if t != b"meta") + _atom(b"meta", meta)
        body = b"".join(_atom(t, d) for t, d in moov if t != b"udta") + _atom(b"udta", ud)
        delta = len(body) + 8 - (me - ms)
        moov_new = _atom(b"moov", _shift_offsets(body, delta, me))
        if len(moov_new) != me - ms + delta:
            raise TagSkip("Aufbau nicht unterstützt")
        f.seek(0)
        a = _copy_rest(f, o, ms)
        o.write(moov_new)
        f.seek(me)
        b = _copy_rest(f, o, total - me)
    if _hash_part(tmp, ms + len(moov_new), total - me) != b:
        raise TagSkip("Prüfung fehlgeschlagen")
    with open(tmp, "rb") as g:
        if hashlib.sha1(g.read(ms)).hexdigest() != a:
            raise TagSkip("Prüfung fehlgeschlagen")


def _same_tag(k, a, b):
    a, b = str(a or "").strip(), str(b or "").strip()
    if k == "year":
        return a[:4] == b[:4]
    if k in ("track", "disc"):
        return num(a) == num(b)
    return a == b


def write_tags(path, fields, img):
    """Schreibt fields/img in die Datei. Liefert die neu gelesenen Tags. Bei Zweifeln: TagSkip, Original bleibt."""
    ext = os.path.splitext(path)[1].lower()
    st = os.stat(path)
    if shutil.disk_usage(os.path.dirname(path)).free < st.st_size + 300_000_000:
        raise OSError("zu wenig Platz auf der Festplatte")
    tmp = os.path.join(os.path.dirname(path), ".domik-%s%s" % (secrets.token_hex(6), ext))
    try:
        {".mp3": _write_mp3, ".flac": _write_flac, ".m4a": _write_m4a}[ext](path, tmp, fields, img)
        new = read_tags(tmp, want_cover=True)
        for k, v in fields.items():
            if not _same_tag(k, new.get(k), v):
                raise TagSkip("Prüfung fehlgeschlagen (%s)" % k)
        if img and (new.get("_pic") or ("", b""))[1] != img:
            raise TagSkip("Prüfung fehlgeschlagen (Cover)")
        now = os.stat(path)
        if (now.st_size, now.st_mtime) != (st.st_size, st.st_mtime):
            raise TagSkip("Datei wurde gerade geändert")
        with open(tmp, "rb+") as fh:
            os.fsync(fh.fileno())
        try:
            shutil.copymode(path, tmp)
        except OSError:
            pass
        os.replace(tmp, path)
        return {k: v for k, v in new.items() if k != "_pic"}
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


class TagWriter:
    """Überträgt Korrekturen und Cover aus Domik in die Musikdateien – nur wenn eingeschaltet."""

    def __init__(self):
        self.file = os.path.join(DATA_DIR, "in-dateien.json")
        self.backup = os.path.join(DATA_DIR, "tag-sicherung")
        self.d = {"on": False, "added": {}, "cover": {}, "skip": {}, "count": 0}
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.d.update(json.load(fh))
        except Exception:
            pass
        self.todo, self.error, self.busy = 0, "", False
        self.served = {}
        self.lock = threading.Lock()
        self.wake = threading.Event()
        threading.Thread(target=self._worker, daemon=True).start()

    def _save(self):
        with self.lock:
            s = json.dumps(self.d, ensure_ascii=False)
        with open(self.file + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(s)
        os.replace(self.file + ".tmp", self.file)

    def set_enabled(self, on):
        self.d["on"], self.error = bool(on), ""
        if on:
            self.d["skip"] = {}
        self._save()
        self.wake.set()

    def status(self, lib):
        if not self.busy:
            self.todo = len(self.plan(lib))
        return {"on": self.d["on"], "todo": self.todo, "count": self.d["count"], "skipped": len(self.d["skip"]),
                "error": self.error, "busy": self.busy}

    def plan(self, lib):
        """[(Titel-ID, Felder, Coverdatei oder None)] – nur was sich wirklich unterscheidet."""
        with lib.lock:
            tracks, files = lib.data["music"]["tracks"], dict(lib.files)
            keys, covers = dict(lib.keys), dict(lib.covers)
        out, sig = [], {}
        for t in tracks:
            tid = t["id"]
            path, ck = files.get(tid), keys.get(tid)
            if not path or not ck or self.d["skip"].get(tid) == ck or os.path.splitext(path)[1].lower() not in WRITABLE:
                continue
            raw = lib.tag_cache.get(ck)
            if raw is None:
                continue
            want = dict(fix_tags(raw), **(USER.data["overrides"].get(tid) or {}))
            f = {k: str(want[k]).strip() for k in TAG_FIELDS if want.get(k) and not _same_tag(k, raw.get(k), want[k])}
            pic, src = None, covers.get(t["albumId"])
            if src and src[0] == "file" and os.path.abspath(src[1]).startswith(DATA_DIR + os.sep):
                own = os.path.basename(os.path.dirname(src[1])) == "eigene-cover"
                if src[1] not in sig:
                    try:
                        s = os.stat(src[1])
                        sig[src[1]] = "%d-%d" % (s.st_size, int(s.st_mtime))
                    except OSError:
                        sig[src[1]] = ""
                if sig[src[1]] and ((own and self.d["cover"].get(tid) != sig[src[1]]) or (not own and not raw.get("hascover"))):
                    pic = src[1]
            if f or pic:
                out.append((tid, f, pic, sig.get(pic)))
        return out

    def _image(self, p):
        with open(p, "rb") as fh:
            img = fh.read()
        if len(img) > 450_000 or img[:3] != b"\xff\xd8\xff":
            img = make_small_cover(img, "datei-" + short_id(p + str(len(img))), 1000) or img
        if img[:3] != b"\xff\xd8\xff" and img[:8] != b"\x89PNG\r\n\x1a\n":
            raise TagSkip("Cover-Format nicht unterstützt")
        return img

    def _one(self, lib, tid, fields, pic, sig):
        with lib.write_lock, lib.file_lock:
            path, ck = lib.files.get(tid), lib.keys.get(tid)
            st = os.stat(path)
            rel = os.path.relpath(path, lib.root)
            if ck != "v2|%s|%d|%d" % (rel, st.st_size, int(st.st_mtime)):
                raise TagSkip("Datei wurde geändert")
            if is_cloud_only(path, st):
                raise TagSkip("nur in iCloud")
            img = self._image(pic) if pic else None
            old = read_tags(path, want_cover=True)
            os.makedirs(self.backup, exist_ok=True)
            rec = {"datei": path, "zeit": time.strftime("%Y-%m-%d %H:%M"), "vorher": {k: old[k] for k in TAG_FIELDS if k in old}}
            if img and old.get("_pic"):
                rec["cover"] = hashlib.sha1(old["_pic"][1]).hexdigest()[:16] + ".jpg"
                bp = os.path.join(self.backup, rec["cover"])
                if not os.path.exists(bp):
                    with open(bp, "wb") as fh:
                        fh.write(old["_pic"][1])
            with open(os.path.join(self.backup, "alte-tags.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            # „Hinzugefügt am“ merken: durch das Austauschen bekäme die Datei sonst ein neues Datum
            with self.lock:
                self.d["added"].setdefault(tid, int(getattr(st, "st_birthtime", 0) or st.st_mtime))
            self._save()
            tags = write_tags(path, fields, img)
            ns = os.stat(path)
            nk = "v2|%s|%d|%d" % (rel, ns.st_size, int(ns.st_mtime))
            with lib.lock:
                lib.tag_cache[nk] = tags
                lib.keys[tid] = nk
            for store, lk in ((ANALYZER.features, ANALYZER.lock), (PROFILES.data, PROFILES.lock)):   # Analyse gilt weiter
                with lk:
                    if ck in store:
                        store[nk] = store[ck]
                        if nk != ck:
                            del store[ck]
            SPECTRUM.move(ck, nk)
            if pic:
                with self.lock:
                    self.d["cover"][tid] = sig
            ov = USER.data["overrides"].get(tid)
            if ov and all(_same_tag(k, tags.get(k), v) for k, v in ov.items()):
                USER.set_override(tid, None)
            with self.lock:
                self.d["count"] += 1

    def _flush(self):
        ANALYZER._save()
        PROFILES._save()
        self._save()

    def _worker(self):
        while True:
            self.wake.wait(20)
            self.wake.clear()
            lib = Handler.lib
            if not self.d["on"] or not lib or lib.scanning or not lib.data["scannedAt"] or not USER:
                continue
            try:
                jobs = self.plan(lib)
                self.todo, n, wrote = len(jobs), 0, False
                if not jobs:
                    continue
                self.busy = True
                log("In Dateien schreiben: %d Dateien …" % len(jobs)) if len(jobs) > 3 else None
                for tid, f, pic, sig in jobs:
                    if not self.d["on"]:
                        break
                    if time.time() - self.served.get(tid, 0) < 1200:      # läuft gerade irgendwo: später
                        continue
                    try:
                        self._one(lib, tid, f, pic, sig)
                        wrote = True
                    except TagSkip as e:
                        log("Übersprungen:", os.path.basename(lib.files.get(tid) or "?"), "–", e)
                        self.d["skip"][tid] = lib.keys.get(tid)
                    except FileNotFoundError:
                        if not os.path.isdir(os.path.dirname(lib.files.get(tid) or "")):
                            raise
                    except (struct.error, IndexError, ValueError, UnicodeError):
                        log("Übersprungen:", os.path.basename(lib.files.get(tid) or "?"), "– Aufbau nicht lesbar")
                        self.d["skip"][tid] = lib.keys.get(tid)
                    self.todo -= 1
                    n += 1
                    if n % 50 == 0:
                        self._flush()
                    time.sleep(0.05)
                self._flush()
                if wrote:
                    lib.scan()
                    log("In Dateien schreiben: %d fertig, %d übersprungen." % (self.d["count"], len(self.d["skip"])))
            except OSError as e:                                    # Platte voll, schreibgeschützt, abgezogen
                self.error = "Schreiben nicht möglich: %s" % (e.strerror or e)
                log("In Dateien schreiben angehalten –", self.error)
                self.d["on"] = False
                self._flush()
            except Exception as e:
                log("In Dateien schreiben:", type(e).__name__, e)
            finally:
                self.busy = False


class Trash:
    """Gelöschte Titel: erst in einen Papierkorb auf derselben Festplatte, endgültig erst auf Wunsch."""
    NAME = ".Domik-Papierkorb"

    def __init__(self):
        self.file = os.path.join(DATA_DIR, "papierkorb.json")
        self.lock = threading.Lock()
        try:
            with open(self.file, encoding="utf-8") as fh:
                self.items = json.load(fh)
        except Exception:
            self.items = []

    def _save(self):
        with open(self.file + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(self.items, fh, ensure_ascii=False)
        os.replace(self.file + ".tmp", self.file)

    def view(self):
        with self.lock:
            return {"items": [{k: i[k] for k in ("id", "title", "artist", "album", "size", "at")} for i in reversed(self.items)],
                    "size": sum(i["size"] for i in self.items)}

    def info(self, lib, ids):
        """Größe, Ordner und Klangprofil, damit man Duplikate vergleichen kann."""
        with lib.lock:
            files, keys = dict(lib.files), dict(lib.keys)
        out = {}
        for tid in ids[:20000]:
            fp = files.get(tid)
            try:
                st = os.stat(fp)
            except (OSError, TypeError):
                continue
            out[tid] = {"size": st.st_size, "file": os.path.basename(fp), "p": PROFILES.data.get(keys.get(tid)) or ""}
        return out

    def delete(self, lib, pairs):
        """pairs = [{id, keep}] – keep ist der Titel, der bleibt.
        {id, single: true} löscht einen einzelnen Titel ohne Ersatz (nur nach ausdrücklicher Nachfrage in der App)."""
        done, failed = [], []
        gone = {str(p.get("id")) for p in pairs}
        if not lib.file_lock.acquire(timeout=25):
            return {"error": "Domik schreibt gerade Dateien – bitte gleich noch einmal"}
        try:
            with lib.lock:
                info = {t["id"]: t for t in lib.data["music"]["tracks"]}
                info.update({t["id"]: t for t in lib.data.get("hiddenTracks") or []})
                files = dict(lib.files)
            roots = [os.path.abspath(r) for r in lib.roots("music")]
            todo, moved = [], []
            for pr in pairs:
                tid, keep = str(pr.get("id")), str(pr.get("keep") or "")
                fp, t = files.get(tid), info.get(tid)
                try:
                    if not fp or not t:
                        raise ValueError("unbekannter Titel")
                    single = pr.get("single") is True and not keep
                    kp = files.get(keep)
                    # Der Titel, der bleibt, muss wirklich da sein und darf nicht selbst gelöscht werden
                    if not single and (keep == tid or keep in gone or not kp or not os.path.isfile(kp) or os.path.samefile(kp, fp)):
                        raise ValueError("kein anderer Titel übrig")
                    root = next((r for r in roots if os.path.abspath(fp).startswith(r + os.sep)), None)
                    if not root:
                        raise ValueError("liegt außerhalb des Musikordners")
                    st = os.stat(fp)
                    if is_cloud_only(fp, st):
                        raise ValueError("liegt nur in iCloud")
                    iid = secrets.token_hex(6)
                    bin_dir = os.path.join(root, self.NAME)
                    os.makedirs(bin_dir, exist_ok=True)
                    dst = os.path.join(bin_dir, iid + os.path.splitext(fp)[1])
                    rec = {"id": iid, "from": fp, "to": dst, "title": t.get("title", ""), "artist": t.get("artist", ""),
                           "album": t.get("album", ""), "size": st.st_size, "at": int(time.time())}
                    todo.append((tid, keep, fp, dst, rec, single))
                except (OSError, ValueError) as e:
                    failed.append({"id": tid, "why": getattr(e, "strerror", None) or str(e)})
            with self.lock:
                self.items.extend(x[4] for x in todo)     # erst merken, dann verschieben – so geht nichts verloren
                self._save()
                for tid, keep, fp, dst, rec, single in todo:
                    try:
                        os.rename(fp, dst)
                    except OSError as e:
                        self.items.remove(rec)
                        failed.append({"id": tid, "why": e.strerror or str(e)})
                        continue
                    done.append(tid)
                    if not single:            # einzeln gelöscht: Herzen bleiben gemerkt, falls er zurückgeholt wird
                        moved.append((tid, keep))
                if len(done) < len(todo):
                    self._save()
            if moved:
                USER.replace_tracks(moved)
        finally:
            lib.file_lock.release()
        if done:
            lib.drop(done)
            lib.save_soon()
            log("Papierkorb: %d Titel verschoben." % len(done))
        return {"ok": True, "done": done, "failed": failed}

    def restore(self, lib, ids):
        n, err = 0, ""
        with self.lock:
            for i in [x for x in self.items if x["id"] in ids]:
                try:
                    if os.path.exists(i["from"]):
                        raise OSError(0, "Dort liegt schon eine Datei")
                    os.makedirs(os.path.dirname(i["from"]), exist_ok=True)
                    os.rename(i["to"], i["from"])
                    self.items.remove(i)
                    n += 1
                except OSError as e:
                    err = e.strerror or str(e)
            self._save()
        if n:
            threading.Thread(target=lib.scan, daemon=True).start()
        return {"ok": True, "n": n, "error": err} if err else {"ok": True, "n": n}

    def purge(self, ids):
        """Endgültig löschen – nur Dateien, die wirklich im Papierkorb liegen."""
        n, err = 0, ""
        with self.lock:
            for i in [x for x in self.items if x["id"] in ids]:
                if os.path.basename(os.path.dirname(i["to"])) != self.NAME:
                    continue
                try:
                    if os.path.exists(i["to"]):
                        os.remove(i["to"])
                    elif not os.path.isdir(os.path.dirname(i["to"])):
                        raise OSError(0, "Festplatte nicht angeschlossen")
                    self.items.remove(i)
                    n += 1
                except OSError as e:
                    err = e.strerror or str(e)
            self._save()
        log("Papierkorb: %d Titel endgültig gelöscht." % n)
        return {"ok": True, "n": n, "error": err} if err else {"ok": True, "n": n}


class CoverWarmer:
    """Verkleinert alle Cover vorab, damit sie auf dem iPhone sofort erscheinen."""

    def __init__(self):
        self.done = set()
        threading.Thread(target=self._worker, daemon=True).start()

    def _worker(self):
        while True:
            time.sleep(20)
            lib = Handler.lib
            if not lib or lib.scanning or (WRITER and WRITER.busy):
                continue
            with lib.lock:
                jobs = [(a, s) for a, s in lib.covers.items() if (a, s, lib.data["scannedAt"] if s[0] == "tag" else 0) not in self.done]
                at = lib.data["scannedAt"]
            n = 0
            for aid, src in jobs:
                if lib.scanning or lib.data["scannedAt"] != at:
                    break
                try:
                    st = os.stat(src[1])
                    key = short_id("%s|%d|%d" % (src[1], st.st_size, int(st.st_mtime)))
                    miss = [s for s in (160, 320, 640) if not os.path.exists(os.path.join(DATA_DIR, "klein", "%s-%d.jpg" % (key, s)))]
                    if miss:
                        if src[0] == "file":
                            with open(src[1], "rb") as fh:
                                img = fh.read()
                        else:
                            img = (read_tags(src[1], want_cover=True).get("_pic") or ("", b""))[1]
                        for s in miss:
                            if img:
                                make_small_cover(img, key, s)
                        n += 1
                        time.sleep(0.1)
                except Exception:
                    pass
                self.done.add((aid, src, at if src[0] == "tag" else 0))
            if n:
                log("Cover vorbereitet: %d Alben." % n)


# ---------------------------------------------------------------------------
# HTTP-Server
# ---------------------------------------------------------------------------

def slim_library(d, feats, keys):
    """Liederliste in Spalten statt einzelner Einträge: viel kleiner und auf dem Handy schneller gelesen."""
    words, strings = {}, []

    def w(x):
        if x not in words:
            words[x] = len(strings)
            strings.append(x)
        return words[x]
    tracks, albums = d["music"]["tracks"], d["music"]["albums"]
    ti = {t["id"]: i for i, t in enumerate(tracks)}
    ai = {a["id"]: i for i, a in enumerate(albums)}
    t_keys = {"id", "title", "artist", "album", "albumId", "track", "disc", "genre", "year", "added", "ext", "cloud"}
    a_keys = {"id", "title", "artist", "year", "tracks", "cover", "added", "genre"}
    f, tx, ax = [], {}, {}
    for i, t in enumerate(tracks):
        v = feats.get(keys.get(t["id"], ""))
        f.extend(v if v and len(v) == 4 and v[0] else (0, 0, 0, 0))
        x = {k: y for k, y in t.items() if k not in t_keys or (k == "cloud" and y)}
        if x:
            tx[i] = x
    for i, a in enumerate(albums):
        x = {k: y for k, y in a.items() if k not in a_keys}
        if x:
            ax[i] = x
    return {"v": 2, "s": strings, "o": {k: v for k, v in d.items() if k != "music"},
            "t": {"id": [t["id"] for t in tracks], "title": [t["title"] for t in tracks], "artist": [w(t["artist"]) for t in tracks],
                  "album": [w(t["album"]) for t in tracks], "alb": [ai[t["albumId"]] for t in tracks], "track": [t["track"] for t in tracks],
                  "disc": [t["disc"] for t in tracks], "genre": [w(t.get("genre") or "") for t in tracks], "year": [w(t.get("year") or "") for t in tracks],
                  "added": [t["added"] for t in tracks], "ext": [w(t.get("ext") or "") for t in tracks], "f": f, "x": tx},
            "a": {"id": [a["id"] for a in albums], "title": [a["title"] for a in albums], "artist": [w(a["artist"]) for a in albums],
                  "year": [w(a.get("year") or "") for a in albums], "tracks": [[ti[i] for i in a["tracks"] if i in ti] for a in albums],
                  "cover": [1 if a.get("cover") else 0 for a in albums], "added": [a["added"] for a in albums], "genre": [w(a.get("genre") or "") for a in albums], "x": ax}}


class Handler(BaseHTTPRequestHandler):
    server_version = "Domik/" + VERSION
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True     # kleine Antworten sofort schicken, nicht erst auf eine Bestätigung warten
    lib = None
    port = 8642
    password = None
    tokens = set()
    cover_cache = {}

    def log_message(self, fmt, *args):
        pass

    # ---- Hilfen ----
    lib_cache = {}
    lib_rev = 0         # zählt hoch, wenn sich Cover oder Klangdaten ändern

    def send_packed(self, body, ctype, ready=None, head=()):
        """Gepackt senden; hat das Gerät schon denselben Stand, nur kurz „unverändert“ antworten."""
        tag = ready["tag"] if ready else '"%s"' % hashlib.sha1(body).hexdigest()[:20]
        same = self.headers.get("If-None-Match", "").replace("W/", "") == tag
        self.send_response(304 if same else 200)
        gz = not same and "gzip" in self.headers.get("Accept-Encoding", "")
        if gz:
            body = ready["gz"] if ready else gzip.compress(body, 5)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("ETag", tag)
        for k, v in head:
            self.send_header(k, v)
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", "private, no-cache")
        if not same:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not same and self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, data, ctype, cache="public, max-age=86400"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def not_found(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def authed(self):
        if not self.password:
            return True
        if self.client_address[0] in ("127.0.0.1", "::1") and not self.headers.get("X-Forwarded-For"):
            return True          # direkt am Mac (z. B. Menüleisten-Symbol) – kein Passwort nötig
        cookie = self.headers.get("Cookie", "")
        m = re.search(r"hf_token=([A-Za-z0-9_-]+)", cookie)
        return bool(m and m.group(1) in Handler.tokens)

    def profile(self):
        pid = urllib.parse.unquote(self.headers.get("X-Domik-Profil") or "")
        return USER.authorized(pid, self.headers.get("X-Domik-Token") or "")

    def is_admin(self):
        return USER.is_admin(urllib.parse.unquote(self.headers.get("X-Domik-Profil") or ""), self.headers.get("X-Domik-Token") or "")

    # Alles, was die gemeinsame Bibliothek oder den Mac verändert. Hören, Herzen, Playlists und das eigene Profil bleiben für alle.
    ADMIN_POST = {"/api/override", "/api/hide", "/api/dupok", "/api/cover-upload", "/api/cover-reset", "/api/covers/retry", "/api/settings",
                  "/api/analysis/restart", "/api/alarm", "/api/mac", "/api/remote/password", "/api/remote/https", "/api/user/mood"}
    ADMIN_GET = {"/api/enrich", "/api/remote", "/api/browse", "/api/alarm"}

    def may_manage(self, path=""):
        if not USER.has_admin() or self.is_admin():
            return True                                   # ohne Admin gilt alles wie früher
        # Menüleisten-Symbol direkt am Mac: darf die Musik am Mac stoppen
        return path == "/api/mac" and self.client_address[0] in ("127.0.0.1", "::1") and not self.headers.get("X-Forwarded-For") \
            and not self.headers.get("X-Domik-Profil") and self.read_body().get("cmd") == "stop"

    def no_admin(self):
        return self.send_json({"error": "Das darf nur der Admin"}, 403)

    def read_body(self):
        raw = getattr(self, "_raw", b"")
        if not raw or len(raw) > 1_000_000:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---- Routen ----
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/" or path == "/index.html":
            return self.serve_static("index.html")
        if path.startswith("/app/"):
            return self.serve_static(path[5:])
        if path == "/sw.js":
            return self.serve_static("sw.js")
        if path in ("/manifest.webmanifest", "/icon.png", "/apple-touch-icon.png"):
            return self.serve_static(path.lstrip("/").replace("apple-touch-icon.png", "icon.png"))
        if not path.startswith("/api/"):
            return self.not_found()
        if path == "/api/status":
            return self.send_json({"name": APP_NAME, "version": VERSION, "auth": bool(self.password),
                                   "ok": self.authed(), "scanning": self.lib.scanning,
                                   "musicOk": bool(self.lib.data.get("folders", {}).get("music")) and not self.lib.data.get("folders", {}).get("denied")})
        if not self.authed():
            return self.send_json({"error": "Passwort nötig"}, 401)
        if path == "/api/tempo":
            return self.send_json(tempo_facts(self.lib, self.client_address[0].replace("::ffff:", "")))
        if path == "/api/tempo/data":
            return self.send_bytes(os.urandom(1500000), "application/octet-stream", cache="no-store")
        if path in self.ADMIN_GET and not self.may_manage():
            return self.no_admin()
        if path == "/api/library":
            with self.lib.lock:
                d = dict(self.lib.data)
            d["scanning"] = self.lib.scanning
            d["fetching"] = ONLINE.pending
            d["analysis"] = ANALYZER.status()
            feats, keys = ANALYZER.features, self.lib.keys
            live = {k: d[k] for k in ("scanning", "fetching", "analysis", "scannedAt") if k in d}
            slim = "f=2" in urllib.parse.urlparse(self.path).query.split("&")
            # Fertige Antwort merken: bei vielen Titeln dauert das Zusammenbauen und Packen sonst jedes Mal
            state = (d["music"], keys, Handler.lib_rev, len(feats), json.dumps([d.get("folders"), d.get("names"), len(d.get("hiddenTracks") or [])]), None if slim else json.dumps(live))
            head = [("X-Domik-Live", json.dumps(live))]
            last = Handler.lib_cache.get(slim)
            if last and last[0][0] is state[0] and last[0][1] is keys and last[0][2:] == state[2:]:
                return self.send_packed(last[1], "application/json; charset=utf-8", last[2], head)
            if slim:
                d = slim_library({k: v for k, v in d.items() if k not in live}, feats, keys)
            else:
                d["music"] = dict(d["music"])
                d["music"]["tracks"] = [dict(t, f=feats.get(keys.get(t["id"], ""))) for t in d["music"]["tracks"]]
            body = json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ready = {"tag": '"%s"' % hashlib.sha1(body).hexdigest()[:20], "gz": gzip.compress(body, 6)}
            Handler.lib_cache[slim] = (state, body, ready)
            return self.send_packed(body, "application/json; charset=utf-8", ready, head)
        if path == "/api/settings":
            lib = self.lib
            return self.send_json({"root": lib.root, "online": ONLINE.enabled, "analysis": ANALYZER.enabled, "write": WRITER.status(lib), "folders": {
                k: [{"path": r, "name": os.path.basename(r.rstrip("/")) or r, "ok": os.path.isdir(lib.resolve(r))}
                    for r in v] for k, v in lib.folders.items()}})
        if path == "/api/user":
            return self.send_json(USER.view(self.profile()))
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        m = re.match(r"^/api/profile/photo/([0-9a-f]{24})$", path)
        if m:
            try:
                with open(USER.photo_path(m.group(1)), "rb") as fh:
                    return self.send_bytes(fh.read(), "image/jpeg", cache="private, max-age=31536000, immutable")
            except OSError:
                return self.not_found()
        if path == "/api/klang":
            return self.send_packed(json.dumps(PROFILES.view(self.lib)).encode("utf-8"), "application/json; charset=utf-8")
        m = re.match(r"^/api/spectrum/([0-9a-f]+)$", path)
        if m:
            with self.lib.lock:
                key, fp = self.lib.keys.get(m.group(1)), self.lib.files.get(m.group(1))
            try:
                data = SPECTRUM.get(key, fp) if key and fp else None
            except Exception as e:
                log("Equalizer-Daten fehlgeschlagen:", e)
                data = None
            return self.send_bytes(data, "application/octet-stream") if data else self.not_found()
        m = re.match(r"^/api/lyrics/([0-9a-f]+)$", path)
        if m:
            with self.lib.lock:
                t = next((x for x in self.lib.data["music"]["tracks"] if x["id"] == m.group(1)), None)
            if not t:
                return self.not_found()
            try:
                dur = float((q.get("d") or ["0"])[0])
            except ValueError:
                dur = 0
            return self.send_json(LYRICS.get(t, t.get("album"), dur))
        if path == "/api/review":
            try:
                year = int((q.get("year") or [time.strftime("%Y")])[0])
            except ValueError:
                year = int(time.strftime("%Y"))
            return self.send_json(USER.review(self.profile(), year, self.lib))
        if path == "/api/mac":
            return self.send_json(MAC.status())
        if path == "/api/enrich":
            return self.send_json(ENRICH.view(self.lib))
        if path == "/api/remote":
            return self.send_json(remote_status(Handler.port))
        if path == "/api/alarm":
            return self.send_json(dict(ALARM.cfg, available=MAC.available))
        if path == "/api/browse":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            rel = (q.get("path") or [""])[0].strip("/")
            base = os.path.normpath(os.path.join(self.lib.root, rel))
            if not (base == self.lib.root or base.startswith(self.lib.root.rstrip(os.sep) + os.sep)) or not os.path.isdir(base):
                return self.send_json({"error": "Ordner nicht gefunden"}, 404)
            try:
                dirs = sorted((d for d in os.listdir(base) if not d.startswith(".") and os.path.isdir(os.path.join(base, d))), key=str.lower)
            except OSError as e:
                # Nicht still leer zurückgeben: sonst sieht man nur ein leeres Auswahlfenster ohne Ursache
                return self.send_json({"error": "Ordner nicht lesbar (%s). Bitte Festplattenvollzugriff für Domik prüfen." % (e.strerror or "Zugriff verweigert")}, 403)
            return self.send_json({"path": "" if base == self.lib.root else os.path.relpath(base, self.lib.root), "dirs": dirs})
        m = re.match(r"^/api/(file|cover)/([0-9a-f]+)$", path)
        if m:
            kind, ident = m.groups()
            return getattr(self, "serve_" + kind)(ident)
        return self.not_found()

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        # Anfrage-Inhalt immer vollständig lesen – sonst stört der Rest die nächste Anfrage (keep-alive)
        n = int(self.headers.get("Content-Length") or 0)
        if n > 16_000_000:
            self.close_connection = True
            return self.send_json({"error": "Zu groß"}, 413)
        self._raw = self.rfile.read(n) if n > 0 else b""
        if path == "/api/login":
            body = self.read_body()
            if self.password and secrets.compare_digest(str(body.get("password", "")), self.password):
                tok = secrets.token_urlsafe(24)
                Handler.tokens.add(tok)
                try:
                    with open(os.path.join(DATA_DIR, "anmeldungen.json"), "w") as fh:
                        json.dump(sorted(Handler.tokens), fh)
                except OSError:
                    pass
                self.send_response(200)
                self.send_header("Set-Cookie", "hf_token=%s; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax" % tok)
                self.send_header("Content-Length", "2")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")
                return
            return self.send_json({"error": "Falsches Passwort"}, 403)
        if not self.authed():
            return self.send_json({"error": "Passwort nötig"}, 401)
        if (path in self.ADMIN_POST or path.startswith("/api/enrich")) and not self.may_manage(path):
            return self.no_admin()
        m = re.match(r"^/api/user/(fav|dislike|played|resume|mood|create|update|add|delete)$", path)
        if m:
            res = USER.handle(m.group(1), self.read_body(), self.profile())
            return self.send_json(res) if res is not None else self.not_found()
        if path == "/api/diag":
            log("App:", re.sub(r"[^\w .,:;()/–-]", "", str(self.read_body().get("what") or ""))[:120])
            return self.send_json({"ok": True})
        if path == "/api/admin/claim":
            return self.send_json(USER.claim_admin(urllib.parse.unquote(self.headers.get("X-Domik-Profil") or ""),
                                                   self.headers.get("X-Domik-Token") or "", self.read_body().get("code")))
        if path.startswith("/api/trash"):                 # Löschen: ausschließlich für den Admin
            if not self.is_admin():
                return self.no_admin()
            b = self.read_body()
            ids = [str(x) for x in (b.get("ids") or [])]
            if path == "/api/trash/info":
                return self.send_json(TRASH.info(self.lib, ids))
            if path == "/api/trash/delete":
                return self.send_json(TRASH.delete(self.lib, [x for x in (b.get("pairs") or []) if isinstance(x, dict)]))
            if path == "/api/trash/restore":
                return self.send_json(TRASH.restore(self.lib, ids))
            if path == "/api/trash/purge":
                return self.send_json(TRASH.purge(ids))
            return self.send_json(TRASH.view())
        m = re.match(r"^/api/profile/(update|delete)$", path)
        if m and USER.has_admin() and not self.is_admin() and self.read_body().get("id") != urllib.parse.unquote(self.headers.get("X-Domik-Profil") or ""):
            return self.no_admin()                        # fremde Profile ändern oder löschen
        if path == "/api/profile/unlock":
            return self.send_json(USER.unlock(self.read_body(), self.client_address[0]))
        m = re.match(r"^/api/profile/(create|update|delete)$", path)
        if m:
            res = USER.profile_op(m.group(1), self.read_body(), self.headers.get("X-Domik-Token") or "")
            return self.send_json(res) if res is not None else self.not_found()
        if path == "/api/override":
            b = self.read_body()
            USER.set_override(str(b.get("id", "")), b.get("fields"))
            threading.Thread(target=self.lib.scan, daemon=True).start()
            return self.send_json({"ok": True})
        if path == "/api/dupok":
            b = self.read_body()
            return self.send_json({"ok": True, "map": USER.dup_ok(b.get("groups") or [], bool(b.get("on")))})
        if path == "/api/hide":
            b = self.read_body()
            pairs = [x for x in (b.get("pairs") or []) if isinstance(x, dict)]
            ids = [str(x) for x in (b.get("ids") or [])] + [str(x.get("id")) for x in pairs]
            with self.lib.lock:
                ids = [i for i in ids if i in self.lib.files]
            USER.set_hidden(ids, bool(b.get("on")))
            if b.get("on"):                   # Duplikate: Herzen und Playlists wandern zum Titel, der bleibt
                swap = [(str(x["id"]), str(x["keep"])) for x in pairs if x.get("keep") in self.lib.files and x.get("id") != x.get("keep")]
                if swap:
                    USER.replace_tracks(swap)
                self.lib.hide(ids)
            else:
                self.lib.unhide(ids)
            return self.send_json({"ok": True, "done": ids})
        if path in ("/api/cover-upload", "/api/cover-reset"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            aid = (q.get("album") or [""])[0]
            if not re.match(r"^[0-9a-f]{6,20}$", aid):
                return self.not_found()
            own = os.path.join(DATA_DIR, "eigene-cover")
            os.makedirs(own, exist_ok=True)
            dst = os.path.join(own, aid + ".jpg")
            if path == "/api/cover-reset":
                if os.path.exists(dst):
                    os.remove(dst)
            else:
                img = self._raw
                if not img or len(img) > 15_000_000:
                    return self.send_json({"error": "Bild zu groß"}, 413)
                small = make_small_cover(img, "eigen-" + secrets.token_hex(4), 1000)
                with open(dst, "wb") as fh:
                    fh.write(small or img)
            threading.Thread(target=self.lib.scan, daemon=True).start()
            return self.send_json({"ok": True})
        if path == "/api/mac":
            return self.send_json(MAC.command(self.read_body()))
        if path == "/api/remote/https":
            return self.send_json(enable_https(Handler.port))
        if path == "/api/remote/password":
            pw = str(self.read_body().get("password") or "").strip()
            pwfile = os.path.join(DATA_DIR, "passwort.txt")
            if pw:
                with open(pwfile, "w", encoding="utf-8") as fh:
                    fh.write(pw)
                os.chmod(pwfile, 0o600)
                Handler.password = pw
                tok = secrets.token_urlsafe(24)           # dieses Gerät bleibt angemeldet
                Handler.tokens = {tok}
                try:
                    with open(os.path.join(DATA_DIR, "anmeldungen.json"), "w") as fh:
                        json.dump([tok], fh)
                except OSError:
                    pass
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Set-Cookie", "hf_token=%s; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax" % tok)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if os.path.exists(pwfile):
                os.remove(pwfile)
            Handler.password = None
            return self.send_json({"ok": True})
        if path == "/api/enrich/start":
            ENRICH.start(self.lib, bool(self.read_body().get("redo")))
            return self.send_json({"ok": True})
        if path == "/api/enrich/apply":
            b = self.read_body()
            return self.send_json(ENRICH.apply(self.lib, [str(x) for x in b.get("tracks") or []], [str(x) for x in b.get("covers") or []]))
        if path == "/api/enrich/ignore":
            ENRICH.ignore([str(x) for x in self.read_body().get("ids") or []])
            return self.send_json({"ok": True})
        if path == "/api/alarm":
            b = self.read_body()
            if b.get("test"):
                threading.Thread(target=ALARM.fire, daemon=True).start()
                return self.send_json({"ok": True})
            return self.send_json(dict(ALARM.set(b), available=MAC.available))
        if path == "/api/analysis/restart":
            threading.Thread(target=ANALYZER.restart, daemon=True).start()
            return self.send_json({"ok": True})
        if path == "/api/covers/retry":
            threading.Thread(target=ONLINE.retry, daemon=True).start()
            return self.send_json({"ok": True})
        if path == "/api/settings":
            body = self.read_body()
            if "online" in body:
                ONLINE.set_enabled(body["online"])
            if "analysis" in body:
                ANALYZER.set_enabled(body["analysis"])
            if "write" in body:
                WRITER.set_enabled(body["write"])
            if "folders" not in body:
                return self.send_json({"ok": True})
            b = body.get("folders") or {}
            new = {}
            for k in ("music",):
                lst = []
                for r in b.get(k, []):
                    r = os.path.expanduser(str(r).strip())
                    if not os.path.isabs(r):
                        r = r.strip("/")
                        ok = bool(r) and os.path.isdir(self.lib.resolve(r))
                    else:
                        # Absoluter Pfad (eingetippt, z. B. ~/Library/Mobile Documents/…): direkt prüfen
                        r = os.path.normpath(r)
                        ok = os.path.isdir(r)
                    if r and r not in lst and ok:
                        lst.append(r)
                new[k] = lst
            self.lib.folders = new
            save_folders(new)
            threading.Thread(target=self.lib.scan, daemon=True).start()
            return self.send_json({"ok": True})
        if path == "/api/rescan":
            threading.Thread(target=self.lib.scan, daemon=True).start()
            return self.send_json({"ok": True})
        m = re.match(r"^/api/download/([0-9a-f]+)$", path)
        if m:
            p = self.lib.files.get(m.group(1))
            if not p:
                return self.not_found()
            ok = False
            if shutil.which("brctl"):
                try:
                    subprocess.Popen(["brctl", "download", p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    ok = True
                except Exception:
                    pass
            return self.send_json({"ok": ok})
        return self.not_found()

    def serve_static(self, name):
        name = os.path.normpath(name).lstrip("/\\")
        if name.startswith(".."):
            return self.not_found()
        full = os.path.join(WEB_DIR, name)
        if not os.path.isfile(full):
            return self.not_found()
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/manifest+json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            data = fh.read()
        if ctype.startswith("text/html"):
            return self.send_packed(data, ctype)
        self.send_bytes(data, ctype, cache="no-cache")

    def _cover_source(self, aid):
        """Liefert (mime, bytes, schluessel) des Original-Covers."""
        src = self.lib.covers.get(aid)
        if not src:
            return None
        kind, p = src
        try:
            st = os.stat(p)
            key = short_id("%s|%d|%d" % (p, st.st_size, int(st.st_mtime)))
            if kind == "file":
                with open(p, "rb") as fh:
                    return mimetypes.guess_type(p)[0] or "image/jpeg", fh.read(), key
            tags = read_tags(p, want_cover=True)
            if "_pic" not in tags:
                return None
            mime, img = tags["_pic"]
            return mime, img, key
        except OSError:
            return None

    def serve_cover(self, aid):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            size = int((q.get("s") or ["0"])[0])
        except ValueError:
            size = 0
        size = min((x for x in (160, 320, 640) if x >= size), default=0) if size else 0
        ck = (aid, size)
        if ck in Handler.cover_cache:
            mime, img = Handler.cover_cache[ck]
            return self.send_bytes(img, mime, cache="public, max-age=604800")
        res = self._cover_source(aid)
        if not res:
            return self.not_found()
        mime, img, key = res
        if size:
            small = make_small_cover(img, key, size)
            if small:
                mime, img = "image/jpeg", small
        if len(Handler.cover_cache) > 600:
            Handler.cover_cache.clear()
        Handler.cover_cache[ck] = (mime, img)
        self.send_bytes(img, mime, cache="public, max-age=604800")

    def serve_file(self, ident):
        p = self.lib.files.get(ident)
        if not p:
            return self.not_found()
        if not os.path.exists(p):
            # alter iCloud-Platzhalter: Download anstoßen
            if shutil.which("brctl"):
                subprocess.Popen(["brctl", "download", p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.send_response(503)
            self.send_header("Retry-After", "5")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if WRITER:
            WRITER.served[ident] = time.time()
        size = os.path.getsize(p)
        ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                if start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-cache")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(p, "rb") as fh:
                fh.seek(start)
                left = length
                while left > 0:
                    chunk = fh.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


# ---------------------------------------------------------------------------
# Zugang von unterwegs (Tailscale)
# ---------------------------------------------------------------------------

def find_tailscale():
    p = os.environ.get("DOMIK_TAILSCALE")          # nur zum Testen
    if p:
        return p
    for cand in (shutil.which("tailscale"), "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                 "/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale"):
        if cand and os.path.exists(cand):
            return cand
    return None


def tempo_facts(lib, client):
    """Fakten vom Mac für den Tempo-Check: Weg zum Gerät, Festplatte, Auslastung."""
    out = {"version": VERSION, "tracks": len(lib.data["music"]["tracks"]), "scanning": lib.scanning,
           "scanSecs": getattr(lib, "scan_secs", None), "analysis": ANALYZER.status()["pending"] if ANALYZER.lib else 0,
           "covers": ONLINE.pending, "way": "lan", "relay": "", "place": "mac"}
    try:
        out["load"] = round(os.getloadavg()[0] / (os.cpu_count() or 1), 2)
    except OSError:
        pass
    if client.startswith("100."):
        out["way"] = "tailscale"
        ts = find_tailscale()
        try:
            st = json.loads(subprocess.run([ts, "status", "--json"], capture_output=True, text=True, timeout=6).stdout or "{}")
            for p in (st.get("Peer") or {}).values():
                if client in (p.get("TailscaleIPs") or []):
                    out["way"] = "direkt" if p.get("CurAddr") else "umweg"
                    out["relay"] = re.sub(r"[^a-z0-9]", "", str(p.get("Relay") or ""))[:8]
        except Exception:
            pass
    with lib.lock:
        paths = list(lib.files.values())
    if paths:
        real = os.path.realpath(paths[0])
        out["place"] = "icloud" if real.startswith(ICLOUD_DIR) else "extern" if real.startswith("/Volumes/") else "mac"
        ms = []
        for p in [secrets.choice(paths) for _ in range(5)]:
            t = time.time()
            try:
                with open(p, "rb") as fh:
                    fh.read(262144)
                ms.append(int((time.time() - t) * 1000))
            except OSError:
                pass
        out["disk"], out["diskMax"] = (sorted(ms)[len(ms) // 2], max(ms)) if ms else (None, None)
    return out


def remote_status(port):
    ts = find_tailscale()
    out = {"installed": bool(ts), "running": False, "name": "", "dns": "", "ip": "", "https": False, "httpsUrl": "",
           "tsUrl": "", "lanUrls": ["http://%s:%d" % (a, port) for a in local_addresses()],
           "password": bool(Handler.password)}
    if not ts:
        return out
    try:
        r = subprocess.run([ts, "status", "--json"], capture_output=True, text=True, timeout=8)
        st = json.loads(r.stdout or "{}")
        me = st.get("Self") or {}
        out["running"] = st.get("BackendState") == "Running"
        out["name"] = me.get("HostName", "")
        out["dns"] = (me.get("DNSName") or "").rstrip(".")
        ips = [i for i in (me.get("TailscaleIPs") or []) if "." in i]
        out["ip"] = ips[0] if ips else ""
        host = out["dns"].split(".")[0] if out["dns"] else out["name"]
        if host:
            out["tsUrl"] = "http://%s:%d" % (host, port)
    except Exception:
        return out
    try:
        r = subprocess.run([ts, "serve", "status", "--json"], capture_output=True, text=True, timeout=8)
        sv = json.loads(r.stdout or "{}")
        for hp, cfg in (sv.get("Web") or {}).items():
            for h in (cfg.get("Handlers") or {}).values():
                if (":%d" % port) in str(h.get("Proxy", "")):
                    out["https"] = True
                    out["httpsUrl"] = "https://" + hp.replace(":443", "")
    except Exception:
        pass
    return out


def enable_https(port):
    ts = find_tailscale()
    if not ts:
        return {"ok": False, "msg": "Tailscale ist auf dem Mac nicht installiert."}
    try:
        r = subprocess.run([ts, "serve", "--bg", str(port)], capture_output=True, text=True, timeout=40)
    except subprocess.TimeoutExpired:
        return {"ok": False, "msg": "Tailscale wartet auf eine Freigabe. Öffne die Tailscale-Verwaltung im Browser und erlaube HTTPS, dann nochmal tippen."}
    txt = (r.stdout + "\n" + r.stderr).strip()
    link = re.search(r"https://login\.tailscale\.com/\S+", txt)
    if r.returncode != 0:
        return {"ok": False, "msg": "HTTPS muss in deinem Tailscale-Konto einmal erlaubt werden." if link else (txt[:300] or "Unbekannter Fehler"),
                "link": link.group(0) if link else ""}
    return {"ok": True}


def local_addresses():
    addrs = []
    if sys.platform == "darwin":
        try:
            name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True,
                                  text=True, timeout=3).stdout.strip()
            if name:
                addrs.append(name + ".local")
        except Exception:
            pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        addrs.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    return addrs


def main():
    ap = argparse.ArgumentParser(description="Domik – privater Musik-Streamingdienst")
    ap.add_argument("--ordner", default="~/Domik-Musik", help="Hauptordner (Standard: ~/Domik-Musik, ein ungeschützter Ordner)")
    ap.add_argument("--musik", default=".", help="Unterordner im Hauptordner (Standard: der Hauptordner selbst)")
    ap.add_argument("--port", type=int, default=8642)
    ap.add_argument("--admin-neu", action="store_true", help="Admin-Rechte zurücksetzen (PIN vergessen)")
    ap.add_argument("--passwort", default=os.environ.get("DOMIK_PASSWORT"),
                    help="Optionales Passwort (empfohlen für Zugriff von unterwegs)")
    args = ap.parse_args()

    os.makedirs(DATA_DIR, exist_ok=True)
    root = os.path.expanduser(args.ordner)
    os.makedirs(root, exist_ok=True)
    if not os.path.isdir(root):
        print("\n  Ordner nicht gefunden:", root)
        print("  Ist iCloud Drive auf diesem Mac eingeschaltet?\n")
        sys.exit(1)

    global ONLINE, USER, ANALYZER, PROFILES, WRITER, TRASH, LYRICS, MAC, ALARM, ENRICH
    ONLINE = OnlineCovers()
    ANALYZER = Analyzer()
    PROFILES = SoundProfiles()
    LYRICS = Lyrics()
    ENRICH = Enricher()
    MAC = MacPlayer()
    ALARM = Alarm(MAC)
    USER = UserData()
    if args.admin_neu:
        for prof in USER.data["profiles"]:
            prof.pop("admin", None)
        USER.save()
    folders = load_folders({"music": [args.musik]})
    lib = Library(root, folders)
    Handler.lib = lib
    MAC.lib = lib
    WRITER = TagWriter()
    TRASH = Trash()
    CoverWarmer()
    pwfile = os.path.join(DATA_DIR, "passwort.txt")
    if not args.passwort and os.path.exists(pwfile):
        with open(pwfile, encoding="utf-8") as fh:
            args.passwort = fh.read().strip() or None
    Handler.password = args.passwort or None
    try:
        with open(os.path.join(DATA_DIR, "anmeldungen.json")) as fh:
            Handler.tokens = set(json.load(fh))
    except Exception:
        Handler.tokens = set()

    print("\n  ♫  %s %s" % (APP_NAME, VERSION))
    print("  Ordner:", root)
    for key, label in (("music", "Musik"),):
        for r in folders[key]:
            p = lib.resolve(r)
            print("   %-7s %s %s" % (label, "✓" if os.path.isdir(p) else "✗ fehlt:", p))
    print("  Passwort:", "an" if Handler.password else "aus")
    print("  Cover aus dem Internet:", "an" if ONLINE.enabled else "aus")
    n = len(lib.data["music"]["tracks"])
    print("  Musik: %s" % ("%d Titel vom letzten Mal, neue werden gleich gesucht" % n if n else "wird zum ersten Mal eingelesen …"))

    Handler.port = args.port
    ThreadingHTTPServer.request_queue_size = 64      # viele Cover auf einmal: keine Anfrage abweisen
    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    server.daemon_threads = True
    print("\n  Öffne auf iPhone, Mac oder PC (gleiches WLAN):")
    for a in local_addresses():
        print("    http://%s:%d" % (a, args.port))
    if not USER.has_admin():
        print("\n  Admin-Code: %s  (in Domik unter Einstellungen → Admin eingeben)" % USER.new_admin_code())
    print("\n  Beenden mit ctrl + C\n")

    def rescan_loop():
        while True:
            time.sleep(15 * 60)
            lib.scan()
    threading.Thread(target=lib.scan, daemon=True).start()
    threading.Thread(target=rescan_loop, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Domik beendet.")


if __name__ == "__main__":
    main()
