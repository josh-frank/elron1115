#!/usr/bin/env python3
"""
  ◢◣    elron1115.py - electrodermography read detection state machine.
 ◢■■◣   No GUI, I/O, or threads: feed elron samples, elron hands back events.
◢■■■■◣

Two state machines run side by side on the same untouched samples, behind one contact check.

PHASIC (det.state): what just happened, over seconds.
  CANS_OFF     no contact: no reading (g=None), or below Params.cans_off_uS. No events are emitted.
  IDLE         contact, but the signal is still settling (or a data gap just happened). No events.
  ARM          watching. Any change bigger and faster than the thresholds opens a PHASIC_READ.
  PHASIC_READ  one monotone excursion is open. It closes when the signal gives back
               half of it, stops making progress, or times out. Each one becomes one Event.

TONIC (det.tonic.state): is it oscillating right now? (hum, waving, floating or dirty needle)
  CANS_OFF     no contact.
  QUIET        no sustained back-and-forth: still, drifting, or a lone bump.
  TONIC_READ   at least tonic_turns direction changes, each undoing tonic_swing_pct or more,
               within tonic_osc_win_s. It ends after tonic_hold_s without another one.
               The swings need not be regular. Counted on raw samples.
Separately, det.tonic.trend (%/min) and det.tonic.direction (+1 rising, -1 falling, 0 level)
say where the level is heading, oscillating or not. Both need tonic_win_s of data first; they
use a median and a median (Theil-Sen) slope, so a brief spike or drop barely moves them.

det.reads names whichever reads are open: neither, one, or both.

Influence runs one way. Each Event is tagged with the tonic context from the moment its read
opened. Tonic never sees anything phasic does, and tonic changes no phasic threshold.

It only measures: direction (+1 conductance up / -1 conductance down), amplitude
in %, time to peak, and peak speed in %/s. What an event MEANS is up to you.
Everything works in log-conductance, so thresholds are percent changes and the
same settings serve a dry day and a sweaty one.

An excursion ends at its extreme and the next can start right there, so a held
squeeze is two events (rise, then a fast opposite event starting at the peak).
Events that start at the previous event's peak, in the opposite direction, are
tagged `rebound`: structure only, filter them if you don't want them.

Use:
    from elron1115 import Detector, load_params, srt_header

    det = Detector(load_params())            # ./profiles/default.elron1115.toml, else built-in defaults
    det = Detector(load_params("cans"))      # ./profiles/cans.elron1115.toml (or a path to any .toml)
    det = Detector(load_params(sets=["start_pct=8"]))   # --set style overrides on top
    ...
    ev = det.feed(t, g)                      # t: seconds (any origin), g: uS or None
    det.state                                # phasic: "CANS_OFF" | "IDLE" | "ARM" | "PHASIC_READ"
    det.tonic.state                          # "CANS_OFF" | "QUIET" | "TONIC_READ"
    det.tonic.level_g, det.tonic.trend       # µS and %/min (None for the first tonic_win_s)
    det.tonic.direction                      # +1 rising, -1 falling, 0 level
    det.reads                                # e.g. ("TONIC_READ", "PHASIC_READ") or ()
    if ev:                                   # an Event, or None
        ev.as_dict()                         # JSON-ready
    ...
    ev = det.flush()                         # end of data: closes an open READ

Plugging into serve.py (publish() already gets every sample):
    frame["s"] = det.state                   # state rides along on each frame
    ev = det.feed(frame["t"], frame["g"])
    if ev: announce_event(ev.as_dict())      # e.g. an SSE "ev" event; NOT written to recordings

Notes:
  * g=None (no contact) or g below Params.cans_off_uS sends it to CANS_OFF; it leaves only
    once g reaches Params.cans_on_uS (a little higher, so noise at the threshold can't
    flap the state). A gap in t longer than Params.gap_s sends phasic to IDLE instead (the
    cans may well still be on); tonic only restarts after Params.tonic_gap_s. Losing
    phasic this way throws away any open PHASIC_READ (counted in det.aborted).
  * Coming back from CANS_OFF starts over (IDLE and QUIET): new contact, possibly a new person.
  * Events appear when a PHASIC_READ CLOSES, i.e. after the fact. Tonic emits no events.
  * Timings were tuned at ~20-50 Hz. The smoothing and rate windows are in seconds
    and work at any rate, but a 0.5 s rate window is only a few samples at 10 Hz.
  * Not thread-safe: call feed() from one thread (the reader).
"""
import bisect
import json
import math
import os
import re
import tomllib                      # Python 3.11+; on older: `import tomli as tomllib`
from collections import deque
from dataclasses import dataclass, fields
from pathlib import Path
from statistics import median

