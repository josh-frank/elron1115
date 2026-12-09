# `elron1115`

<small>Electropsychometry Live Read-out Node (on a 1115)</small>

## Installation/Setup

- Set up your Raspberry Pi for gadget mode and run `bash ./install.sh`
  - This installs a `.service` file like the `.example` provided, which begins streaming from a `tmux` window on startup
- Once installed, just connect/boot over USB in gadget mode and open a web browser!
  - `http://elron1115.local:8008/` on Windows
  - `http://10.*.*.1:8008/` on Mac/Linux
  - Board quality varies considerably: allow 60sec and reboot if necessary.

### Tips for getting great reads

- Use a few drops of pure glycerine or other humectant on the hands to improve conductance.
- Use a computer with a plastic or insulated case. Touching a metal computer case can cause interference.
- Use a laptop running from its own battery power. Mains electricity can cause its own distinctive form of interference: visible as a distinct 50-60hz 'wobble' (especially noticeable in glow mode).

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

For those who do practice scientology, this software introduces innovations designed to make metering (particularly solo metering) much easier. I hope someday, in a more tolerant and understanding time, scientologists and their orgs will recognize how helpful these features would be for auditing: automatic TA counter, needle centering, and can-squeeze calibration, plus hands-free display modes, remote streaming and more. Furthermore, the cost and logistics savings from using a virtual meter are undeniable; the bill of materials for `elron1115` is less than US$50 even at retail.

However, more importantly, taking a bigger-picture perspective should make it clear that a truly open-source virtual meter, like an open-source internet, forces this work to remain free, whether powerful people want it that way or not. Transparency is an antiseptic. The e-meter is a powerful tool that can be used abusively and manipulatively, and my hope is that making this meter available to anyone who cares to study it will help end that abuse and manipulation, or at least make it more difficult by raising awareness.

For those who don't practice scientology: electropsychometry is, by its nature, invasive, and the adversarial form, made so notorious by L. Ron Hubbard, is controversial for its susceptibility to bias, apophenia and many forms of abuse. But, practiced alone or with those you trust, it can be fascinating and terrific fun. You really don't need to endorse L. Ron Hubbard or his beliefs, or even understand them very well at all, to find enjoyment from electropsychometry. It's easy to use an e-meter, and get great reads, with relatively little practice.

## Disclaimers

<small>

**Not a medical device.** `elron1115` is software for a hobbyist electronics project that measures the small amount of electricity that passes through skin. This is called electrodermal activity (EDA), also known as galvanic skin response (GSR) or skin conductance. `elron1115` does not diagnose, treat, cure or prevent any disease or condition. Nothing it produces (readings, charts, detected events, or the session files it records) constitutes medical advice or a medical record.

**Not affiliated.** `elron1115` is maintained as an independent endeavor not affiliated with, endorsed by or sponsored by the Church of Scientology, the Religious Technology Center, or any of their affiliated organizations. The interface is inspired by a device called the electropsychometer, Hubbard Electrometer or e-meter. All names and marks referred to here belong to their respective owners; they are used for strictly descriptive purposes only, and not as a claim of any kind to any rights whatsoever.

**Build and use at your own risk.** This software is for a hobbyist electronics project. Although the circuit is low-voltage, you are responsible for building it safely. ***Always run it from a battery or an isolated supply! Never attach electrodes to anything connected to mains power!***

**No warranty.** This software is provided "as is", without any warranty of any kind.

</small>