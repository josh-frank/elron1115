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

However, more importantly, taking a bigger-picture perspective should make it clear that a truly open-source virtual meter, like an open-source internet, forces this work to remain free, whether powerful people want it that way or not. Transparency is an antiseptic. The e-meter is a powerful tool that can be used abusively and manipulatively. My hope is that making this meter available to anyone who cares to study it will help end that abuse and manipulation, or at least make it more difficult by raising awareness.

For those who don't practice scientology: electropsychometry can be terrific fun. You really don't need to endorse L. Ron Hubbard or his beliefs - or even understand them very well at all - to find enjoyment from electropsychometry. It's easy and fun to use an e-meter, and even get great reads, with just a little practice.