CANS_OFF, IDLE, ARM, PHASIC_READ = "CANS_OFF", "IDLE", "ARM", "PHASIC_READ"
QUIET, TONIC_READ = "QUIET", "TONIC_READ"


# --- tunables ----------------------------------------------------------------
@dataclass
class Params:
    smooth_tau_s: float = 0.15      # tiny input filter
    settle_s: float = 3.0           # signal must be flat this long before arming
    flat_pct: float = 2.0           # "flat" = within this many % over settle_s
    start_pct: float = 6.0          # drawdown/drawup that opens a READ
    min_amp_pct: float = 8.0        # smaller events are discarded
    min_rate_pct_s: float = 1.0     # must be moving at least this fast (drift is ~0.25)
    onset_window_s: float = 12.0    # how far back to look for where a change began
    reversal_frac: float = 0.5      # READ closes when this share of it is given back
    stall_s: float = 3.0            # a READ closes when it makes no real progress for this long
    read_timeout_s: float = 30.0    # a READ can't stay open longer than this
    slow_tau_s: float = 60.0        # unused; kept so older .toml files and recordings still load
    rate_win_s: float = 0.5         # window for the peak-speed measurement
    gap_s: float = 1.0              # a hole in the data longer than this = lost contact
    rebound_gap_s: float = 1.0      # "starts at the previous peak" tolerance
    cans_off_uS: float = 0.15       # below this (150 nS) the cans are off -> CANS_OFF
    cans_on_uS: float = 0.20        # ...and it takes this much to count as on again (hysteresis)
    tonic_win_s: float = 60.0       # tonic level and trend are measured over this long
    tonic_every_s: float = 0.5      # tonic looks at one raw sample this often
    tonic_open_pct_min: float = 8.0   # trend (%/min) that counts as rising or falling
    tonic_close_pct_min: float = 4.0  # ...and below this it counts as level again
    tonic_gap_s: float = 10.0       # a longer hole in the data restarts the trend
    tonic_swing_pct: float = 0.5    # a direction change must undo this much to count
    tonic_osc_win_s: float = 5.0    # changes are counted over this long
    tonic_turns: float = 6.0        # this many in the window opens a TONIC_READ
    tonic_hold_s: float = 2.0       # ...which ends after this long without another
    r_ref_ohm: float = 100_000.0    # hardware (read.py, not the detector): the reference resistor, ohms
    vcc_v: float = 3.3              # hardware (read.py, not the detector): the supply across it, volts
    sps: float = 128.0              # hardware (read.py, not the detector): ADS1115 conversions a second
    hz: float = 0.0                 # hardware (read.py, not the detector): frames a second, 0 = automatic
    gain: float = 1.0               # display (index.html, not the detector): multiplies needle sensitivity


HIST_S = 60.0

SPS_CHOICES = (8, 16, 32, 64, 128, 250, 475, 860)   # the ADS1115's data rates, in config-code order
MIN_HZ = 2.0               # much slower and the detector sees every frame as a gap (Params.gap_s)


