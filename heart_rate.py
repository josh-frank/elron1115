#!/usr/bin/env python3
"""heart_rate.py: a pulse, fished out of the EDA trace. Same shape as the detector in
elron1115.py: feed it frames, it tells you when it has something. Standard library only.

A heartbeat leaves a tiny, sharp blip in skin conductance (the pulse squeezes the contact a
little). Often it is lost in the noise, sometimes it is plain to see, so this takes a short
sample, asks "is there a steady rhythm in here?" and answers a number or "no pulse found".
It is a hobbyist estimate (about +/-4 bpm), not a medical measurement.

    from heart_rate import HeartRate
    hr = HeartRate()                           # HeartRate(r_ref_ohm=..., vcc_v=...) if yours differ
    hr.start()                                 # the "pulse" button: sample the next 10 s
    pulse = hr.feed(frame["t"], frame["g"])    # once per frame, from the reader's thread
    if pulse: print(pulse.bpm)                 # appears when the sample closes: a Pulse
    hr.state, hr.progress                      # IDLE / SAMPLING / CANS_OFF, and 0..1 for a countdown

    from heart_rate import analyse             # or skip the state machine: lists in, a Pulse out
    pulse = analyse(ts, gs, r_ref_ohm, vcc_v)

States:
    CANS_OFF   no contact (g is None or below cans_off_uS). Leaves once g reaches cans_on_uS.
    IDLE       contact, waiting for start().
    SAMPLING   collecting window_s seconds of frames; closes with a Pulse and goes to IDLE.
Losing contact, or a gap in the frames longer than gap_s, ends a sample early with a Pulse
whose bpm is None and whose `reason` says why ("cans_off" / "gap"). start() only works in IDLE.

How it works (analyse):
  1. g (uS) is turned back into ADC counts, where the noise is the same size everywhere
     (the divider makes the same count step worth a different uS at different readings), and
     flipped so a conductance blip points up.
  2. A rolling median of median_s removes drift, breathing and the tone arm; what is left is
     the beat and the noise.
  3. A Hann-windowed spectrum is scored at every candidate rate between lo_hz and hi_hz by
     the power at f, 2f and 3f together. (A beat is a sharp blip, so it puts as much power in
     its harmonics as in its fundamental; scoring the fundamental alone often reads double.)
     snr is the best comb over the median comb; bpm is refined from the actual peaks.
  4. An autocorrelation looks for the same rhythm in the time domain: its strength `ac` at the
     beat period must be at least min_ac, and the two rates must agree within max_disagree.
  5. bpm is None, with reason "no pulse", unless snr >= min_snr, ac >= min_ac and they agree.
     The defaults were tuned on one session (~75 bpm): they accept ~80% of its 10 s windows
     and about 3% of the same windows shuffled in time (no rhythm). Tune on your own.
Rough limits: a 10 s sample holds only ~12 beats, so the line is ~15 bpm wide and bpm is good
to a few. Nothing works if the frame rate is under ~6 a second (it needs to see 3 Hz) or the
hands are moving; hold the cans firmly and still. Tune the thresholds on your own sessions.

Not thread-safe: call feed() from one thread (the reader), like Detector.
"""
import math
from dataclasses import asdict, dataclass

from elron1115 import Params

CANS_OFF, IDLE, SAMPLING = "CANS_OFF", "IDLE", "SAMPLING"
LSB_V = 4.096 / 32768        # volts per ADC count (read.py's gain)


@dataclass
class PulseParams:
    window_s: float = 10.0        # seconds of frames per sample
    lo_hz: float = 0.7            # slowest pulse we look for (42 bpm)
    hi_hz: float = 3.0            # fastest (180 bpm)
    median_s: float = 1.0         # drift removal: rolling median this long
    harmonics: int = 3            # the beat is a sharp blip, so its power sits in f, 2f, 3f together
    min_snr: float = 5.0          # that comb must stand this far over the median comb
    min_ac: float = 0.15          # autocorrelation at the beat period must be at least this
    max_disagree: float = 0.10    # spectrum vs autocorrelation, as a fraction of bpm
    gap_s: float = 1.0            # a hole in the frames this long ends the sample
    cans_off_uS: float = 0.15     # same meaning as in elron1115.Params
    cans_on_uS: float = 0.2


