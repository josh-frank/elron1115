#!/usr/bin/env python3
"""serve.py: cli/curses-meter.py, but it /streams instead of drawing. Data + recording; the UI is index.html.

    python3 serve.py                   # serves on :8008, sessions go to sessions/ next to serve.py
    python3 serve.py --sps 16          # quieter ADC; frame rate drops to 14.4 to match
    python3 serve.py --hz 10           # fewer frames a second (notes on both flags: read.py)
                                       # (the ADS1115 / I2C side lives in read.py)
    curl -N http://raspberrypi.local:8008/stream

GET  /              the GUI (index.html next to this script), same origin as /stream
GET  /vintage/      index of the vintage GUIs: every .html in the vintage/ directory next to
                    this script (mkv.html, mkvii.html, hm4.html, ...), likewise same origin
GET  /vintage/X     any file inside vintage/ (pages, fonts, images), read on every request
GET  /mkv           shortcut for /vintage/mkv.html; likewise /mkvii, /hm4, and any other
                    vintage/NAME.html as /NAME
POST /games/save    write one game's .srt to <outdir> from the last hour of readings
GET  /editor        the session editor (editor.html next to this script)
GET  /tuner         the profile tuner (tuner.html next to this script)
GET  /sessions      JSON list of the saved sessions in <outdir> (finished .srt / .srt.gz / .srt.xz)
GET  /sessions/X    one saved session, streamed as bytes (an .xz is decompressed on the way out).
                    The browser never writes to <outdir>; only the recorder does.
                    These routes send no CORS headers and refuse a public-name Host header.
DELETE /sessions/X  permanently delete one saved session. Same-origin only. A recording in
                    progress (.raw.csv) can't be deleted: stop it first.
GET  /stream        Server-Sent Events. Default events are samples:
                        {"t": secs since start, "v": volts, "g": uS or null, "s": phasic state,
                         "ts": tonic state, "tr": trend in %/min or null,
                         "td": trend direction 1 / -1 / 0}
                    (g is null when out of range / no contact). New clients get the
                    last 60 s replayed first, then live frames.
                    A second event type, "rec", reports recording state:
                        {"on": true, "since": t}  or  {"on": false, "saved": "x.srt", "cues": n}
                    It is sent on connect and whenever recording starts or stops.
                    A third, "state", reports the detector's state whenever it changes
                    (and once on connect):  {"state": "CANS_OFF"|"IDLE"|"ARM"|"PHASIC_READ", "t": secs}
                    A fourth, "ev", carries each finished detector Event (see
                    elron1115.Event.as_dict) when its READ closes. The last 60 s of them are
                    replayed on connect. Events are never written to recordings.
                    The sample frames are unchanged; clients that don't listen for
                    "state" or "ev" never notice them.
POST /record/start  start recording to <outdir>/<timestamp>.srt   (idempotent)
POST /record/stop   stop and write the .srt                       (idempotent)
GET  /profiles      JSON {"profiles": [names], "active": name | null, "label": str,
                    "gain": number (the display gain in effect)}: every
                    NAME.elron1115.toml in profiles/ next to this script, and the one in effect
POST /profile       {"name": "cans"}: check profiles/cans.elron1115.toml loads, save any recording,
                    then restart this process (same PID) with --profile cans. The page's stream
                    drops and reconnects by itself. Same-origin only: no CORS headers, a
                    public-name Host or a foreign Origin header is refused.
POST /shutdown      save any recording, then power the machine off so it can be unplugged.
                    Needs the sudoers rule install.sh adds. Same-origin only, like /profile.

The .srt matches cli/curses-meter.py's: one cue per sample, text = uS (4 decimals) or OPEN for
no contact. Cue 0, at a negative timestamp, holds the detector params in effect
(TOML in the cue text; see elron1115.srt_header) so a session can be reproduced.
With --compress gz (or xz) the finished session is written as x.srt.gz (x.srt.xz) instead; read
one with zless / zcat / xzcat, or gunzip -k it before handing it to a video player. Recording
itself is unaffected: samples always stream to the plain .raw.csv first.
Pick a param profile with --profile (profiles/default.elron1115.toml if present); --set
NAME=VALUE overrides single params on top.
Samples stream to a .raw.csv first, synced to disk about once a second, so a power
cut should lose only the last moments. Any leftover .raw.csv is converted to .srt
the next time this starts. A disk error ends the recording, not the live stream.
"""
import argparse
import stream_audio
import gzip
import html
import io
import ipaddress
import json
import lzma
import mimetypes
import os
import queue
import shutil
import re
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import read