# --- the detector (pure logic: no curses, no I/O) -----------------------------
@dataclass
class Event:
    direction: int
    t_start: float
    t_peak: float
    t_end: float
    pre_g: float
    peak_g: float
    amp_pct: float
    rate_pct_s: float
    rebound: bool = False
    tonic_state: str | None = None        # tonic context when the read opened
    tonic_g: float | None = None          # µS
    tonic_pct_min: float | None = None    # %/min

    @property
    def duration(self):
        return self.t_peak - self.t_start

    def cue(self):
        return (f"EVENT {self.amp_pct:+.1f}% {self.duration:.1f}s "
                f"{self.rate_pct_s:.1f}%/s" + (" rebound" if self.rebound else ""))

    def as_dict(self):
        """JSON-ready: times in the same seconds you fed in, values in your units."""
        return {
            "direction": self.direction,          # +1 conductance up, -1 down
            "t_start": round(self.t_start, 3),
            "t_peak": round(self.t_peak, 3),
            "t_end": round(self.t_end, 3),
            "duration": round(self.duration, 3),  # start -> peak
            "pre_g": round(self.pre_g, 4),
            "peak_g": round(self.peak_g, 4),
            "amp_pct": round(self.amp_pct, 2),
            "rate_pct_s": round(self.rate_pct_s, 2),
            "rebound": self.rebound,
            "tonic_state": self.tonic_state,
            "tonic_g": None if self.tonic_g is None else round(self.tonic_g, 4),
            "tonic_pct_min": None if self.tonic_pct_min is None else round(self.tonic_pct_min, 2),
        }


def _x_at(pts, tq):
    """Smoothed log-conductance at (or just before) time tq."""
    i = bisect.bisect_right(pts, (tq, float("inf"))) - 1
    return pts[max(i, 0)][1]


def _slope(a, b):
    return (b[1] - a[1]) / (b[0] - a[0])


class Tonic:
    """The oscillation machine, plus a slow trend. Reads raw samples only; knows nothing
    about phasic."""

    def __init__(self, params):
        self.p = params
        self.reset()

    def reset(self, state=QUIET):
        self.state = state
        self._reset_swings()
        self.pts = deque()          # (t, log g): raw samples, one every tonic_every_s
        self.slopes = []            # every pairwise slope among pts, kept sorted
        self.since = self.last_t = None
        self.level_g = None         # median µS over the window
        self.trend = None           # %/min
        self.direction = 0          # of the trend: +1, -1, or 0

    def _reset_swings(self):
        self.ext = None             # log g at the far end of the current swing
        self.leg = 0                # which way that swing is going
        self.turns = deque()        # times of recent direction changes

    def _swing(self, t, x):
        p, turns = self.p, self.turns
        h = math.log1p(p.tonic_swing_pct / 100)
        if self.ext is None:
            self.ext = x
        elif self.leg == 0:
            if abs(x - self.ext) >= h:
                self.leg, self.ext = (1 if x > self.ext else -1), x
        elif self.leg * (x - self.ext) > 0:
            self.ext = x
        elif self.leg * (self.ext - x) >= h:
            self.leg, self.ext = -self.leg, x
            turns.append(t)
        while turns and t - turns[0] > p.tonic_osc_win_s:
            turns.popleft()

        if self.state == TONIC_READ:
            if not turns or t - turns[-1] > p.tonic_hold_s:
                self.state = QUIET
                turns.clear()
        elif len(turns) >= p.tonic_turns:
            self.state = TONIC_READ

    def feed(self, t, g):
        """One sample with contact (g in µS)."""
        p = self.p
        if self.state == CANS_OFF:
            self.state = QUIET
        if self.last_t is not None:
            if t - self.last_t > p.tonic_gap_s:
                self.reset()
            elif t - self.last_t > p.gap_s:         # swings can't be counted across a hole
                self.state = QUIET
                self._reset_swings()
        self.last_t = t
        self._swing(t, math.log(g))
        if self.since is None:
            self.since = t
        pts, slopes = self.pts, self.slopes
        if pts and t - pts[-1][0] < max(p.tonic_every_s, 0.1):
            return

        # update the sorted slopes in place, so no single sample stalls the reader thread
        new = (t, math.log(g))
        while pts and t - pts[0][0] > p.tonic_win_s:
            old = pts.popleft()
            for q in pts:
                del slopes[bisect.bisect_left(slopes, _slope(old, q))]
        for q in pts:
            bisect.insort(slopes, _slope(q, new))
        pts.append(new)

        if t - self.since < p.tonic_win_s or not slopes:
            return
        self.level_g = math.exp(median(x for _, x in pts))
        self.trend = math.expm1(median(slopes) * 60) * 100
        d = 1 if self.trend > 0 else -1
        if abs(self.trend) >= p.tonic_open_pct_min:
            self.direction = d
        elif abs(self.trend) < p.tonic_close_pct_min or d != self.direction:
            self.direction = 0


