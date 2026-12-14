#!/usr/bin/env python3
"""ekg.py: take 10 s of EDA data, print a heart rate. Estimate only; see ../heart_rate.py.

    python3 ekg.py session.srt.gz                  # the 10 s in the middle of a saved session
    python3 ekg.py session.srt.gz --at 140         # the 10 s starting at 140 s
    python3 ekg.py --url http://elron1115.local:8008/stream     # the last 10 s of a live meter
    python3 ekg.py session.srt.gz --secs 15 -v     # longer sample, and show the working

Prints e.g. "74 bpm  (q 0.71)", or "no pulse found" if there is no clear rhythm.
Exit code: 0 pulse found, 1 none, 2 can't read the data. Standard library only.

A session's r_ref_ohm and vcc_v are read from its cue 0 header, so the readings are converted
back exactly as recorded. A live stream has no header: pass --r-ref / --vcc if yours differ
from the defaults in elron1115.Params. Hold the cans firmly and still while the data is taken.
"""
import argparse
import gzip
import json
import lzma
import os
import re
import sys
import time
import tomllib
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from elron1115 import Params                     # noqa: E402  ../elron1115.py: calibration defaults
from heart_rate import PulseParams, analyse      # noqa: E402  ../heart_rate.py

STAMP = re.compile(r"(-?)(\d+):(\d+):(\d+),(\d+)")


def _secs(s):
    m = STAMP.match(s.strip())
    v = int(m[2]) * 3600 + int(m[3]) * 60 + int(m[4]) + int(m[5]) / 1000
    return -v if m[1] else v


def read_srt(path):
    """-> (frames [(t, g or None)], header params dict). g is None where the cue says OPEN."""
    opener = {".gz": gzip.open, ".xz": lzma.open}.get(os.path.splitext(path)[1], open)
    with opener(path, "rt", encoding="utf-8") as f:
        blocks = f.read().replace("\r\n", "\n").strip().split("\n\n")
    frames, header = [], {}
    for b in blocks:
        lines = b.split("\n")
        if len(lines) < 3 or "-->" not in lines[1]:
            continue
        t = _secs(lines[1].split("-->")[0])
        body = "\n".join(lines[2:])
        if lines[0].strip() == "0" and t < 0:          # cue 0: the params in effect, as TOML
            try:
                header = tomllib.loads(body)
            except tomllib.TOMLDecodeError:
                pass
            continue
        try:
            frames.append((t, float(body)))
        except ValueError:
            frames.append((t, None))                   # OPEN: no contact
    return frames, header


def read_stream(url, secs, timeout=60):
    """Frames from the live /stream. The server replays its last 60 s on connect, so if it has
    been running that is the data; otherwise wait until `secs` have arrived."""
    req = urllib.request.urlopen(url, timeout=10)
    t_open, event, frames = time.monotonic(), None, []
    for raw in req:
        line = raw.decode("utf-8", "replace").strip()
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            ev, event = event, None
            if ev is not None:                         # rec / state / ev events: not samples
                continue
            try:
                f = json.loads(line[5:])
            except ValueError:
                continue
            frames.append((f["t"], f.get("g")))
            got = [t for t, g in frames if g is not None]
            if time.monotonic() - t_open > 1.5 and got and got[-1] - got[0] >= secs:
                break                                  # replay is in, and it is enough
        if time.monotonic() - t_open > timeout:
            break
    return frames


def main():
    ap = argparse.ArgumentParser(description="heart rate from 10 s of EDA data")
    ap.add_argument("source", nargs="?", help="a saved session: .srt, .srt.gz or .srt.xz")
    ap.add_argument("--url", help="a live meter's /stream instead of a file")
    ap.add_argument("--at", type=float, help="start of the sample, secs into the session (default: middle)")
    ap.add_argument("--secs", type=float, default=10.0, help="sample length (default 10)")
    ap.add_argument("--r-ref", type=float, help="reference resistor, ohms (default: the session's, else Params')")
    ap.add_argument("--vcc", type=float, help="supply volts (default: the session's, else Params')")
    ap.add_argument("-v", "--verbose", action="store_true", help="show the numbers behind the answer")
    args = ap.parse_args()
    if bool(args.source) == bool(args.url):
        ap.error("give a session file or --url (not both)")

    try:
        if args.source:
            frames, header = read_srt(args.source)
        else:
            frames, header = read_stream(args.url, args.secs), {}
    except (OSError, ValueError, EOFError) as e:
        print(f"can't read the data: {e}", file=sys.stderr)
        return 2
    cal = Params()
    r_ref = args.r_ref or header.get("r_ref_ohm", cal.r_ref_ohm)
    vcc = args.vcc or header.get("vcc_v", cal.vcc_v)
    on = header.get("cans_on_uS", cal.cans_on_uS)

    live = [t for t, g in frames if g is not None and g >= on]
    if len(live) < 2 or live[-1] - live[0] < args.secs:
        print(f"need {args.secs:g} s with the cans on; this has {(live[-1] - live[0]) if len(live) > 1 else 0:.1f} s",
              file=sys.stderr)
        return 2
    if args.url:
        start = live[-1] - args.secs                   # the most recent window
    elif args.at is not None:
        start = args.at
    else:
        start = (live[0] + live[-1]) / 2 - args.secs / 2
    win = [(t, g) for t, g in frames if start <= t < start + args.secs]
    ts, gs = [t for t, _ in win], [g if g is not None and g >= on else None for _, g in win]

    p = analyse(ts, gs, r_ref, vcc, PulseParams(window_s=args.secs))
    span = f"{p.t0:.1f}-{p.t1:.1f} s"
    if p.bpm is not None:
        print(f"{p.bpm:.0f} bpm  (q {p.q:.2f}, {span})")
    else:
        why = {"no pulse": "no pulse found", "short": "not enough data", "gap": "gap in the data"}[p.reason]
        print(f"{why}  ({span})")
    if args.verbose:
        print(f"  frames {p.n}  spectrum {p.bpm_fft and round(p.bpm_fft, 1)} bpm  autocorr {p.bpm_ac and round(p.bpm_ac, 1)} bpm  "
              f"snr {p.snr:.1f}  ac {p.ac:.2f}  r_ref {r_ref:g}  vcc {vcc:g}")
    return 0 if p.bpm is not None else 1


if __name__ == "__main__":
    sys.exit(main())