from elron1115 import (PROFILE_NAME_RE, Detector, Params, add_profile_args, list_profiles,
                       load_params, params_from_args, profile_label, profile_name,
                       read_active_profile, srt_header, write_active_profile)

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="0.0.0.0", help="bind address (default all interfaces)")
ap.add_argument("--port", type=int, default=8008)
read.add_args(ap)                                      # --bus, --addr, --sps, --hz (see read.py)
ap.add_argument("--outdir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions"),
                help="where recorded .srt sessions go (default: sessions/ next to serve.py)")
ap.add_argument("--origin", default="*",
                help="Access-Control-Allow-Origin value; set to your page's origin to "
                     "stop other web pages from reading the stream or starting recordings")
ap.add_argument("--no-record", action="store_true",
                help="don't start recording automatically at launch (default: record from startup)")
ap.add_argument("--compress", choices=("none", "gz", "xz"), default="none",
                help="compress finished sessions: gz (gzip, ~22%% of original size) or xz (~11%%, "
                     "slower, still trivial for a session); default none = plain, readable .srt")
add_profile_args(ap)
args = ap.parse_args()
if args.profile is None:                               # no flag: --profile > profiles/.active > default
    saved = read_active_profile()                      # the last profile picked in the GUI
    if saved:
        try:
            load_params(saved, args.sets)
            args.profile = saved
        except (ValueError, OSError) as e:             # broken since it was saved: fall back, don't crash-loop
            print(f"ignoring saved profile {saved!r}: {e}")
try:
    params = params_from_args(args)                    # defaults < profile TOML < --set
except (ValueError, FileNotFoundError) as e:
    ap.error(str(e))
read.resolve_rates(args, params)                     # flags beat the profile
PROFILE = profile_label(args.profile)
ACTIVE_PROFILE = profile_name(args.profile)            # short name if it lives in profiles/, else None

CERT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "certs")
GUI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
EDITOR_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "editor.html")
TUNER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tuner.html")
VINTAGE_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "vintage"))
GAMES_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "games"))
T0 = time.monotonic()


def now():
    """Stream time: seconds since this process started."""
    return time.monotonic() - T0


# ---- session recording ------------------------------------------------------
OPEN = "OPEN"              # cue text for out of range / no contact
PARAMS_TAG = "#params "    # first line of a .raw.csv: the params in effect, as JSON


def header_from_raw(js):
    """JSON from a raw log's #params line -> SRT header cue ('' if unreadable)."""
    try:
        d = json.loads(js)
        return srt_header(Params(**d["params"]), label=d["profile"])
    except (ValueError, TypeError, KeyError):
        return ""