class Detector:
    """The front door: the contact check, the phasic machine, and a Tonic alongside."""

    def __init__(self, params=None):
        self.p = params or Params()
        self.tonic = Tonic(self.p)
        self.aborted = 0            # READs thrown away because contact was lost
        self._to_idle()

    def _to_idle(self, state=IDLE):
        if getattr(self, "ev", None) is not None:
            self.aborted += 1
        if state == CANS_OFF:
            self.tonic.reset(CANS_OFF)  # contact lost: both machines start over
        self.state = state
        self.hist = deque()
        self.xs = None
        self.last_t = None
        self.ev = None
        self.floor_t = None
        self.prev = None            # (direction, t_peak) of the last closed event

    # -- public ---------------------------------------------------------------
    def feed(self, t, g):
        """One sample (seconds, µS). g=None means no contact. -> finished Event or None."""
        p = self.p
        if g is None or g <= 0 or g < (max(p.cans_on_uS, p.cans_off_uS) if self.state == CANS_OFF
                                       else p.cans_off_uS):
            self._to_idle(CANS_OFF)
            return None
        if self.state == CANS_OFF:
            self.state = IDLE                       # contact again: settle before arming
        self.tonic.feed(t, g)                       # first, so phasic sees current context
        if self.last_t is not None and t - self.last_t > p.gap_s:
            self._to_idle()
        dt = 0.0 if self.last_t is None else max(t - self.last_t, 1e-6)

        x = math.log(g)
        if self.xs is None:
            self.xs = x
        else:
            self.xs += (x - self.xs) * (1 - math.exp(-dt / p.smooth_tau_s))
        self.last_t = t
        self.hist.append((t, self.xs))
        while self.hist and t - self.hist[0][0] > HIST_S:
            self.hist.popleft()

        if self.state == IDLE:
            if self._flat(t):
                self.state = ARM
                self.floor_t = t - self.p.settle_s      # never backdate into the settling period
            return None

        pts = list(self.hist)
        if self.state == ARM:
            self._maybe_open(t, pts)
            return None
        return self._update_read(t, pts)

    @property
    def reads(self):
        """Names of the open reads: (), one of them, or both."""
        return ((TONIC_READ,) if self.tonic.state == TONIC_READ else ()) + \
               ((PHASIC_READ,) if self.state == PHASIC_READ else ())

    @property
    def slow_g(self):
        """Tonic level in µS, or None until tonic has warmed up."""
        return self.tonic.level_g

    def reset(self):
        """Forget everything: both machines and the abort count."""
        self.tonic.reset()
        self.aborted = 0
        self.ev = None                              # a reset is not an aborted READ
        self._to_idle()

    # -- internals ------------------------------------------------------------
    def _flat(self, t):
        p = self.p
        if t - self.hist[0][0] < p.settle_s:
            return False
        xs = [x for tt, x in self.hist if tt >= t - p.settle_s]
        return max(xs) - min(xs) <= math.log1p(p.flat_pct / 100)

    def _maybe_open(self, t, pts):
        p = self.p
        lo_t = max(t - p.onset_window_s, self.floor_t)
        win = [a for a in pts if a[0] >= lo_t]
        if len(win) < 2:
            return False
        hi = max(reversed(win), key=lambda a: a[1])     # latest max / min
        lo = min(reversed(win), key=lambda a: a[1])
        x = self.xs
        start = math.log1p(p.start_pct / 100)
        speed = (x - _x_at(pts, t - 1.0)) / 1.0
        floor_rate = math.log1p(p.min_rate_pct_s / 100)
        cands = []
        if x - hi[1] <= -start and speed <= -floor_rate:
            cands.append((-1, hi, hi[1] - x))
        if x - lo[1] >= start and speed >= floor_rate:
            cands.append((+1, lo, x - lo[1]))
        if not cands:
            return False
        d, (ot, ox), _ = max(cands, key=lambda c: c[2])

        since = [a for a in pts if a[0] >= ot]
        pk_t, pk_x = (min if d < 0 else max)(reversed(since), key=lambda a: a[1])
        maxr = 0.0
        for tt, xx in since:
            maxr = max(maxr, d * (xx - _x_at(pts, tt - p.rate_win_s)) / p.rate_win_s)
        rebound = bool(self.prev and d == -self.prev[0]
                       and abs(ot - self.prev[1]) <= p.rebound_gap_s)
        self.ev = dict(d=d, t0=ot, pre=ox, pk_t=pk_t, pk_x=pk_x, maxr=maxr, rebound=rebound,
                       tonic=(self.tonic.state, self.tonic.level_g, self.tonic.trend))
        self.state = PHASIC_READ
        return True

    def _update_read(self, t, pts):
        p, e = self.p, self.ev
        d = e["d"]
        if d * (self.xs - e["pk_x"]) > 0:
            e["pk_x"], e["pk_t"] = self.xs, t
        r = d * (self.xs - _x_at(pts, t - p.rate_win_s)) / p.rate_win_s
        e["maxr"] = max(e["maxr"], r)
        excursion = d * (e["pk_x"] - e["pre"])
        reversal = -d * (self.xs - e["pk_x"])
        if reversal >= p.reversal_frac * excursion:
            return self._close(t, pts, reversed_=True)
        if t - e["t0"] >= p.stall_s:
            floor_rate = math.log1p(p.min_rate_pct_s / 100)
            progress = d * (self.xs - _x_at(pts, t - p.stall_s))
            if progress < 0.5 * floor_rate * p.stall_s:
                return self._close(t, pts, reversed_=False)
        if t - e["t0"] >= p.read_timeout_s:
            return self._close(t, pts, reversed_=False)
        return None

    def flush(self):
        """End of data: close any open READ. -> Event or None."""
        if self.state != PHASIC_READ or self.last_t is None:
            return None
        return self._close(self.last_t, list(self.hist), reversed_=False)

    def _close(self, t, pts, reversed_):
        p, e = self.p, self.ev
        d = e["d"]
        pre_g, peak_g = math.exp(e["pre"]), math.exp(e["pk_x"])
        t10 = e["t0"]                                   # where it first leaves 10% of the way
        for tt, xx in pts:
            if tt >= e["t0"] and d * (xx - e["pre"]) >= 0.1 * d * (e["pk_x"] - e["pre"]):
                t10 = tt
                break
        ev = Event(direction=d, t_start=min(t10, e["pk_t"]), t_peak=e["pk_t"], t_end=t,
                   pre_g=pre_g, peak_g=peak_g,
                   amp_pct=(peak_g / pre_g - 1) * 100,
                   rate_pct_s=abs(math.exp(d * e["maxr"]) - 1) * 100,
                   rebound=e["rebound"],
                   tonic_state=e["tonic"][0], tonic_g=e["tonic"][1], tonic_pct_min=e["tonic"][2])
        self.ev = None
        self.state = ARM
        if reversed_:
            self.floor_t, self.prev = e["pk_t"], (d, e["pk_t"])
            self._maybe_open(t, pts)        # the opposite excursion may start right here
        else:
            self.floor_t, self.prev = t, None
        return ev if abs(ev.amp_pct) >= p.min_amp_pct else None


