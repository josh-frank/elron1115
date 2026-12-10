#!/usr/bin/env python3
"""preflight.py: "am I in good shape to meter?" Squeeze the cans, get a verdict.

    python3 preflight.py                     # reads http://localhost:8008/stream (serve.py must be running)
    python3 preflight.py --url http://elron1115.local:8008/stream
    python3 preflight.py --sim good|weak|noisy|dry|open   # no hardware: synthetic hands, for testing

Phases (about 25 s):
  1. CONTACT   wait for a reading, then let it settle
  2. REST      hold still, hands relaxed         -> baseline hub, noise, drift
  3. SQUEEZE   squeeze / release about once a second -> swing size, count, regularity

Verdict: YES (good shape) / MAYBE (marginal) / NO (you won't get good reads), with the reasons.
Exit code: 0 YES, 1 MAYBE, 2 NO. Stdlib only.
"""
import argparse
import json
import math
import random
import statistics as st
import sys
import time
import urllib.request

# --- hub scale (hub.md) -------------------------------------------------------
HUB_0, HUB_SPAN, HUB_R = 0.941, 5.559, 21250


def hub_of(g):
    R = 1e6 / g
    return HUB_0 + HUB_SPAN * R / (R + HUB_R)


# --- thresholds (tune to taste) -----------------------------------------------
HUB_OK, HUB_MARGINAL = (2.0, 4.0), (1.5, 5.0)  # crisp reads live near 3 +/- 1 hub
MIN_SWING_PCT = 8.0        # same as min_amp_pct in profiles/default.elron1115.toml
WEAK_SWING_PCT = 4.0
MIN_SNR, WEAK_SNR = 4.0, 2.5
MIN_SWINGS, WEAK_SWINGS = 6, 3
MAX_NOISE_PCT, BAD_NOISE_PCT = 2.0, 4.0   # 5-95 percentile spread at rest
MAX_DRIFT, BAD_DRIFT = 0.5, 1.0           # %/s at rest (detector arms below ~0.25, reads above 1.0)
MIN_CONTACT = 0.98

CONTACT_WAIT, SETTLE_S, REST_S, SQUEEZE_S = 15.0, 3.0, 6.0, 12.0


# --- sources ------------------------------------------------------------------
def stream_frames(url):
    """Open the SSE /stream now (so errors surface now), return a generator of (t, g).
    Drops the 60 s replay that comes on connect."""
    req = urllib.request.urlopen(url, timeout=10)
    t_open = time.monotonic()

    def gen():
        event = None
        for raw in req:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                ev, event = event, None
                if ev is not None:                     # rec / state / ev events: not samples
                    continue
                if time.monotonic() - t_open < 1.5:    # replay burst
                    continue
                try:
                    f = json.loads(line[5:])
                except ValueError:
                    continue
                yield f["t"], f.get("g")
    return gen()


def sim_frames(kind, hz=20.0):
    """Synthetic hands: yields (t, g, phase_hint) pretending to follow the same protocol."""
    prof = {  # g0 uS, squeeze depth (log units, half peak-to-peak), noise sigma (log), drift (log/s)
        "good":  (80.0, 0.14, 0.004, 0.0005),
        "weak":  (80.0, 0.015, 0.010, 0.0005),
        "noisy": (80.0, 0.06, 0.030, 0.0030),
        "dry":   (3.0, 0.10, 0.010, 0.0005),
    }
    t = 0.0
    if kind == "open":
        while True:
            yield t, None
            t += 1 / hz
    g0, depth, sigma, drift = prof[kind]
    lg0 = math.log(g0)
    t_sq = CONTACT_WAIT * 0 + SETTLE_S + REST_S + 0.0  # squeezing starts after settle + rest
    while True:
        y = lg0 + drift * t + random.gauss(0, sigma)
        if t > t_sq:
            ph = 2 * math.pi * 1.0 * (t - t_sq)
            y += depth * (math.sin(ph) + 0.3 * math.sin(2 * ph))   # lumpy, not a pure sine
        yield t, math.exp(y)
        t += 1 / hz


# --- analysis -----------------------------------------------------------------
def smooth(ys, n):
    if n <= 1:
        return ys[:]
    h, out = n // 2, []
    for i in range(len(ys)):
        w = ys[max(0, i - h): i + h + 1]
        out.append(sum(w) / len(w))
    return out


def pct(v):                      # log-ratio -> percent change
    return (math.exp(v) - 1) * 100


