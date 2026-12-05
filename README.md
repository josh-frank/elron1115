# `elron1115`

<small>Electropsychometry Live Read-out Node (on a 1115)</small>

## Installation/Setup

- Set up your Raspberry Pi for gadget mode and run `bash ./install.sh`
  - This installs a `.service` file like the template provided, which begins streaming from a `tmux` window on startup
- Once installed, just connect with USB in gadget mode, boot, and open a web browser
  - `http://elron1115.local:8008/` on Windows
  - `http://10.*.*.1:8008/` on Mac/Linux

## Diagram

```
       ┌─────────────────────────────────────────────────────────────┐
       │ Raspberry Pi Zero 2 W                                       │
       │                                                             │
       │  ┌───────────────┐                                          │
       │  │   microSD     │                                          │
       │  └───────────────┘                                          │
       │  ┌───────────────────────────────────────────────────────┐  │
       │  │ 40-pin GPIO Header                                    │  │
       │  │                                                       │  │
       │  │  [3V3] [5V]  [SDA] [SCL]  [GND] ...                   │  │
       │  └───┬─────┬─────┬─────┬──────┬──────────────────────────┘  │
       └──────┼─────┼─────┼─────┼──────┼─────────────────────────────┘
              │     │     │     │      │
              │     │     │     │      │    (I2C Bus: SDA, SCL, 3V3, GND)
              │     │     │     │      │
       ┌──────┼─────┼─────┼─────┼──────┼─────────────────────────────┐
       │      │     │     │     │      │                             │
       │  ┌───┴─────┴─────┴─────┴──────┴───┐                         │
       │  │ 40-pin GPIO Header             │                         │
       │  │                                │                         │
       │  │  ┌──────────────────────────┐  │                         │
       │  │  │ ADS1115 16-Bit ADC       │  │                         │
       │  │  │ (I2C Addr: 0x48)         │  │                         │
       │  │  │                          │  │                         │
       │  │  │  AIN0               GND  │  │                         │
       │  │  └───┬──────────────────┬───┘  │                         │
       │  │      │                  │      │                         │
       │  │      │ (Green Terminal  │      │                         │
       │  │      │  Block)          │      │                         │
       │  └──────┼──────────────────┼──────┘                         │
       │         │                  │                                │
       │         │                  │                                │
       │    ┌────┴────┐             │                                │
       │    │  100kΩ  │             │                                │
       │    │ Resistor│             │                                │
       │    └────┬────┘             │                                │
       │         │                  │                                │
       │         └──────────┬───────┘                                │
       │                    │                                        │
       │                    │  (Red/Black wires out of case)         │
       └────────────────────┼────────────────────────────────────────┘
                            │
                            │
              ┌─────────────┴─────────────┐
              │                           │
              │    Alligator Clips        │
              │    (or Finger Strap)      │
              │                           │
           ┌──┴──┐                     ┌──┴──┐
           │  +  │                     │  -  │
           └──┬──┘                     └──┬──┘
              │                           │
              │      Human Subject        │
              │      (Skin Conductance)   │
              └─────────────┬─────────────┘
                            │
                       [ Sweat / Skin ]
```