# --- profiles: params from TOML, then --set overrides -------------------------
# Precedence, lowest to highest: dataclass defaults < TOML profile < --set overrides.
BASE_DIR = Path(__file__).resolve().parent
PROFILES_DIR = BASE_DIR / "profiles"
DEFAULT_PROFILE = PROFILES_DIR / "default.elron1115.toml"
PROFILE_SUFFIX = ".elron1115.toml"


def resolve_profile(profile=None):
    """-> Path of the TOML file to use, or None for the built-in defaults.

    profile=None   -> profiles/default.elron1115.toml next to this file, if it exists, else None.
    "cans"         -> profiles/cans.elron1115.toml next to this file.
    anything else  -> treated as a path (absolute, or relative to the working directory).
    An explicitly requested profile that doesn't exist raises FileNotFoundError.
    """
    if profile is None:
        return DEFAULT_PROFILE if DEFAULT_PROFILE.is_file() else None
    prof = str(profile)
    if "/" not in prof and "\\" not in prof and not prof.endswith(".toml"):
        path = PROFILES_DIR / (prof + PROFILE_SUFFIX)
    else:
        path = Path(prof).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"profile {profile!r} not found (looked for {path})")
    return path


PROFILE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


# The GUI's choice, remembered across restarts: profiles/.active holds one profile name.
# serve.py reads it only when no --profile flag is given, and writes it only when the
# profile is picked in the GUI. Per-machine state, so it is git-ignored.
ACTIVE_FILE = PROFILES_DIR / ".active"