def analyse_rest(ts, gs):
    ly = [math.log(g) for g in gs if g]
    tt = [t for t, g in zip(ts, gs) if g]
    n = len(ly)
    mt, my = sum(tt) / n, sum(ly) / n
    slope = sum((a - mt) * (b - my) for a, b in zip(tt, ly)) / (sum((a - mt) ** 2 for a in tt) or 1)
    res = sorted(b - (my + slope * (a - mt)) for a, b in zip(tt, ly))
    spread = res[int(0.95 * (n - 1))] - res[int(0.05 * (n - 1))]
    return dict(hub=hub_of(st.median(g for g in gs if g)),
                g=st.median(g for g in gs if g),
                noise=pct(spread), noise_log=spread, drift=abs(pct(slope)))


def zigzag(ts, ys, thr):
    """Reversal-based extremum finder: a turn counts once the signal has retreated thr from it."""
    ext, hi, lo, hi_i, lo_i, direction = [], ys[0], ys[0], 0, 0, 0
    for i, y in enumerate(ys):
        if y > hi: hi, hi_i = y, i
        if y < lo: lo, lo_i = y, i
        if direction >= 0 and hi - y >= thr:
            ext.append((ts[hi_i], hi)); direction = -1; lo, lo_i = y, i
        elif direction <= 0 and y - lo >= thr:
            ext.append((ts[lo_i], lo)); direction = 1; hi, hi_i = y, i
    return ext


def analyse_squeeze(ts, gs, noise_log):
    pts = [(t, math.log(g)) for t, g in zip(ts, gs) if g]
    if len(pts) < 20:
        return dict(n=0, amp=0.0, snr=0.0, cv=None, rate=None)
    tt, ly = [p[0] for p in pts], [p[1] for p in pts]
    fs = 1 / (st.median(b - a for a, b in zip(tt, tt[1:])) or 0.05)
    ys = smooth(ly, max(1, round(0.25 * fs)))
    ext = zigzag(tt, ys, max(0.03, 1.5 * noise_log))
    swings = [abs(b[1] - a[1]) for a, b in zip(ext, ext[1:])][1:]     # first one is partial
    half = [b[0] - a[0] for a, b in zip(ext, ext[1:])][1:]
    if not swings:
        return dict(n=0, amp=0.0, snr=0.0, cv=None, rate=None)
    amp = pct(st.median(swings))
    cv = st.pstdev(half) / st.mean(half) if len(half) > 2 else None
    return dict(n=len(swings), amp=amp, snr=amp / max(pct(noise_log), 0.1),
                cv=cv, rate=1 / (2 * st.mean(half)))


# --- verdict ------------------------------------------------------------------
def judge(contact, rest, sq):
    """Return list of (level, text); level is OK / WARN / FAIL."""
    out = []
    add = lambda lvl, msg: out.append((lvl, msg))

    add("OK" if contact >= MIN_CONTACT else "FAIL", f"contact      {contact * 100:5.1f}% of samples had a reading")
    if rest is None:
        return out
    h = rest["hub"]
    lvl = "OK" if HUB_OK[0] <= h <= HUB_OK[1] else "WARN" if HUB_MARGINAL[0] <= h <= HUB_MARGINAL[1] else "FAIL"
    note = "" if lvl == "OK" else "  (too wet/low resistance)" if h < HUB_OK[0] else "  (too dry/high resistance)"
    add(lvl, f"baseline     {h:4.2f} hub, {rest['g']:.1f} uS{note}")
    lvl = "OK" if rest["noise"] <= MAX_NOISE_PCT else "WARN" if rest["noise"] <= BAD_NOISE_PCT else "FAIL"
    add(lvl, f"rest noise   {rest['noise']:4.1f}% spread (want <= {MAX_NOISE_PCT:g}%)")
    lvl = "OK" if rest["drift"] <= MAX_DRIFT else "WARN" if rest["drift"] <= BAD_DRIFT else "FAIL"
    add(lvl, f"rest drift   {rest['drift']:4.2f} %/s (want <= {MAX_DRIFT:g})")

    if sq["n"] < WEAK_SWINGS:
        add("FAIL", f"squeeze      only {sq['n']} clear swings: no usable response")
        return out
    lvl = "OK" if sq["amp"] >= MIN_SWING_PCT else "WARN" if sq["amp"] >= WEAK_SWING_PCT else "FAIL"
    add(lvl, f"swing size   {sq['amp']:4.1f}% median (detector needs >= {MIN_SWING_PCT:g}%)")
    lvl = "OK" if sq["snr"] >= MIN_SNR else "WARN" if sq["snr"] >= WEAK_SNR else "FAIL"
    add(lvl, f"signal/noise {sq['snr']:4.1f}x (want >= {MIN_SNR:g}x)")
    lvl = "OK" if sq["n"] >= MIN_SWINGS else "WARN"
    add(lvl, f"swings       {sq['n']} counted" + (f", about {sq['rate']:.1f} per second" if sq["rate"] else ""))
    if sq["cv"] is not None and sq["cv"] > 0.6:
        add("WARN", f"rhythm       uneven squeezes (variation {sq['cv']:.2f}); steadier gives a cleaner check")
    return out