@dataclass
class Pulse:
    t0: float                     # first frame's time, secs
    t1: float                     # last frame's time
    bpm: float | None             # None unless a pulse was found
    q: float = 0.0                # 0..1 confidence (0 when bpm is None)
    snr: float = 0.0              # the harmonic comb over the median comb
    ac: float = 0.0               # autocorrelation strength at the beat period
    bpm_fft: float | None = None  # the two raw estimates, kept even when rejected
    bpm_ac: float | None = None
    n: int = 0                    # frames used
    reason: str = "ok"            # ok | no pulse | short | gap | cans_off

    def as_dict(self):
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def _parabola(y0, y1, y2):
    """Offset (-0.5..0.5) of the peak of a parabola through three equally spaced samples."""
    d = y0 - 2 * y1 + y2
    return 0.0 if d == 0 else max(-0.5, min(0.5, 0.5 * (y0 - y2) / d))


def _uniform(pts, dt):
    """Linear interpolation of (t, x) points onto a grid of step dt."""
    n = int((pts[-1][0] - pts[0][0]) / dt) + 1
    out, j = [], 0
    for i in range(n):
        t = pts[0][0] + i * dt
        while j < len(pts) - 2 and pts[j + 1][0] < t:
            j += 1
        (ta, xa), (tb, xb) = pts[j], pts[j + 1]
        out.append(xa + (xb - xa) * min(1.0, max(0.0, (t - ta) / (tb - ta))) if tb > ta else xa)
    return out