def read_active_profile():
    """-> the saved profile's short name, or None if there is no usable one (no file, unreadable,
    not a plain name, or the profile has been deleted)."""
    try:
        name = ACTIVE_FILE.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None
    if PROFILE_NAME_RE.fullmatch(name) and (PROFILES_DIR / (name + PROFILE_SUFFIX)).is_file():
        return name
    return None


def write_active_profile(name):
    """Save `name` to profiles/.active; a temp file and a rename, so a power cut mid-write
    can't leave a torn file. Raises OSError if profiles/ isn't writable."""
    tmp = ACTIVE_FILE.with_name(ACTIVE_FILE.name + ".tmp")
    tmp.write_text(name + "\n", encoding="utf-8")
    os.replace(tmp, ACTIVE_FILE)


def list_profiles():
    """Names (without .elron1115.toml) of the profiles in profiles/, sorted. Only plain
    names that resolve_profile() accepts as a bare name are listed."""
    try:
        files = os.listdir(PROFILES_DIR)
    except OSError:
        return []
    names = (f[:-len(PROFILE_SUFFIX)] for f in files if f.endswith(PROFILE_SUFFIX))
    return sorted(n for n in names
                  if PROFILE_NAME_RE.fullmatch(n) and (PROFILES_DIR / (n + PROFILE_SUFFIX)).is_file())


def profile_name(profile=None):
    """Short name of the profile in effect when it lives in profiles/ (what list_profiles()
    returns), else None: built-in defaults, or a TOML loaded from some other path."""
    path = resolve_profile(profile)
    if path is not None and path.parent == PROFILES_DIR and path.name.endswith(PROFILE_SUFFIX):
        return path.name[:-len(PROFILE_SUFFIX)]
    return None


def params_from_toml(path, base=None):
    """Flat TOML of overrides -> Params, applied on top of `base` (or the defaults).
    Raises ValueError on an unknown name or a non-numeric value."""
    with open(path, "rb") as fh:                    # tomllib wants binary mode
        data = tomllib.load(fh)
    p, names = base or Params(), {f.name for f in fields(Params)}
    unknown = sorted(set(data) - names)
    if unknown:
        raise ValueError(f"{path}: unknown parameter(s) {unknown}; choices: {', '.join(sorted(names))}")
    for k, v in data.items():
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError(f"{path}: {k} must be a number, got {v!r}")
        setattr(p, k, float(v))
    return p