TIPS = {
    "contact": "check the electrode leads and the connector; wet or glycerine the contact points",
    "baseline": "a few drops of glycerine or other humectant helps if it reads dry; if it reads very wet, dry the hands",
    "noise": "use a battery-powered laptop with a plastic case, and don't touch metal (see README tips)",
    "drift": "let the hands settle for a minute or two, hold the cans steady and keep them from sliding",
    "squeeze": "grip firmly with the full hand; improve contact (humectant) and try again",
    "swing": "grip firmly with the full hand; improve contact (humectant) and try again",
    "signal": "improve contact and reduce interference, then try again",
}


def report(lines):
    worst = "FAIL" if any(l == "FAIL" for l, _ in lines) else "WARN" if any(l == "WARN" for l, _ in lines) else "OK"
    print()
    for lvl, msg in lines:
        print(f"  [{ {'OK': ' ok ', 'WARN': 'warn', 'FAIL': 'FAIL'}[lvl] }] {msg}")
    print()
    if worst == "OK":
        print("  YES: you're in good shape. Go meter.")
    elif worst == "WARN":
        print("  MAYBE: usable, but marginal. Fixing the items marked warn will give crisper reads.")
    else:
        print("  NO: you won't get good reads like this.")
    seen = []
    for lvl, msg in lines:
        key = msg.split()[0]
        if lvl != "OK" and key not in seen and key in TIPS:
            seen.append(key)
            print(f"    - {msg.split('  ')[0].strip()}: {TIPS[key]}")
    print()
    return {"OK": 0, "WARN": 1, "FAIL": 2}[worst]


# --- main ---------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8008/stream")
    ap.add_argument("--sim", choices=["good", "weak", "noisy", "dry", "open"],
                    help="synthetic input instead of the meter (runs instantly)")
    ap.add_argument("--beep", action="store_true", help="terminal bell on each squeeze cue")
    a = ap.parse_args()

    if a.sim:
        frames, live = sim_frames(a.sim), False
    else:
        try:
            frames, live = stream_frames(a.url), True
        except OSError as e:
            sys.exit(f"can't open {a.url}: {e}\n"
                     "Is the Pi reachable and the service running? From another machine, pass "
                     "--url http://elron1115.local:8008/stream (localhost is only right on the Pi itself).")

    phase, t0, wall0 = "contact", None, time.monotonic()
    got = 0
    rest, sq = ([], []), ([], [])
    all_n = no_contact = 0
    last_cue = -1

    def clock(t):                       # seconds into the current phase
        return (time.monotonic() - wall0) if live else (t - 0.0)

    print("preflight: waiting for contact... (hold the cans)")
    try:
        for t, g in frames:
            now = clock(t)
            if phase == "contact":
                if g:
                    got += 1
                    if got == 1:
                        t0 = now
                    if now - t0 >= SETTLE_S:
                        phase, t0 = "rest", now
                        print(f"REST: hold still, relaxed grip ({REST_S:g} s)")
                else:
                    got, t0 = 0, None
                    if now > CONTACT_WAIT:
                        break
                continue
            all_n += 1
            no_contact += g is None
            if phase == "rest":
                rest[0].append(t); rest[1].append(g)
                if now - t0 >= REST_S:
                    phase, t0 = "squeeze", now
                    print(f"SQUEEZE: squeeze and release about once a second ({SQUEEZE_S:g} s)")
            elif phase == "squeeze":
                sq[0].append(t); sq[1].append(g)
                cue = int((now - t0) * 2)
                if cue != last_cue:
                    last_cue = cue
                    sys.stdout.write("\r  " + ("SQUEEZE " if cue % 2 == 0 else "release ") + "   ")
                    sys.stdout.flush()
                    if a.beep and cue % 2 == 0:
                        sys.stdout.write("\a")
                if now - t0 >= SQUEEZE_S:
                    break
    except KeyboardInterrupt:
        sys.exit("\ncancelled")
    except OSError as e:
        sys.exit(f"\nstream error: {e}")
    print("\r  done.      ")

    if phase == "contact":
        return report([("FAIL", f"contact      no stable reading within {CONTACT_WAIT:g} s")])
    if phase != "squeeze" or len(sq[0]) < 20 or sum(1 for g in rest[1] if g) < 10:
        sys.exit("not enough data collected (stream ended early?)")

    contact = 1 - no_contact / max(all_n, 1)
    r = analyse_rest(*rest)
    s = analyse_squeeze(sq[0], sq[1], r["noise_log"])
    return report(judge(contact, r, s))


if __name__ == "__main__":
    sys.exit(main())
