# `elron1115`

<small>Electropsychometry Live Read-out Node (on a 1115)</small>

## What's an electropsychometer?

An electropsychometer measures skin resistance (electricity flow), and consists of:
1. a low-voltage circuit
2. a pair of electrodes
3. a readout (meter)

Skin resistance, also called electrodermal activity (EDA), was discovered by several physicians independently starting in the late 19th century. The electropsychometer was probably<a href="#notes">*</a> invented by chiropractor and engineer [Volney Mathison](https://en.wikipedia.org/wiki/Volney_Mathison) (1897-1965). However, it is most known for its role in auditing, the core and main practice of scientology - both created by Mathison's much-better-known colleague and onetime collaborator, author L. Ron Hubbard.

A link between skin resistance and thought/stress/arousal was proposed almost as soon as it was discovered. As a result, EDA has acquired a social context very different from its nominal purpose. This context is supported by much anecdotal evidence, hype and money, but rather little hard evidence; so, even though skin conductance/resistance is very real and *not* quackery/pseudoscience, in its current form/use it's been compared to a high-tech Ouija board.

E-meters were historically rather expensive and (before eBay) hard to find. My hope is that making a low-cost open-source e-meter available will help us get closer to the truth of what this signal really means.

## Hardware

Parts: a Raspberry Pi with I2C, an ADS1115 breakout, a 100 kΩ reference resistor (1% or better; measure it), two electrodes ("cans") and leads. Run it from a battery or an isolated supply.

| ADS1115 | Raspberry Pi / circuit |
| --- | --- |
| VDD | 3V3 (pin 1) |
| GND | GND (pin 6) |
| SDA | GPIO 2 / SDA (pin 3) |
| SCL | GPIO 3 / SCL (pin 5) |
| ADDR | GND (I2C address `0x48`, the default; use `--addr` if you wire it differently) |
| AIN0 | midpoint of the divider below |

```
3V3 ──[100 kΩ]──┬── AIN0
                │
           (red lead)
               skin
          (black lead)
                │
               GND
```

**How a reading is made.** `read.py` runs the ADS1115 continuously on AIN0 vs GND at ±4.096 V (125 µV per count). The skin and the reference resistor form a voltage divider, so with `v` the voltage at AIN0:

```
G (µS) = (vcc - v) / (v · r_ref) · 10⁶          R (Ω) = 1 / G
```

`vcc` and `r_ref` come from the profile (`vcc_v`, `r_ref_ohm`), so measure both and set them. `G` is `null` (no contact) when `v` is within 1 mV of either rail. The same conversion drives every display unit: µS, nS, resistance, and "hub" (see [hub.md](hub.md)).

Check the wiring before anything else: `i2cdetect -y 1` should show `48`.

## Installation/Setup

- Set up your Raspberry Pi for gadget mode and run `bash ./install.sh`
  - This installs a `.service` file like the `.example` provided, which begins streaming from a `tmux` window on startup
- Once installed, just connect/boot over USB in gadget mode and open a web browser!
  - `https://elron1115.local:8008/` on Windows
  - `https://10.*.*.1:8008/` on Mac/Linux
- For HTTPS (needed for audio recording), run `./make-cert.sh elron@elron1115.local` on **your computer**, not the Pi (needs [mkcert](https://github.com/FiloSottile/mkcert); Git Bash on Windows; LibreWolf users may need to import `rootCA.pem` by hand), then browse to `https://elron1115.local:8008/` or `https://10.*.*.1:8008/`

`install.sh` installs `tmux`, `i2c-tools` and `python3-venv`, enables I2C, adds you to the `i2c` group, creates `.venv` with `smbus2` (Python 3.11+ is required for `tomllib`), writes the systemd unit, and adds a sudoers rule so the GUI's "shut down pi" button can power off. Reboot afterwards.

Day to day:

```
tmux attach -t elron1115            # watch the server's output (Ctrl-b d to leave it running)
sudo systemctl restart elron1115    # after editing a profile or code (saves any recording first)
sudo systemctl stop elron1115       # stop it, e.g. to run serve.py by hand
python3 serve.py --port 8008 --sps 64 --no-record    # by hand: see the flags below
```

`serve.py` flags: `--host` (default `0.0.0.0`), `--port` (8008), `--outdir` (`sessions/`), `--origin` (CORS origin for the stream, default `*`), `--no-record` (don't start recording at launch), `--compress none|gz|xz` (the service uses `gz`), `--profile`, `--set NAME=VALUE`, plus `--bus`, `--addr`, `--sps`, `--hz` for the ADC. Run `python3 serve.py -h` for the full list.

### Sample rates

Set `sps` and `hz` in a profile (`profiles/*.elron1115.toml`), or use the flags of the same name with `serve.py` and the curses tools in `cli/`. A flag overrides every profile, including ones picked in the GUI. The profile picked in the GUI is remembered in `profiles/.active` and used the next time `serve.py` starts (after a crash, restart or reboot); a `--profile` flag on the command line wins over it, and deleting the file goes back to `default`.

- `--sps` sets how fast the ADS1115 converts: 8, 16, 32, 64, 128 (default), 250, 475 or 860. Lower is quieter, but can look more stair-stepped. Higher is noisier and follows fast changes more closely.
- `--hz` sets how many frames a second are read, streamed and recorded. `hz = 0.0` or no setting means automatic: 20 in `serve.py` and 50 in the curses tools, lowered to 90% of `--sps` when the ADC is slower than that. Going above 90% of `--sps` repeats readings.

For example, `python3 serve.py --sps 16` runs a quiet ADC at 14.4 frames a second. The boot service picks up the default profile, so restarting it is enough after an edit.

The detector's time settings are in seconds and need no changes. If you change `--sps` a lot, check the noise-sensitive ones: `flat_pct`, `tonic_swing_pct` and `tonic_turns`.

### Profiles

A profile is a flat TOML file of numbers, `profiles/NAME.elron1115.toml`. Every key is a field of `Params` in `elron1115.py`; omitted keys use the defaults, and an unknown key or non-number is an error. Values are floats (`2.0`, not `2`). `default.elron1115.toml` documents every key. The groups:

- **calibration:** `r_ref_ohm`, `vcc_v`. Use a multimeter.
- **rates:** `sps`, `hz` (above).
- **display:** `gain` scales needle sensitivity in `index.html` only.
- **setup-dependent:** `smooth_tau_s`, `flat_pct`, `min_rate_pct_s`, `rate_win_s`, `gap_s`, `slow_tau_s`: noise floor and electrode contact.
- **dynamics / events:** `settle_s`, `start_pct`, `min_amp_pct`, `reversal_frac`, `stall_s` and friends: what counts as a READ.
- **cans:** `cans_off_uS` and `cans_on_uS` set the contact thresholds (with hysteresis).
- **tonic:** the `tonic_*` keys control the TA (tonic) trend counter.

Precedence, lowest to highest: built-in defaults, the TOML profile, `--set NAME=VALUE`, then the `--sps` / `--hz` flags. To make a new profile, copy `default.elron1115.toml` to `profiles/cans.elron1115.toml`, edit it, and pick it from the GUI's **profile** dropdown (or `--profile cans`). Picking one saves any recording and restarts the server with it; the choice is remembered in `profiles/.active`. Each recording stores the params it used in its first cue, so a session can be reproduced. `tuner.html` in the repo root is a page for tuning profile values.

### Using it

- `/` is the GUI; `/vintage/` lists the older meter faces (`/mkv`, `/mkvii`, `/hm4`); `/editor` crops and edits saved sessions; `/tuner` edits and saves profiles.
  - in [`/games/*`](games/games.md) are games/puzzles: one (a flappybird clone) for testing meter hardware, several others designed to create reads by provoking autonomic nervous system arousal - Zener cards, arithmetic problems, tests of memory, reflexes, response time, etc.
- `python3 cli/preflight.py` (with `serve.py` running) is a 25-second "am I in good shape to meter?" check: contact, rest, then squeeze. Exit code 0 is YES, 1 MAYBE, 2 NO. `--sim good|weak|noisy|dry|open` runs it with no hardware.
- `cli/curses-meter.py` and `cli/curses-polygram.py` are terminal meters that talk to the ADC directly; they work over plain SSH.
- **Recording** starts at launch unless `--no-record`. Samples go to `sessions/<timestamp>.raw.csv` first, synced about once a second, so a power cut loses only the last moments; a leftover `.raw.csv` is converted at the next start. The finished `.srt` has one cue per sample (µS, or `OPEN` for no contact); `.srt.gz` files open with `zcat` / `zless`.

The HTTP API (same machine or SSH tunnel; the state-changing routes refuse other origins):

| Route | What |
| --- | --- |
| `GET /stream` | Server-Sent Events: samples `{t, v, g, s, ts, tr, td}`, plus `rec`, `state` and `ev` events. `curl -N https://elron1115.local:8008/stream` |
| `POST /record/start`, `/record/stop` | start or stop recording (idempotent) |
| `GET /profiles`, `POST /profile` | list profiles; switch (`{"name": "cans"}`) |
| `GET /sessions`, `GET /sessions/X` | list or download saved sessions |
| `POST /shutdown` | save, then power off the Pi |

The docstring at the top of `serve.py` is the full reference.

### Tips for getting great reads

- Use a few drops of pure glycerine or other humectant on the hands to improve conductance.
- Use a computer with a plastic or insulated case. Touching a metal computer case can cause interference.
- Use a laptop running from its own battery power. Mains electricity can cause its own distinctive form of interference: visible as a distinct 'wobbling' sine wave (especially noticeable in glow mode).
- Test your board/resistor with a multimeter; don't assume the rated power/resistance is correct.

### Troubleshooting

- **Page won't load / "stream lost":** check `tmux attach -t elron1115`. The server restarts itself two seconds after a crash, and the traceback will be there.
- **I2C errors, or readings stay empty:** `i2cdetect -y 1` should show `48`. Recheck SDA/SCL, `ADDR`, and that I2C is enabled (`sudo raspi-config nonint do_i2c 0`). After a bus error the reader reopens the bus every second by itself.
- **Always "no contact" or pinned at the top:** the reading is out of the usable range. Check the resistor, the leads, and that both electrodes touch skin.
- **Numbers are off by a constant factor:** `r_ref_ohm` or `vcc_v` don't match your actual parts; measure them.
- **Noisy trace:** see the tips below, then try a lower `--sps` and re-check the noise-sensitive settings.

## Why?

For those who do practice scientology: this software introduces innovations designed to make metering (particularly solo metering) much easier. I hope someday, in a more tolerant and understanding time, scientologists and their orgs will recognize how helpful these features would be for auditing: automatic TA counter, needle centering, and can-squeeze calibration, plus hands-free display modes, remote streaming and more. Furthermore, the cost and logistics savings from using a virtual meter are undeniable; the bill of materials for `elron1115` is less than US$50 even at retail.

However, more importantly, taking a bigger-picture perspective should make it clear that a truly open-source virtual meter, like an open-source internet, forces electropsychometry to remain free, whether powerful people want it that way or not. Transparency is an antiseptic. The electropsychometer is a powerful tool that can be used abusively and manipulatively, and my hope is that making this meter available to anyone who cares to study it will help end that abuse and manipulation, or at least make it more difficult by raising awareness.

For those who don't practice scientology: electropsychometry is fascinating. It's also, by its nature, invasive. And, the most well-known form, the adversarial form made so notorious by Hubbard, is controversial for good reason: susceptibility to bias, apophenia and many forms of abuse. But, practiced alone or with those you trust, electropsychometry can be terrific fun. You really don't need to endorse Hubbard or his beliefs, or even understand them very well at all, to find enjoyment from electropsychometry. It's easy to use an e-meter, and get great reads, with relatively little practice.

## Disclaimers

<small>

**Not a medical device.** `elron1115` is software for a hobbyist electronics project that measures the small amount of electricity passing through skin, called electrodermal activity (EDA), also known as galvanic skin response (GSR) or skin conductance. `elron1115` does not diagnose, treat, cure or prevent any disease or condition. Nothing it produces (readings, charts, detected events, or the session files it records) constitutes medical advice or a medical record.

**Not affiliated.** `elron1115` is maintained as an independent endeavor not affiliated with, endorsed by or sponsored by the Church of Scientology, the Religious Technology Center, or any of their affiliated organizations. The interface is inspired by a device called the electropsychometer, Hubbard Electrometer or e-meter. All names and marks referred to here belong to their respective owners; they are used for strictly descriptive purposes only, and not as a claim of any kind to any rights whatsoever.

**Build and use at your own risk.** This software is for a hobbyist electronics project. Although the circuit is low-voltage, you are responsible for building it safely. ***Always run it from a battery or an isolated supply! Never attach electrodes to anything connected to mains power!***

**No claims made.** `elron1115` measures electrodermal activity. Whether it measures thoughts, truth, deception, memories, emotional significance, agreement, or anything else at all is simply unknown. Claiming to know for sure that it measures those things would be a mistake or a lie.

**No warranty.** This software is provided "as is", without any warranty of any kind.

</small>

<hr />

<div id='notes'>

<note>* This attribution does not necessarily apply for the scientology e-meter in its later developed form. Mathison filed his US patent application for an "Electropsychometer or Bioelectronic Instrument" in 1951, granted as US Patent No. 2,684,670, and [the Smithsonian Institution's National Museum of American History identifies Mathison as the inventor of the electropsychometer](https://americanhistory.si.edu/collections/object/nmah_725466), while noting Hubbard's later development and modifications for scientology use, as well as the Church of Scientology's introduction of the term 'e-meter.' </note>

</div>