def params_from_sets(sets, base=None):
    """["start_pct=8", "min_rate_pct_s=2"] -> Params, on top of `base` (or the defaults).
    Raises ValueError on a bad name."""
    p, names = base or Params(), {f.name for f in fields(Params)}
    for item in sets or []:
        k, _, v = item.partition("=")
        k = k.strip().lower()
        if k not in names:
            raise ValueError(f"unknown parameter {k!r}; choices: {', '.join(sorted(names))}")
        setattr(p, k, float(v))
    return p


def load_params(profile=None, sets=None):
    """The whole stack: defaults < TOML profile < --set overrides. -> Params."""
    base = Params()
    path = resolve_profile(profile)
    if path is not None:
        base = params_from_toml(path, base)
    p = params_from_sets(sets, base)
    if not (p.r_ref_ohm > 0 and p.vcc_v > 0):
        raise ValueError(f"r_ref_ohm and vcc_v must be positive (got {p.r_ref_ohm}, {p.vcc_v})")
    if not (0 < p.gain < math.inf):
        raise ValueError(f"gain must be a positive number (got {p.gain:g})")
    if p.sps not in SPS_CHOICES:
        raise ValueError(f"sps must be one of {', '.join(map(str, SPS_CHOICES))} (got {p.sps:g})")
    if not (p.hz == 0 or MIN_HZ <= p.hz <= SPS_CHOICES[-1]):
        raise ValueError(f"hz must be 0 (automatic) or {MIN_HZ:g} to {SPS_CHOICES[-1]} (got {p.hz:g})")
    return p


def add_profile_args(parser):
    """Add --profile and --set to an argparse parser; pair with params_from_args()."""
    parser.add_argument("--profile", metavar="NAME_OR_PATH",
                        help="TOML profile: a name (profiles/NAME.elron1115.toml next to elron1115.py) "
                             "or a path. Default: profiles/default.elron1115.toml")
    parser.add_argument("--set", dest="sets", action="append", metavar="NAME=VALUE",
                        help="override one parameter on top of the profile (repeatable)")


def params_from_args(args):
    return load_params(getattr(args, "profile", None), getattr(args, "sets", None))


# --- recording header: params as an SRT cue at a negative timestamp ------------
# SRT has no comment syntax, so the params ride in cue 0, placed before t=0. Negative
# timestamps aren't valid SRT: lenient parsers (and a plain text reader) cope, strict
# players may skip or choke on the cue. Tune the two constants if one does.
SRT_HEADER_START_S = -2.0
SRT_HEADER_END_S = -1.0


def _srt_ts(sec):
    sign = "-" if sec < 0 else ""
    ms = round(abs(sec) * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{sign}{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def profile_label(profile=None):
    """Human label for where params came from: the profile filename, or 'built-in defaults'."""
    path = resolve_profile(profile)
    return path.name if path else "built-in defaults"


def srt_header(params, profile=None, label=None):
    """The effective params as one SRT cue (index 0, negative timestamps), ending in a
    blank line. Write it first when a recording starts, before any real cue.

    `profile` is whatever was passed to load_params (None = default); `label` overrides
    the profile line outright (used when rebuilding a header from a crashed session's log,
    where the profile file may have changed or gone). The body is valid TOML, so it can be
    read back with tomllib after dropping the cue's first two lines.
    """
    lines = [
        "# elron1115 params",
        f"profile = {json.dumps(label if label is not None else profile_label(profile))}",
    ]
    lines += [f"{f.name} = {getattr(params, f.name)!r}" for f in fields(Params)]
    return (f"0\n{_srt_ts(SRT_HEADER_START_S)} --> {_srt_ts(SRT_HEADER_END_S)}\n"
            + "\n".join(lines) + "\n\n")