def srt_time(ms):
    h, ms = divmod(int(ms), 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def sync_dir(path):
    """Make file creations and renames in this directory durable."""
    fd = os.open(path or ".", os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


SRT_SUFFIXES = {"none": ".srt", "gz": ".srt.gz", "xz": ".srt.xz"}


def text_writer(raw):
    """Binary file `raw` -> text writer that compresses per --compress. For gz/xz, closing the
    writer finishes the stream but leaves `raw` open, so the caller can still fsync it."""
    if args.compress == "gz":                  # filename="" keeps the .tmp name out of the header
        z = gzip.GzipFile(filename="", fileobj=raw, mode="wb", compresslevel=9, mtime=0)
    elif args.compress == "xz":
        z = lzma.LZMAFile(raw, mode="wb")
    else:
        z = raw
    return io.TextIOWrapper(z, encoding="utf-8", newline="\n")


def raw_to_srt(raw_path, end_ms=None):
    """'ms,value' raw log -> .srt. Each cue lasts until the next sample; the last
    lasts until end_ms (or one sample period). -> (srt path or None, cue count)."""
    rows, header = [], ""
    with open(raw_path, errors="replace") as f:     # a power cut can leave garbage
        for line in f:
            if not line.endswith("\n"):                # torn last line
                continue
            if line.startswith(PARAMS_TAG):
                header = header_from_raw(line[len(PARAMS_TAG):])
                continue
            ms, comma, val = line.rstrip("\n").partition(",")
            if comma and ms.isdecimal():
                rows.append((int(ms), val or OPEN))
    if not rows:
        return None, 0
    srt_path = raw_path[: -len(".raw.csv")] + SRT_SUFFIXES[args.compress]
    tick = round(1000 / args.hz)
    tmp = srt_path + ".tmp"
    with open(tmp, "wb") as f:
        out = text_writer(f)
        out.write(header)                              # cue 0: params, before t=0
        for i, (ms, val) in enumerate(rows):
            end = rows[i + 1][0] if i + 1 < len(rows) else (end_ms or ms + tick)
            end = max(end, ms + 1)
            out.write(f"{i + 1}\n{srt_time(ms)} --> {srt_time(end)}\n{val}\n\n")
        out.flush()
        if args.compress != "none":
            out.close()                                # writes the gz/xz trailer; f stays open
        f.flush()
        os.fsync(f.fileno())                           # fsync the file itself, not the wrapper
    os.replace(tmp, srt_path)                          # whole .srt or none
    sync_dir(os.path.dirname(srt_path))                # before anyone deletes the raw log
    return srt_path, len(rows)


class Recorder:
    def __init__(self, outdir):
        self.outdir = outdir
        self.lock = threading.Lock()
        self.active = False
        self.f = None
        self.t0 = 0.0
        threading.Thread(target=self._syncer, daemon=True).start()

    def _syncer(self):
        """fsync off the reader thread: a slow SD card must not stall sampling."""
        while True:
            time.sleep(1)
            fd = None
            try:
                with self.lock:
                    if self.active:
                        self.f.flush()
                        fd = os.dup(self.f.fileno())
                if fd is not None:
                    os.fsync(fd)
            except OSError as e:
                print(f"recording sync failed: {e}")
                self.fail(e)
            finally:
                if fd is not None:
                    os.close(fd)

    def fail(self, e):
        """Give up on the current recording, leaving its raw log for recovery."""
        with self.lock:
            if not self.active:
                return
            self.active = False
            try:
                self.f.close()
            except OSError:
                pass
        announce({"on": False, "error": str(e)})

    def recover(self):
        """Convert orphaned raw logs from a crash; -> list of recovered .srt paths."""
        done = []
        if os.path.isdir(self.outdir):
            for name in sorted(os.listdir(self.outdir)):
                if name.endswith(".raw.csv"):
                    raw = os.path.join(self.outdir, name)
                    try:
                        path, _ = raw_to_srt(raw)
                        os.remove(raw)
                    except OSError as e:               # keep it; try again next start
                        print(f"could not recover {raw}: {e}")
                        continue
                    if path:
                        done.append(path)
        return done

    def state(self):
        return {"on": True, "since": round(self.t0, 3)} if self.active else {"on": False}

    def start(self):
        """-> True if recording began, False if it already was."""
        with self.lock:
            if self.active:
                return False
            os.makedirs(self.outdir, exist_ok=True)
            base = os.path.join(self.outdir, datetime.now().strftime("%Y%m%d_%H%M%S"))
            stem, n = base, 1
            while any(os.path.exists(stem + x) for x in (*SRT_SUFFIXES.values(), ".raw.csv")):
                n += 1
                stem = f"{base}_{n}"
            self.raw_path = stem + ".raw.csv"
            self.f = open(self.raw_path, "w")
            self.f.write(PARAMS_TAG + json.dumps({"profile": PROFILE, "params": asdict(params)},
                                                 separators=(",", ":")) + "\n")
            self.f.flush()                             # so a crash right now still keeps it
            os.fsync(self.f.fileno())
            sync_dir(self.outdir)
            self.t0 = now()
            self.active = True
            return True

    def add(self, t, g):
        """Called for every sample frame; a no-op unless recording."""
        if not self.active:
            return
        with self.lock:
            if not self.active:
                return
            val = "" if g is None else f"{g:.4f}"
            try:
                self.f.write(f"{round((t - self.t0) * 1000)},{val}\n")
                return
            except OSError as e:
                error = e
        print(f"recording write failed: {error}")
        self.fail(error)

    def stop(self):
        """-> None if not recording, else (srt path or None, cue count)."""
        with self.lock:
            if not self.active:
                return None
            self.active = False
            end_ms = round((now() - self.t0) * 1000)
            self.f.close()
            path, n = raw_to_srt(self.raw_path, end_ms)
            os.remove(self.raw_path)
            return path, n


rec = Recorder(args.outdir)

det = Detector(params)                                 # fed from publish(), i.e. the reader thread only
cur = {"state": None, "t": 0.0}                        # last state we announced
events = deque(maxlen=50)                              # (t_end, encoded "ev" msg) for late joiners

# ---- fan-out to clients -------------------------------------------------------
HISTORY_S = 60
history = deque(maxlen=int(args.hz * HISTORY_S) + 1)   # encoded SSE frames
clients = set()                                        # one small queue per connection
samples = deque(maxlen=int(args.hz * 3600) + 1)        # (t, g), last hour: what games save from
lock = threading.Lock()


def send_all(msg):
    """Queue msg for every client. Caller holds lock."""
    for q in clients:
        try:
            q.put_nowait(msg)
        except queue.Full:                             # slow client: drop its oldest frame
            try:
                q.get_nowait()
                q.put_nowait(msg)
            except (queue.Empty, queue.Full):
                pass


def named_msg(name, payload):
    return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n".encode()


def rec_msg(state):
    return named_msg("rec", state)


def state_msg(state, t):
    return named_msg("state", {"state": state, "t": round(t, 3)})


def publish(frame):
    rec.add(frame["t"], frame["g"])
    ev = None
    try:
        ev = det.feed(frame["t"], frame["g"])          # a finished Event, or None
    except Exception as e:                             # a detector bug must never stop the data
        print(f"detector error: {e!r}; resetting it")
        det.reset()
    frame["s"] = det.state                             # rides along, so the 60 s replay carries it too
    frame["ts"] = det.tonic.state
    frame["tr"] = None if det.tonic.trend is None else round(det.tonic.trend, 2)
    frame["td"] = det.tonic.direction
    msg = f"data: {json.dumps(frame, separators=(',', ':'))}\n\n".encode()
    with lock:
        history.append(msg)
        samples.append((frame["t"], frame["g"]))
        send_all(msg)
        if det.state != cur["state"]:                  # a transition: tell everyone, once
            cur["state"], cur["t"] = det.state, frame["t"]
            send_all(state_msg(cur["state"], cur["t"]))
        if ev:                                         # a READ just closed
            m = named_msg("ev", ev.as_dict())
            events.append((ev.t_end, m))
            send_all(m)


def announce(state):
    with lock:                                         # state events are not replayed
        send_all(rec_msg(state))


# ---- game sessions: readings from `samples`, events from the page -------------
def save_game(game, start, end, notes):
    """Write one game's .srt to <outdir>. -> (file name, sample count, open count)."""
    with lock:
        rows = list(samples)
    rows = [(t, g) for t, g in rows if start <= t <= end]
    if not rows:
        raise ValueError("no readings for that time range")
    cues = []
    for i, (t, g) in enumerate(rows):
        ms = round((t - start) * 1000)
        nxt = round((rows[i + 1][0] - start) * 1000) if i + 1 < len(rows) else ms + round(1000 / args.hz)
        cues.append((ms, max(nxt, ms + 1), OPEN if g is None else f"{g:.4f}"))
    cues += [(max(a, 0), max(b, 0), text) for a, b, text in notes]
    # named after the game's start, so a retried request overwrites rather than duplicates
    stamp = datetime.fromtimestamp(time.time() - (now() - start)).strftime("%Y%m%d_%H%M%S")
    os.makedirs(args.outdir, exist_ok=True)
    path = os.path.join(args.outdir, f"{game}_{stamp}{SRT_SUFFIXES[args.compress]}")
    with open(path + ".tmp", "wb") as f:
        out = text_writer(f)
        out.write(srt_header(params, label=PROFILE))
        for i, (a, b, text) in enumerate(cues):
            out.write(f"{i + 1}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")
        out.flush()
        if args.compress != "none":
            out.close()
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)
    sync_dir(args.outdir)
    return os.path.basename(path), len(rows), sum(g is None for _, g in rows)


# ---- saved sessions: list and read them (the editor's sidebar). -------------
SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.srt(?:\.gz|\.xz)?")
CHUNK = 64 * 1024


def list_sessions():
    """Finished sessions in outdir, newest first. A recording in progress is a .raw.csv, so it
    isn't listed until it is stopped."""
    out = []
    try:
        names = os.listdir(args.outdir)
    except OSError:
        return out
    for n in names:
        full = session_path(n)                         # same check as reading: no symlinks out
        if full and os.path.isfile(full):
            try:
                st = os.stat(full)
            except OSError:
                continue
            out.append({"name": n, "size": st.st_size, "mtime": int(st.st_mtime)})
    out.sort(key=lambda s: (s["mtime"], s["name"]), reverse=True)
    return out


def session_path(name):
    """Full path of a saved session by plain filename, or None (no subfolders, no symlinks out)."""
    if not SESSION_RE.fullmatch(name):
        return None
    root = os.path.realpath(args.outdir)
    full = os.path.realpath(os.path.join(root, name))
    return full if os.path.dirname(full) == root else None


def xz_chunks(f):
    """Decompress an open .xz file a piece at a time: a session can be big and the Pi is small."""
    d = lzma.LZMADecompressor()
    for raw in iter(lambda: f.read(CHUNK), b""):
        out = d.decompress(raw, CHUNK)
        while True:
            if out:
                yield out
            if d.eof or d.needs_input:
                break
            out = d.decompress(b"", CHUNK)
        if d.eof:
            break
    if not d.eof:
        raise lzma.LZMAError("truncated .xz file")


restart_lock = threading.Lock()                        # held while restarting or shutting down
POWEROFF = ["/usr/bin/systemctl", "poweroff"]          # must match the sudoers rule in install.sh


def may_power_off():
    """True if sudo will run POWEROFF without asking for a password (-l only asks, runs nothing)."""
    try:
        return subprocess.run(["sudo", "-n", "-l", *POWEROFF], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def power_off():
    time.sleep(0.4)                                    # let the HTTP reply leave first
    try:
        subprocess.run(["sudo", "-n", *POWEROFF], check=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:   # still up: carry on recording
        print(f"shutdown failed: {e}")
        if not args.no_record and rec.start():
            announce(rec.state())
        restart_lock.release()


def restart_with(name):
    """Save any recording, then replace this process with serve.py --profile NAME (same PID,
    same other arguments, so a tmux loop or service never notices). Clients see the stream
    drop and reconnect. Without --no-record the new process starts a fresh recording."""
    time.sleep(0.4)                                    # let the HTTP reply leave first
    try:
        res = rec.stop()
        if res and res[0]:
            print(f"saved {res[0]} ({res[1]} cues)")
    except OSError as e:                               # raw log is kept; recover() finds it next launch
        print(f"could not save recording: {e}")
    argv, skip = [], False
    for a in sys.argv[1:]:                             # drop any earlier --profile, then add ours
        if skip:
            skip = False
        elif a == "--profile":
            skip = True
        elif not a.startswith("--profile="):
            argv.append(a)
    argv += ["--profile", name]
    print(f"restarting with profile {name!r}")
    sys.stdout.flush()
    try:
        os.execv(sys.executable, [sys.executable, os.path.abspath(sys.argv[0])] + argv)
    except OSError as e:                               # still running with the old profile
        print(f"restart failed: {e}")
        if not args.no_record and rec.start():
            announce(rec.state())
        restart_lock.release()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", args.origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def do_OPTIONS(self):                              # CORS preflight
        self.send_response(204)
        self.cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.unquote(self.path.split("?", 1)[0])
        if path.startswith("/audio/"):
            self.audio_get(path[len("/audio/"):])
            return
        if path == "/stream":
            self.stream()
        elif path in ("/", "/index.html"):
            self.gui(GUI_PATH)
        elif path == "/rootCA.crt" and os.path.isfile(os.path.join(CERT_DIR, "rootCA.pem")):
            with open(os.path.join(CERT_DIR, "rootCA.pem"), "rb") as fh:   # public half only
                data = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-x509-ca-cert")
            self.send_header("Content-Disposition", 'attachment; filename="elron1115-rootCA.crt"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path == "/rootCA.crt":                    # no certificate yet: explain how to make one
            self.send_response(302)
            self.send_header("Location", "/cert_instructions.html")
            self.end_headers()
        elif path in ("/audio.js", "/needle_physics.js"):
            with open(os.path.join(os.path.dirname(GUI_PATH), path[1:]), "rb") as fh:
                data = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
        elif path == "/cert_instructions.html":
            self.gui(os.path.join(os.path.dirname(GUI_PATH), "cert_instructions.html"))
        elif path == "/editor":
            self.gui(EDITOR_PATH)
        elif path == "/tuner":
            self.gui(TUNER_PATH)
        elif path == "/profiles":
            self.profiles_get()
        elif path == "/sessions" or path.startswith("/sessions/"):
            self.sessions_get(path)
        elif path in ("/vintage", "/vintage/"):
            self.vintage_index()
        elif path in ("/games", "/games/"):
            self.vintage_index(GAMES_DIR, "games", "/games/")
        elif path.startswith("/games/"):
            name = path[len("/games/"):]
            self.vintage_file(name if "." in name else name + ".html", GAMES_DIR)   # /games/simon
        elif path.startswith("/vintage/"):
            self.vintage_file(path[len("/vintage/"):])
        elif path.count("/") == 1 and path.strip("/") and "." not in path:
            self.vintage_file(path.strip("/") + ".html")      # /mkv -> vintage/mkv.html
        elif re.fullmatch(r"/lang/[A-Za-z-]+\.json", path):
            self.gui(os.path.join(os.path.dirname(GUI_PATH), path[1:]))
        else:
            self.send_error(404)

    # ---- /sessions: same-origin only (no CORS headers), and only for IPs / .local / .lan / bare names ----
    def host_ok(self):
        """Refuse DNS rebinding: a rebound page arrives with a public domain name in Host."""
        h = urllib.parse.urlsplit("//" + (self.headers.get("Host") or "")).hostname or ""
        if not h:
            return False
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            return "." not in h or h.endswith((".local", ".lan"))

    def reply_json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def profiles_get(self):
        if not self.host_ok():
            self.reply_json(403, {"error": "refused: unexpected Host header"})
            return
        self.reply_json(200, {"profiles": list_profiles(), "active": ACTIVE_PROFILE, "label": PROFILE,
                              "gain": params.gain,
                              "shutdown": os.path.exists(POWEROFF[0])})

    def same_origin(self):
        """For requests that change the machine's state: refuse other sites."""
        host = self.headers.get("Host") or ""
        origin = self.headers.get("Origin")
        return self.host_ok() and (origin is None or urllib.parse.urlsplit(origin).netloc == host)

    def shutdown_post(self):
        if not self.same_origin():
            self.reply_json(403, {"error": "refused: not same-origin"})
            return
        if not restart_lock.acquire(blocking=False):
            self.reply_json(409, {"error": "already restarting or shutting down"})
            return
        if not may_power_off():
            restart_lock.release()
            self.reply_json(500, {"error": "not allowed to power off: run install.sh again"})
            return
        try:
            res = rec.stop()                               # save before anything is torn down
        except OSError as e:                               # stay up: the raw log is kept
            restart_lock.release()
            announce({"on": False, "error": str(e)})
            self.reply_json(500, {"error": f"could not save recording: {e}"})
            return
        saved = os.path.basename(res[0]) if res and res[0] else None
        if res:
            announce({"on": False, "saved": saved, "cues": res[1]})
        threading.Thread(target=power_off).start()         # start first: a lost reply must not cancel it
        self.reply_json(200, {"saved": saved})

    def profile_post(self):
        """POST /profile {"name": ...}: validate, answer, then restart with that profile.
        State-changing, so same-origin only: a foreign Origin is refused (the OPTIONS
        preflight answers every path, so CORS alone would not stop a cross-site page)."""
        if not self.same_origin():
            self.reply_json(403, {"error": "refused: not same-origin"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 1024:
                raise ValueError("bad request size")
            name = json.loads(self.rfile.read(n)).get("name")
        except (ValueError, AttributeError):
            self.reply_json(400, {"error": "expected JSON like {\"name\": \"cans\"}"})
            return
        if not isinstance(name, str) or not PROFILE_NAME_RE.fullmatch(name) or name not in list_profiles():
            self.reply_json(404, {"error": "no such profile"})
            return
        try:
            load_params(name, args.sets)                   # a broken profile must not take the server down
        except (ValueError, OSError) as e:
            self.reply_json(400, {"error": f"profile {name!r} will not load: {e}"})
            return
        if not restart_lock.acquire(blocking=False):
            self.reply_json(409, {"error": "already restarting"})
            return
        try:
            write_active_profile(name)                     # so a crash or reboot comes back to it
        except OSError as e:                               # the switch still works, it just won't stick
            print(f"could not save profiles/.active: {e}")
        self.reply_json(200, {"restarting": name})
        threading.Thread(target=restart_with, args=(name,)).start()

    def sessions_get(self, path):
        if not self.host_ok():
            self.reply_json(403, {"error": "refused: unexpected Host header"})
            return
        if path == "/sessions":
            self.reply_json(200, {"sessions": list_sessions()})
            return
        name = path[len("/sessions/"):]
        full = session_path(name)
        if not full or not os.path.isfile(full):
            self.reply_json(404, {"error": "no such session"})
            return
        try:
            f = open(full, "rb")
        except OSError as e:
            self.reply_json(500, {"error": f"could not read {name}: {e}"})
            return
        with f:
            try:
                if name.endswith(".xz"):               # browsers can't read xz: hand over plain .srt
                    size = sum(len(c) for c in xz_chunks(f))   # first pass: exact length, and any error
                    f.seek(0)                                  # shows up now, as a clean 500
                    chunks = xz_chunks(f)
                else:
                    size = os.fstat(f.fileno()).st_size
                    chunks = iter(lambda: f.read(CHUNK), b"")
            except (OSError, lzma.LZMAError) as e:
                self.reply_json(500, {"error": f"could not read {name}: {e}"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")   # never Content-Encoding: gzip
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                for c in chunks:
                    self.wfile.write(c)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except (OSError, lzma.LZMAError):          # file changed mid-send: the short body tells the client
                self.close_connection = True

    def do_DELETE(self):
        """DELETE /sessions/X: remove one finished session. No CORS headers, so other sites can't."""
        path = urllib.parse.unquote(self.path.split("?", 1)[0])
        if not path.startswith("/sessions/"):
            self.send_error(404)
            return
        if not self.same_origin():
            self.reply_json(403, {"error": "refused: not same-origin"})
            return
        name = path[len("/sessions/"):]
        full = session_path(name)                      # plain session filenames inside outdir only
        if not full or not os.path.isfile(full):
            self.reply_json(404, {"error": "no such session"})
            return
        try:
            os.remove(full)
            sync_dir(os.path.dirname(full))            # so a power cut can't bring it back
        except OSError as e:
            self.reply_json(500, {"error": f"could not delete {name}: {e}"})
            return
        print(f"deleted {full}")
        self.reply_json(200, {"deleted": name})

    def vintage_file(self, rel, root=None):
        root = root or VINTAGE_DIR
        """Serve rel from inside vintage/ and nowhere else (.. and symlinks out are refused)."""
        full = os.path.realpath(os.path.join(root, rel))
        if os.path.commonpath([full, root]) != root or not os.path.isfile(full):
            self.send_error(404)
            return
        self.gui(full)

    def vintage_index(self, root=None, title="vintage meters", prefix="/"):
        root = root or VINTAGE_DIR
        try:
            names = sorted(n for n in os.listdir(root) if n.endswith(".html"))
        except OSError:
            self.send_error(404, f"no {os.path.basename(root)}/ directory next to serve.py")
            return
        items = "".join(f'<li><a href="{prefix}{html.escape(urllib.parse.quote(n[:-5]))}">{html.escape(n[:-5])}</a></li>'
                        for n in names)
        data = ("<!DOCTYPE html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>" + title + "</title><style>body{font:20px Georgia,serif;background:#161616;color:#ddd;"
                "padding:2em}a{color:#e8c872}</style><h1>" + title + "</h1><ul>" + items + "</ul>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def gui(self, file_path):
        """Serve a GUI file. Read on every request, so editing it on the Pi shows
        up on refresh without restarting anything."""
        try:
            with open(file_path, "rb") as f:
                data = f.read()
        except OSError:
            self.send_error(404, f"{os.path.basename(file_path)} not found next to serve.py")
            return
        ctype = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def game_post(self):
        """POST /games/save {"game", "start", "end", "notes"}: times in stream seconds,
        notes as [start ms, end ms, text] from the game's start. Same-origin only."""
        if not self.same_origin():
            self.reply_json(403, {"error": "refused: not same-origin"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 1_000_000:
                raise ValueError("bad request size")
            d = json.loads(self.rfile.read(n))
            game, start, end = d["game"], float(d["start"]), float(d["end"])
            if not re.fullmatch(r"[a-z][a-z_]{0,40}", game):
                raise ValueError("bad game name")
            notes = [(round(a), round(b), " ".join(str(text).split())) for a, b, text in d["notes"]]
            name, count, opened = save_game(game, start, end, notes)
        except (ValueError, KeyError, TypeError, OverflowError) as e:
            self.reply_json(400, {"error": str(e)})
            return
        except OSError as e:
            self.reply_json(500, {"error": str(e)})
            return
        print(f"saved {name} ({count} samples)")
        self.reply_json(200, {"saved": name, "samples": count, "open": opened})

    def audio_post(self):
        """POST /audio?name=N&offset=B: one chunk of browser audio. Same-origin only."""
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        full = stream_audio.path(args.outdir, q.get("name", ""))
        try:
            offset, n = int(q["offset"]), int(self.headers["Content-Length"])
        except (KeyError, TypeError, ValueError):
            offset, n = -1, 0
        if not self.same_origin() or not full or offset < 0 or not 0 < n <= stream_audio.MAX_CHUNK:
            self.reply_json(403, {"error": "audio upload refused"})
            return
        data = self.rfile.read(n)
        if len(data) != n:                             # cut off: the browser sends it again
            return
        try:
            ok = stream_audio.save_chunk(full, offset, data)
        except OSError as e:
            self.reply_json(500, {"error": str(e)})
            return
        self.reply_json(200 if ok else 409, {"ok": ok})

    def audio_get(self, name):
        full = stream_audio.path(args.outdir, name)
        if not self.host_ok() or not full or not os.path.isfile(full):
            self.send_error(404)
            return
        with open(full, "rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)

    def do_POST(self):
        if self.path.startswith("/audio?"):
            self.audio_post()
            return
        if self.path == "/games/save":
            self.game_post()
            return
        if self.path == "/profile":
            self.profile_post()
            return
        if self.path == "/shutdown":
            self.shutdown_post()
            return
        if self.path == "/record/start":
            if rec.start():
                announce(rec.state())
            body = rec.state()
        elif self.path == "/record/stop":
            try:
                res = rec.stop()
            except OSError as e:                       # raw log is kept for recovery
                print(f"could not save recording: {e}")
                body = {"on": False, "error": str(e)}
                announce(body)
                res = False
            if res is False:
                pass
            elif res is None:                            # wasn't recording
                body = rec.state()
            else:
                path, n = res
                body = {"on": False, "saved": os.path.basename(path) if path else None, "cues": n}
                announce(body)
        else:
            self.send_error(404)
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def stream(self):
        q = queue.Queue(maxsize=200)
        with lock:                                     # snapshot + subscribe atomically
            backfill = list(history)
            clients.add(q)
            st = dict(cur)
            recent = list(events)
        try:
            self.send_response(200)
            self.cors()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            for msg in backfill:
                self.wfile.write(msg)
            self.wfile.write(rec_msg(rec.state()))
            if st["state"]:
                self.wfile.write(state_msg(st["state"], st["t"]))
            for t_end, m in recent:                    # recent events, so late joiners see the marks
                if t_end > now() - HISTORY_S:
                    self.wfile.write(m)
            self.wfile.flush()
            while True:
                try:
                    self.wfile.write(q.get(timeout=15))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")    # keep idle connections alive
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            with lock:
                clients.discard(q)


for p in rec.recover():
    print(f"recovered unfinished session -> {p}")
threading.Thread(target=read.run, args=(publish, now, args.bus, args.addr, args.hz),
                 kwargs=dict(r_ref=params.r_ref_ohm, vcc=params.vcc_v, sps=args.sps),
                 daemon=True).start()
if not args.no_record:
    rec.start()                                        # record from launch; stop it from the GUI
    print("recording started automatically (--no-record to disable)")
srv = ThreadingHTTPServer((args.host, args.port), Handler)
srv.daemon_threads = True
scheme = "http"
cert, key = os.path.join(CERT_DIR, "cert.pem"), os.path.join(CERT_DIR, "key.pem")
if os.path.isfile(cert) and os.path.isfile(key):       # see make-cert.sh
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(cert, key)
    # handshake happens in the client's own thread, so a slow one can't stall the others
    srv.socket = tls.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    scheme = "https"
print(f"serving on {scheme}://{args.host}:{args.port}  (/stream for SSE)")
print(f"gui        -> {scheme}://{args.host}:{args.port}/")
print(f"editor     -> {scheme}://{args.host}:{args.port}/editor")
print(f"tuner      -> {scheme}://{args.host}:{args.port}/tuner")
print(f"vintage    -> {scheme}://{args.host}:{args.port}/vintage/  (serving {VINTAGE_DIR})")
print(f"rates: ADC {args.sps} SPS, {args.hz:g} frames/s")
print(f"recordings -> {os.path.abspath(args.outdir)}")
print(f"params: {PROFILE}" + (f" + {len(args.sets)} override(s)" if args.sets else ""))
try:
    srv.serve_forever()
except KeyboardInterrupt:
    pass
finally:
    res = rec.stop()                                   # don't lose a session on quit
    if res and res[0]:
        print(f"saved {res[0]} ({res[1]} cues)")