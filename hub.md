# Hubbard (hub): technical definition

**Definition.** The hub is a <u>pseudo-unit of skin resistance</u> based on where a Hubbard electrometer tone arm (TA) sits with the needle at SET when the resistance across the cans is R. It's an application of the Mark V tone arm circuit law, as given in [Ralph Hilton's schematics](https://www.cs.cmu.edu/~dst/Secrets/E-Meter/Ralph_Hilton/emeterold.htm).

**Why?** It's less a real unit and more just a convenient way to use `elron1115` to mentally calculate tone arm position from an e-meter. It also happens to be true that EDA readings of around 3hub (±1hub) are especially crisp and free of jitter.

**Forward law (resistance to hub)**

```
x = R / (R + 21 250)            R in ohms, 0 ≤ x < 1
H = 0.941 + 5.559 · x           0.941 ≤ H < 6.5
```

In conductance (G in µS), the same law is:

```
H = 0.941 + 5.559 / (1 + 0.02125 · G)
```

**Inverse law (hub to resistance)**

```
R = 21 250 · (H − 0.941) / (6.5 − H)
G = 1e6 / R   µS
```

**Anchors**

| Point | Value |
|---|---|
| H = 0.941 | R = 0 (dead short) |
| H = 2 | R ≈ 5,001 Ω (the M mark) |
| H = 3 | R ≈ 12,501 Ω (the F mark) |
| H = 6.5 | R → ∞ (open circuit) |

**Table**

| hub | R (Ω) | G (µS) |
|---|---|---|
| 1.0 | 228 | 4,387 |
| 1.5 | 2,376 | 421 |
| **2.0** | **5,001** | **200** |
| 2.5 | 8,282 | 121 |
| **3.0** | **12,501** | **80.0** |
| 3.5 | 18,126 | 55.2 |
| 4.0 | 26,002 | 38.5 |
| 4.5 | 37,814 | 26.4 |
| 5.0 | 57,503 | 17.4 |
| 5.5 | 96,879 | 10.3 |
| 6.0 | 215,008 | 4.65 |

**Local scale.** The sensitivity of hub to resistance is dH / d(ln R) = 5.559 · x · (1 − x).
- It peaks at 1.39 hub per e-fold of R, at R = 21,250 Ω (H ≈ 3.72).
- It is 0.86 at 2 hub and 1.30 at 3 hub.
- It falls toward 0 at both ends, so hub is not a log unit. Equal hub steps are not equal percentage changes in R.

**Valid range.** The scale is defined for 0.941 < H < 6.5. The printed dial and the tone arm controls in `index.html` use 1–6. Readings can fall outside that, up to the 6.5 asymptote.

**Direction.** H rises with resistance, so it falls as conductance rises. A fall (resistance drops) moves H down.

**Code** (as implemented in `index.html`)

```js
const HUB_0 = 0.941, HUB_SPAN = 5.559, HUB_R = 21250;
const hubOf = g => {                       // g in µS
  if (!(g > 0)) return HUB_0 + HUB_SPAN;   // open circuit
  const R = 1e6 / g;
  return HUB_0 + HUB_SPAN * R / (R + HUB_R);
};
const hubRawToG = h => 1e6 / (HUB_R * (h - HUB_0) / (HUB_0 + HUB_SPAN - h));
```

