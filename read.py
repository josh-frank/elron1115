#!/usr/bin/env python3
"""read.py: the cans. Everything that touches the ADS1115 over I2C, and nothing else.

serve.py hands it a callback and a clock and it calls back with one frame per sample:

    {"t": secs, "v": volts, "g": uS or None}

g is None when the input is out of range / no contact. When the I2C bus hiccups it emits
{"t": secs, "v": None, "g": None}, closes the bus, waits a second and reopens it, forever.

    import read
    read.add_args(ap)                                    # adds --bus and --addr
    threading.Thread(target=read.run,
                     args=(publish, now, args.bus, args.addr, args.hz), daemon=True).start()

Needs smbus2 (imported at the top, so a missing install fails at launch, not silently in a thread).
"""
import time

from smbus2 import SMBus

ADDR = 0x48                # ADS1115 default (ADDR pin to GND)
REG_CONV, REG_CONFIG = 0x00, 0x01

# AIN0 vs GND, +/-4.096 V, continuous, 128 SPS, comparator off
CONFIG = 0x4000 | 0x0200 | 0x0000 | 0x0080 | 0x0003
LSB = 4.096 / 32768        # volts per count at this gain

R_REF, VCC = 100_000, 3.3


def add_args(ap):
    ap.add_argument("--bus", type=int, default=1, help="I2C bus number (default 1)")
    ap.add_argument("--addr", type=lambda s: int(s, 0), default=ADDR,
                    help="ADS1115 address (default 0x48)")


def run(emit, now, bus_num, addr, hz, on_error=None):
    """Sample forever: emit(frame) per sample, stamped with now(). Meant for a daemon thread.
    on_error(exc), if given, is called on each I2C failure (before the retry)."""
    bus = None
    while True:
        try:
            if bus is None:
                bus = SMBus(bus_num)
                bus.write_i2c_block_data(addr, REG_CONFIG, [CONFIG >> 8, CONFIG & 0xFF])
                time.sleep(0.02)
            hi, lo = bus.read_i2c_block_data(addr, REG_CONV, 2)   # big-endian
            v = int.from_bytes([hi, lo], "big", signed=True) * LSB
            g = (VCC - v) / (v * R_REF) * 1e6 if 0.001 < v < VCC - 0.001 else None
            emit({"t": round(now(), 3), "v": round(v, 4),
                  "g": None if g is None else round(g, 4)})
            time.sleep(1 / hz)
        except OSError as e:                           # I2C hiccup: report, retry
            if on_error:
                on_error(e)
            if bus:
                bus.close()
            bus = None
            emit({"t": round(now(), 3), "v": None, "g": None})
            time.sleep(1)