def analyse(ts, gs, r_ref_ohm, vcc_v, params=None):
    """ts: seconds, gs: uS (None = no contact), one pair per frame. -> a Pulse."""
    p = params or PulseParams()
    pts = [(t, g) for t, g in zip(ts, gs) if g is not None and g > 0]
    if len(pts) < 20:
        return Pulse(pts[0][0] if pts else 0.0, pts[-1][0] if pts else 0.0, None, n=len(pts), reason="short")
    t0, t1 = pts[0][0], pts[-1][0]
    gaps = max(b[0] - a[0] for a, b in zip(pts, pts[1:]))
    dt = sorted(b[0] - a[0] for a, b in zip(pts, pts[1:]))[len(pts) // 2]
    if t1 - t0 < 0.8 * p.window_s or dt <= 0:
        return Pulse(t0, t1, None, n=len(pts), reason="short")
    if gaps > p.gap_s:
        return Pulse(t0, t1, None, n=len(pts), reason="gap")
    fs = 1.0 / dt
    if fs < 2.5 * p.hi_hz:
        return Pulse(t0, t1, None, n=len(pts), reason="short")      # too slow to see the beat

    # 1. back to ADC counts, blip up
    sig = [(t, -(vcc_v / (1.0 + g * 1e-6 * r_ref_ohm)) / LSB_V) for t, g in pts]
    y = _uniform(sig, dt)
    n = len(y)

    # 2. drift out
    h = max(1, int(p.median_s * fs) // 2)
    x = [y[i] - sorted(y[max(0, i - h):i + h + 1])[(min(n, i + h + 1) - max(0, i - h)) // 2] for i in range(n)]
    m = sum(x) / n
    x = [v - m for v in x]
    var = sum(v * v for v in x)
    if var == 0:
        return Pulse(t0, t1, None, n=len(pts), reason="no pulse")

    # 3. spectrum, scored as a comb of harmonics
    w = [0.5 - 0.5 * math.cos(2 * math.pi * i / (n - 1)) for i in range(n)]
    xw = [a * b for a, b in zip(x, w)]
    step, f_min = 0.01, 0.5
    f_max = min(p.harmonics * p.hi_hz, 0.45 * fs)
    nf = int((f_max - f_min) / step) + 1
    power = []
    for k in range(nf):
        c = s = 0.0
        for i, v in enumerate(xw):
            a = 2 * math.pi * (f_min + k * step) * i * dt
            c += v * math.cos(a)
            s += v * math.sin(a)
        power.append(c * c + s * s)

    def peak(f):                  # strongest line within 0.03 Hz of f -> (power, refined Hz) or None
        j = round((f - f_min) / step)
        if j - 3 < 1 or j + 3 > nf - 2:
            return None
        j = max(range(j - 3, j + 4), key=lambda k: power[k])
        return power[j], f_min + (j + _parabola(power[j - 1], power[j], power[j + 1])) * step

    cands = [p.lo_hz + k * step for k in range(int((p.hi_hz - p.lo_hz) / step) + 1)]
    combs = []
    for f in cands:
        pk = [peak(k * f) for k in range(1, p.harmonics + 1)]
        combs.append(sum(q[0] for q in pk if q) / p.harmonics)
    best = max(range(len(combs)), key=lambda k: combs[k])
    med = sorted(combs)[len(combs) // 2] or 1e-12
    snr = combs[best] / med
    lines = [(k, peak(k * cands[best])) for k in range(1, p.harmonics + 1)]
    lines = [(k, q) for k, q in lines if q]
    bpm_fft = 60.0 * sum(q[0] * q[1] / k for k, q in lines) / sum(q[0] for k, q in lines)

    # 4. autocorrelation
    lo_lag, hi_lag = max(1, int(fs / p.hi_hz)), min(n - 2, int(math.ceil(fs / p.lo_hz)))
    r = [sum(x[i] * x[i + L] for i in range(n - L)) / var for L in range(hi_lag + 2)]
    L0 = max(range(lo_lag, hi_lag + 1), key=lambda L: r[L])
    bpm_ac = 60.0 * fs / (L0 + _parabola(r[L0 - 1], r[L0], r[L0 + 1]))

    # 5. verdict
    agree = abs(bpm_fft - bpm_ac) <= p.max_disagree * bpm_fft
    ok = snr >= p.min_snr and r[L0] >= p.min_ac and agree
    q = 0.0
    if ok:
        q = 0.5 * min(1.0, snr / (2 * p.min_snr)) + 0.5 * min(1.0, r[L0] / 0.4)
    return Pulse(t0, t1, bpm_fft if ok else None, q, snr, r[L0], bpm_fft, bpm_ac, len(pts),
                 "ok" if ok else "no pulse")


class HeartRate:
    def __init__(self, params=None, r_ref_ohm=None, vcc_v=None):
        cal = Params()
        self.p = params or PulseParams()
        self.r_ref = r_ref_ohm if r_ref_ohm is not None else cal.r_ref_ohm
        self.vcc = vcc_v if vcc_v is not None else cal.vcc_v
        self.reset()

    def reset(self):
        self.state = CANS_OFF
        self._pts = []
        self._last = None

    @property
    def progress(self):
        """0..1 through the current sample (0 when not sampling)."""
        if self.state != SAMPLING or not self._pts:
            return 0.0
        return min(1.0, (self._pts[-1][0] - self._pts[0][0]) / self.p.window_s)

    def start(self):
        """Begin a sample at the next frame. False (and nothing happens) unless IDLE."""
        if self.state != IDLE:
            return False
        self.state, self._pts = SAMPLING, []
        return True

    def cancel(self):
        """Drop a sample in progress, with no result."""
        if self.state == SAMPLING:
            self.state, self._pts = IDLE, []

    def _abort(self, reason):
        pts, self._pts = self._pts, []
        return Pulse(pts[0][0] if pts else 0.0, pts[-1][0] if pts else 0.0, None, n=len(pts), reason=reason)

    def feed(self, t, g):
        """One frame. -> a Pulse when a sample closes (or is cut short), else None."""
        p = self.p
        off = g is None or g < (p.cans_on_uS if self.state == CANS_OFF else p.cans_off_uS)
        if off:
            ev = self._abort("cans_off") if self.state == SAMPLING else None
            self.state, self._last = CANS_OFF, None
            return ev
        if self.state == CANS_OFF:
            self.state = IDLE
        prev, self._last = self._last, t
        if self.state != SAMPLING:
            return None
        if prev is not None and t - prev > p.gap_s:
            self.state = IDLE
            return self._abort("gap")
        self._pts.append((t, g))
        if t - self._pts[0][0] < p.window_s:
            return None
        ts, gs = zip(*self._pts)
        self.state, self._pts = IDLE, []
        return analyse(ts, gs, self.r_ref, self.vcc, p)
