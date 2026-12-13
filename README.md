# `elron1115`

<small>Electropsychometry Live Read-out Node (on a 1115)</small>

## What's an electropsychometer?

An electropsychometer measures skin resistance (electricity flow), and consists of:
1. a low-voltage circuit
2. a pair of electrodes
3. a readout (meter)

Skin resistance was discovered by several physicians independently, starting in the late 19th century. The electrpsychometer was probably<a href="#notes">*</a> invented by chiropractor and engineer [Volney Mathison](https://en.wikipedia.org/wiki/Volney_Mathison) (1897-1965). It is most known for its role in auditing, the core and main practice of scientology - both created by Mathison's much-better-known colleague and onetime collaborator, L. Ron Hubbard.

## Installation/Setup

- Set up your Raspberry Pi for gadget mode and run `bash ./install.sh`
  - This installs a `.service` file like the `.example` provided, which begins streaming from a `tmux` window on startup
- Once installed, just connect/boot over USB in gadget mode and open a web browser!
  - `http://elron1115.local:8008/` on Windows
  - `http://10.*.*.1:8008/` on Mac/Linux

### Sample rates

Set `sps` and `hz` in a profile (`profiles/*.elron1115.toml`), or use the flags of the same name with `serve.py` and the curses tools in `cli/`. A flag overrides every profile, including ones picked in the GUI. The profile picked in the GUI is remembered in `profiles/.active` and used the next time `serve.py` starts (after a crash, restart or reboot); a `--profile` flag on the command line wins over it, and deleting the file goes back to `default`.

- `--sps` sets how fast the ADS1115 converts: 8, 16, 32, 64, 128 (default), 250, 475 or 860. Lower is quieter, but can look more stair-stepped. Higher is noisier and follows fast changes more closely.
- `--hz` sets how many frames a second are read, streamed and recorded. `hz = 0.0` or no setting means automatic: 20 in `serve.py` and 50 in the curses tools, lowered to 90% of `--sps` when the ADC is slower than that. Going above 90% of `--sps` repeats readings.

For example, `python3 serve.py --sps 16` runs a quiet ADC at 14.4 frames a second. The boot service picks up the default profile, so restarting it is enough after an edit.

The detector's time settings are in seconds and need no changes. If you change `--sps` a lot, check the noise-sensitive ones: `flat_pct`, `tonic_swing_pct` and `tonic_turns`.

### Tips for getting great reads

- Use a few drops of pure glycerine or other humectant on the hands to improve conductance.
- Use a computer with a plastic or insulated case. Touching a metal computer case can cause interference.
- Use a laptop running from its own battery power. Mains electricity can cause its own distinctive form of interference: visible as a distinct 'wobbling' sine wave (especially noticeable in glow mode).
- Test your board/resistor with a multimeter; don't assume the rated power/resistance is correct.

## Diagram

```
3V3 ──[100 kΩ]──┬── AIN0
                │
           (red lead)
               skin
          (black lead)
                │
               GND
```

## Why?

For those who do practice scientology: this software introduces innovations designed to make metering (particularly solo metering) much easier. I hope someday, in a more tolerant and understanding time, scientologists and their orgs will recognize how helpful these features would be for auditing: automatic TA counter, needle centering, and can-squeeze calibration, plus hands-free display modes, remote streaming and more. Furthermore, the cost and logistics savings from using a virtual meter are undeniable; the bill of materials for `elron1115` is less than US$50 even at retail.

However, more importantly, taking a bigger-picture perspective should make it clear that a truly open-source virtual meter, like an open-source internet, forces electropsychometry to remain free, whether powerful people want it that way or not. Transparency is an antiseptic. The electropsychometer is a powerful tool that can be used abusively and manipulatively, and my hope is that making this meter available to anyone who cares to study it will help end that abuse and manipulation, or at least make it more difficult by raising awareness.

For those who don't practice scientology: electropsychometry is fascinating. It's also, by its nature, invasive. And, the most well-known form, the adversarial form made so notorious by Hubbard, is controversial for good reason: susceptibility to bias, apophenia and many forms of abuse. But, practiced alone or with those you trust, electropsychometry can be terrific fun. You really don't need to endorse Hubbard or his beliefs, or even understand them very well at all, to find enjoyment from electropsychometry. It's easy to use an e-meter, and get great reads, with relatively little practice.

## Disclaimers

<small>

**Not a medical device.** `elron1115` is software for a hobbyist electronics project that measures the small amount of electricity passing through skin, called electrodermal activity (EDA), also known as galvanic skin response (GSR) or skin conductance. `elron1115` does not diagnose, treat, cure or prevent any disease or condition. Nothing it produces (readings, charts, detected events, or the session files it records) constitutes medical advice or a medical record.

**Not affiliated.** `elron1115` is maintained as an independent endeavor not affiliated with, endorsed by or sponsored by the Church of Scientology, the Religious Technology Center, or any of their affiliated organizations. The interface is inspired by a device called the electropsychometer, Hubbard Electrometer or e-meter. All names and marks referred to here belong to their respective owners; they are used for strictly descriptive purposes only, and not as a claim of any kind to any rights whatsoever.

**Build and use at your own risk.** This software is for a hobbyist electronics project. Although the circuit is low-voltage, you are responsible for building it safely. ***Always run it from a battery or an isolated supply! Never attach electrodes to anything connected to mains power!***

**No warranty.** This software is provided "as is", without any warranty of any kind.

</small>

<hr />

<div id='notes'>

<note>* This attribution does not necessarily apply for the scientology e-meter in its later developed form. Mathison filed his US patent application for an "Electropsychometer or Bioelectronic Instrument" in 1951, granted as US Patent No. 2,684,670, and [the Smithsonian Institution's National Museum of American History identifies Mathison as the inventor of the electropsychometer](https://americanhistory.si.edu/collections/object/nmah_725466), while noting Hubbard's later development and modifications for scientology use, as well as the Church of Scientology's introduction of the term 'e-meter.' </note>

</div>