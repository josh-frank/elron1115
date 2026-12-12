#!/usr/bin/env python3
"""read.py: the cans. Everything that touches the ADS1115 over I2C, and nothing else.

serve.py hands it a callback and a clock and it calls back with one frame per sample:

    {"t": secs, "v": volts, "g": uS or None}

g is None when the input is out of range / no contact. When the I2C bus hiccups it emits
{"t": secs, "v": None, "g": None}, closes the bus, waits a second and reopens it, forever.

    import read
    read.add_args(ap)                                    # adds --bus, --addr, --sps and --hz
    args = ap.parse_args()
    params = params_from_args(args)                      # elron1115.py: profile TOML and --set
    read.resolve_rates(args, params)                     # settles sps and hz in both
    threading.Thread(target=read.run,
                     args=(publish, now, args.bus, args.addr, args.hz),
                     kwargs=dict(r_ref=params.r_ref_ohm, vcc=params.vcc_v, sps=args.sps),
                     daemon=True).start()

Two rates, easy to mix up:

    --sps  how fast the ADS1115 converts. Each conversion averages over about 1/sps seconds,
           so LOWER is quieter (and can look more stair-stepped, with less noise hiding the
           ADC counts), HIGHER is noisier and follows fast changes more closely.
           The chip only does 8, 16, 32, 64, 128, 250, 475 or 860.
    --hz   how often we read the latest conversion: the frame rate of the stream, the
           recording and the detector. Keep it at or below 90% of --sps (the chip's clock
           can run 10% slow), or some frames repeat the previous conversion.
           Automatic: the tool's usual rate, lowered if --sps is too slow for it.

Both can be set in a profile TOML as `sps` and `hz` (hz = 0.0 means automatic). What wins,
highest first: the --sps / --hz flag, --set sps=.. / hz=.., the profile, then the defaults
(128 SPS, automatic). A flag overrides EVERY profile, including ones picked in the GUI.

    serve.py                      whatever the profile says (128 SPS, 20 frames/s by default)
    serve.py --sps 16             16 SPS, 14.4 frames/s
    serve.py --sps 16 --hz 10     16 SPS, 10 frames/s

The detector's time settings are in seconds, so they need no rescaling. Its noise-sensitive
ones (flat_pct, tonic_swing_pct, tonic_turns) are NOT adjusted for you: check them if you
change --sps a lot.

r_ref and vcc (the divider's reference resistor and supply) have no default here: their one
source of truth is Params in elron1115.py, so a profile TOML can set them.

Needs smbus2 (imported at the top, so a missing install fails at launch, not silently in a thread).
"""
import sys
import time

from smbus2 import SMBus

from elron1115 import MIN_HZ, SPS_CHOICES

ADDR = 0x48                # ADS1115 default (ADDR pin to GND)
REG_CONV, REG_CONFIG = 0x00, 0x01

HZ = 20.0                  # usual frame rate (a tool may pass its own to add_args)
HEADROOM = 0.9             # read at most this fraction of --sps


def config(sps):
    """AIN0 vs GND, +/-4.096 V, continuous, comparator off, at `sps` conversions a second
    (the position of sps in SPS_CHOICES is the code for config bits 7:5)."""
    return 0x4000 | 0x0200 | 0x0000 | (SPS_CHOICES.index(sps) << 5) | 0x0003


LSB = 4.096 / 32768        # volts per count at this gain


def _hz(text):
    hz = float(text)
    if not MIN_HZ <= hz <= SPS_CHOICES[-1]:            # also rejects nan
        raise ValueError(text)
    return hz


_hz.__name__ = f"frame rate ({MIN_HZ:g} to {SPS_CHOICES[-1]})"    # argparse shows this in errors


def add_args(ap, hz=HZ):
    """Add --bus, --addr, --sps and --hz. `hz` is this tool's usual frame rate.
    Call resolve_rates(args, params) after parsing."""
    ap.set_defaults(usual_hz=hz)
    ap.add_argument("--bus", type=int, default=1, help="I2C bus number (default 1)")
    ap.add_argument("--addr", type=lambda s: int(s, 0), default=ADDR,
                    help="ADS1115 address (default 0x48)")
    ap.add_argument("--sps", type=int, choices=SPS_CHOICES, 
                    help="ADS1115 conversions per second; lower is quieter (default: from the profile)")
    ap.add_argument("--hz", type=_hz,
                    help=f"frames read per second (default: from the profile; if automatic, {hz:g}, "
                         f"or {HEADROOM * 100:.0f}%% of --sps if that is lower)")


def resolve_rates(args, params):
    """Settle the two rates: a flag wins over params (profile TOML and --set), and hz = 0 is
    automatic. Writes the result to args.sps / args.hz and back into params, so a recording's
    header states the rates actually used. Warns if hz outruns sps."""
    args.sps = int(args.sps or params.sps)
    limit = args.sps * HEADROOM
    args.hz = args.hz or params.hz or min(args.usual_hz, limit)
    if args.hz > limit:
        print(f"warning: {args.hz:g} frames/s is above {limit:g} for {args.sps} SPS; "
              "some frames will repeat the previous conversion", file=sys.stderr)
    params.sps, params.hz = float(args.sps), float(args.hz)


def run(emit, now, bus_num, addr, hz, on_error=None, *, r_ref, vcc, sps):
    """Sample forever: emit(frame) per sample, stamped with now(). Meant for a daemon thread.
    on_error(exc), if given, is called on each I2C failure (before the retry).
    r_ref (ohms) and vcc (volts) describe the divider: pass Params.r_ref_ohm and Params.vcc_v.
    hz is the frame rate and sps the chip's conversion rate (see the top of this file)."""
    cfg, period = config(sps), 1 / hz
    bus = None
    while True:
        try:
            if bus is None:
                bus = SMBus(bus_num)
                bus.write_i2c_block_data(addr, REG_CONFIG, [cfg >> 8, cfg & 0xFF])
                time.sleep(1.15 / sps + 0.005)          # let the first conversion finish
                due = time.monotonic()
            hi, lo = bus.read_i2c_block_data(addr, REG_CONV, 2)   # big-endian
            v = int.from_bytes([hi, lo], "big", signed=True) * LSB
            g = (vcc - v) / (v * r_ref) * 1e6 if 0.001 < v < vcc - 0.001 else None
            emit({"t": round(now(), 3), "v": round(v, 4),
                  "g": None if g is None else round(g, 4)})
            due += period                               # keep to a schedule, so work time doesn't add up
            wait = due - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            else:
                due = time.monotonic()                  # fell behind: carry on from here, no burst
        except OSError as e:                           # I2C hiccup: report, retry
            if on_error:
                on_error(e)
            if bus:
                bus.close()
            bus = None
            emit({"t": round(now(), 3), "v": None, "g": None})
            time.sleep(1)
