# Example output — real, unedited

Input: `demo.pdf`, built by `examples/make_example.py` (2 pages, invented
content, no third-party material).  Regenerate everything with
`python3 examples/run_example.py`, which also asserts every property shown
here.

## `demo.md` — reading-order Markdown

```markdown
# Thermal Drift in Piezoelectric Cantilever Calibration

*A. N. Example, B. M. Sample*

<sub>Institute of Fabricated Metrology, Example University</sub>


<!-- ===== page 1 ===== -->

<sub>— p.1 —</sub>

# Thermal Drift in Piezoelectric Cantilever Calibration

A. N. Example, B. M. Sample

Institute of Fabricated Metrology, Example University

### Abstract

This note is a synthetic fixture, not a research result. It exists so that a PDF parser can be tested against a known layout: a full-width front matter block, two columns of body text, one numbered equation and one ruled table with a merged header cell. Every number below is invented.

## 1 Introduction

Thermal drift is the dominant systematic in cantilever calibration. It is usually modelled as a linear offset in the resonance frequency over the temperature of the enclosure, which is a crude but workable approximation for a short run. The drift is measured by exciting the cantilever and tracking the amplitude peak. A slow ramp of the enclosure temperature gives a clean separation of the drift from the mechanical response of the device. Left-toright drift is indistinguishable from a genuine shift when the reference oscillator is not independently stabilised.

## 2 Method

The cantilever is driven at a fixed amplitude and its response is sampled at one hertz. The relative drift follows the calibration relation

### 2.1 Apparatus

The apparatus is a vacuum chamber with a resistive heater and a thermocouple. The thermocouple is calibrated against a fixed point at the start of every session.

$$
d f / f = k^{2}
$$

(1)


<!-- ===== page 2 ===== -->

<sub>— p.2 —</sub>

## 3 Results

**Table 1: Invented drift coefficients for three enclosures.**


*Table p2t1 (p.2, bbox=[56.0, 100.0, 539.0, 186.0], 4×4, detector=pymupdf.find_tables)*

|  | Temperature (°C) Coefficient (ppm/K) |  |  |
|---|---|---|---|
| 20 | 20 | 1.84 | 1.84 |
| 40 | 40 | 2.07 | 2.07 |
| 60 | 60 | 2.31 | 2.31 |

The coefficients above are fabricated. They are spaced so that a parser can tell which number belongs to which row after the merged header collapses two columns into one cell.

### 3.1 Discussion

A real dataset would show the same ordering but different magnitudes. The point of this fixture is the layout, not the physics.


---

<!-- coverage: 1810 chars extracted, 1700 in body, 39 in headers/footers, 0 unplaced -->
```

## `demo.anchored.md` — the same, with one comment per block

Every block is preceded by its id, page, column, bbox and role, so any sentence
can be cited back to a rectangle on a page.

```markdown
# Thermal Drift in Piezoelectric Cantilever Calibration

*A. N. Example, B. M. Sample*

<sub>Institute of Fabricated Metrology, Example University</sub>


<!-- ===== page 1 ===== -->

<sub>— p.1 —</sub>

<!-- b1 p=1 col=0 bbox=56.0,63.81,470.73,87.22 role=title lvl=1 -->
# Thermal Drift in Piezoelectric Cantilever Calibration

<!-- b2 p=1 col=0 bbox=56.0,94.42,188.61,109.09 role=authors -->
A. N. Example, B. M. Sample

<!-- b3 p=1 col=0 bbox=56.0,113.44,252.48,124.43 role=body -->
Institute of Fabricated Metrology, Example University

<!-- b4 p=1 col=0 bbox=56.0,140.23,100.62,155.38 role=abstract_heading lvl=2 -->
### Abstract

<!-- b5 p=1 col=0 bbox=56.0,155.74,515.39,199.91 role=abstract -->
This note is a synthetic fixture, not a research result. It exists so that a PDF parser can be tested against a known layout: a full-width front matter block, two columns of body text, one numbered equation and one ruled table with a merged header cell. Every number below is invented.

<!-- b6 p=1 col=0 bbox=56.0,233.8,134.83,251.5 role=heading lvl=1 -->
## 1 Introduction

<!-- b7 p=1 col=0 bbox=56.0,253.08,284.91,400.67 role=body -->
Thermal drift is the dominant systematic in cantilever calibration. It is usually modelled as a linear offset in the resonance frequency over the temperature of the enclosure, which is a crude but workable approximation for a short run. The drift is measured by exciting the cantilever and tracking the amplitude peak. A slow ramp of the enclosure temperature gives a clean separation of the drift from the mechanical response of the device. Left-toright drift is indistinguishable from a genuine shift when the reference oscillator is not independently stabilised.

<!-- b8 p=1 col=1 bbox=309.5,233.8,362.37,251.5 role=heading lvl=1 -->
## 2 Method

<!-- b9 p=1 col=1 bbox=309.5,253.08,525.06,289.07 role=body -->
The cantilever is driven at a fixed amplitude and its response is sampled at one hertz. The relative drift follows the calibration relation

<!-- b10 p=1 col=1 bbox=309.5,289.9,387.72,307.6 role=heading lvl=2 -->
### 2.1 Apparatus

<!-- b11 p=1 col=1 bbox=309.5,309.18,530.91,356.57 role=body -->
The apparatus is a vacuum chamber with a resistive heater and a thermocouple. The thermocouple is calibrated against a fixed point at the start of every session.

<!-- b12 p=1 col=1 bbox=343.5,373.25,382.34,386.3 role=formula -->
$$
d f / f = k^{2}
$$

<!-- b13 p=1 col=1 bbox=523.0,373.49,534.19,386.3 role=equation_number -->
(1)


<!-- ===== page 2 ===== -->

<sub>— p.2 —</sub>

<!-- b14 p=2 col=0 bbox=56.0,56.09,117.18,73.99 role=heading lvl=1 -->
## 3 Results

<!-- b15 p=2 col=0 bbox=56.0,77.05,245.78,88.39 role=table_caption -->
**Table 1: Invented drift coefficients for three enclosures.**


*Table p2t1 (p.2, bbox=[56.0, 100.0, 539.0, 186.0], 4×4, detector=pymupdf.find_tables)*

|  | Temperature (°C) Coefficient (ppm/K) |  |  |
|---|---|---|---|
| 20 | 20 | 1.84 | 1.84 |
| 40 | 40 | 2.07 | 2.07 |
| 60 | 60 | 2.31 | 2.31 |

<!-- b16 p=2 col=0 bbox=56.0,209.68,256.63,257.07 role=body -->
The coefficients above are fabricated. They are spaced so that a parser can tell which number belongs to which row after the merged header collapses two columns into one cell.

<!-- b17 p=2 col=1 bbox=309.5,207.8,392.17,225.5 role=heading lvl=2 -->
### 3.1 Discussion

<!-- b18 p=2 col=1 bbox=309.5,227.08,524.54,263.07 role=body -->
A real dataset would show the same ordering but different magnitudes. The point of this fixture is the layout, not the physics.


---

<!-- coverage: 1810 chars extracted, 1700 in body, 39 in headers/footers, 0 unplaced -->
```

## `tables/p2t1.csv`

```csv
,Temperature (°C) Coefficient (ppm/K),,
20,20,1.84,1.84
40,40,2.07,2.07
60,60,2.31,2.31

```