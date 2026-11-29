#!/usr/bin/env python3
"""Build a small two-column demo PDF and check that the parser handles it.

The document is invented (a calibration note, not a real paper) so it can be
committed to a repository and used as a regression fixture: every hard layout
feature this skill claims to handle is present exactly once.

    python3 examples/make_example.py --out /tmp/demo.pdf
    python3 "$SKILL_DIR/scripts/pdfstruct.py" parse /tmp/demo.pdf -o /tmp/demo
    python3 examples/run_example.py            # generate + parse + assert

Features exercised
------------------
* full-width title / authors / abstract above a two-column body  (band split)
* two columns with a real gutter                                   (column detection)
* section numbers set in their own text run, 2 pt below the title   (fragment merge)
* a numbered display equation with a superscript                    (equation + markup)
* a ruled table with one merged header cell spanning two columns    (row/col spans)
* a running footer with a page number                              (furniture)
* a bold heading set at body size (ACM/IEEE style)                  (bold-run split)
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))

W, H = 595.0, 842.0
LEFT, RIGHT = 56.0, 539.0
COL_GAP = 24.0
COL_W = (RIGHT - LEFT - COL_GAP) / 2.0
COL2_X = LEFT + COL_W + COL_GAP

TITLE = "Thermal Drift in Piezoelectric Cantilever Calibration"
AUTHORS = "A. N. Example, B. M. Sample"
AFFIL = "Institute of Fabricated Metrology, Example University"
ABSTRACT = (
    "This note is a synthetic fixture, not a research result. It exists so that a "
    "PDF parser can be tested against a known layout: a full-width front matter "
    "block, two columns of body text, one numbered equation and one ruled table "
    "with a merged header cell. Every number below is invented."
)

LEFT_PARA = [
    ("1", "Introduction", True),
    (None,
     "Thermal drift is the dominant systematic in cantilever calibration. It is "
     "usually modelled as a linear offset in the resonance frequency over the "
     "temperature of the enclosure, which is a crude but workable approximation "
     "for a short run.", False),
    (None,
     "The drift is measured by exciting the cantilever and tracking the amplitude "
     "peak. A slow ramp of the enclosure temperature gives a clean separation of "
     "the drift from the mechanical response of the device.", False),
    (None,
     "Left-to-right drift is indistinguishable from a genuine shift when the "
     "reference oscillator is not independently stabilised.", False),
]

RIGHT_PARA = [
    ("2", "Method", True),
    (None,
     "The cantilever is driven at a fixed amplitude and its response is sampled at "
     "one hertz. The relative drift follows the calibration relation", False),
    ("2.1", "Apparatus", True),
    (None,
     "The apparatus is a vacuum chamber with a resistive heater and a "
     "thermocouple. The thermocouple is calibrated against a fixed point at the "
     "start of every session.", False),
]


def build(path: str) -> None:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=W, height=H)

    # ---- front matter, full width --------------------------------------- #
    page.insert_text((LEFT, 82), TITLE, fontsize=17, fontname="hebo")
    page.insert_text((LEFT, 106), AUTHORS, fontsize=11, fontname="tiro")
    page.insert_text((LEFT, 122), AFFIL, fontsize=9, fontname="tiit")
    page.insert_text((LEFT, 152), "Abstract", fontsize=11, fontname="hebo")
    _wrap(page, ABSTRACT, LEFT, 168, RIGHT - LEFT, 11.4, 9.5)

    # ---- two-column body ------------------------------------------------- #
    y = 246.0
    y = _column(page, LEFT_PARA, LEFT, y, COL_W, size=9.6, leading=11.4)

    yr = 246.0
    yr = _column(page, RIGHT_PARA, COL2_X, yr, COL_W, size=9.6, leading=11.4)

    # ---- numbered equation in the right column --------------------------- #
    eq_y = yr + 14
    ex = COL2_X + 34
    page.insert_text((ex, eq_y), "d f / f = ", fontsize=9.6, fontname="tiro")
    x2 = ex + pymupdf.get_text_length("d f / f = ", fontsize=9.6, fontname="tiro")
    page.insert_text((x2, eq_y), "k", fontsize=9.6, fontname="tiit")
    x3 = x2 + pymupdf.get_text_length("k", fontsize=9.6, fontname="tiit")
    # superscript: smaller, raised
    page.insert_text((x3, eq_y - 3.4), "2", fontsize=6.6, fontname="tiro")
    page.insert_text((RIGHT - 16, eq_y), "(1)", fontsize=9.6, fontname="tiro")

    # ---- footer ---------------------------------------------------------- #
    page.insert_text((LEFT, H - 40), "Synthetic fixture - not a real result", fontsize=8)
    page.insert_text((W / 2 - 3, H - 40), "1", fontsize=9)

    # ---- page 2: wide ruled table with a merged header cell --------------- #
    p2 = doc.new_page(width=W, height=H)
    p2.insert_text((LEFT, 70), "3", fontsize=13, fontname="hebo")
    nx = LEFT + pymupdf.get_text_length("3", fontsize=13, fontname="hebo") + 7
    p2.insert_text((nx, 70), "Results", fontsize=13, fontname="hebo")
    p2.insert_text((LEFT, 86), "Table 1: Invented drift coefficients for three "
                               "enclosures.", fontsize=8.5, fontname="tiro")

    top = 100.0
    rows = [26.0, 20.0, 20.0, 20.0]
    col_edges = [LEFT + i * (RIGHT - LEFT) / 4.0 for i in range(5)]
    ys = [top]
    for r in rows:
        ys.append(ys[-1] + r)

    for yy in ys:                                   # horizontal rulings
        p2.draw_line((LEFT, yy), (RIGHT, yy), width=0.7)
    for i, xx in enumerate(col_edges):              # vertical rulings
        if i in (0, 4):
            p2.draw_line((xx, top), (xx, ys[-1]), width=0.7)
        elif i == 2:
            p2.draw_line((xx, ys[1]), (xx, ys[-1]), width=0.7)   # merged header
        else:
            p2.draw_line((xx, top), (xx, ys[-1]), width=0.7)

    p2.insert_text((col_edges[1] + 6, ys[0] + 17), "Temperature (°C)", fontsize=9)
    p2.insert_text((col_edges[2] + 6, ys[0] + 17), "Coefficient (ppm/K)", fontsize=9)
    body_rows = [
        ("20", "1.84"),
        ("40", "2.07"),
        ("60", "2.31"),
    ]
    for i, (t, c) in enumerate(body_rows):
        yy = ys[i + 1] + 14
        p2.insert_text((col_edges[0] + 10, yy), t, fontsize=9)
        p2.insert_text((col_edges[1] + 10, yy), t, fontsize=9)
        p2.insert_text((col_edges[2] + 10, yy), c, fontsize=9)
        p2.insert_text((col_edges[3] + 10, yy), c, fontsize=9)

    y2 = ys[-1] + 34
    _column(p2, [(None,
                  "The coefficients above are fabricated. They are spaced so that a "
                  "parser can tell which number belongs to which row after the "
                  "merged header collapses two columns into one cell. A second "
                  "paragraph is added here so that the page has enough body text "
                  "in each column for the gutter to be measurable, which is the "
                  "condition a real page always meets and a two-line fixture does "
                  "not.", False)],
            LEFT, y2, COL_W, size=9.6, leading=11.4)
    y3 = ys[-1] + 34
    _column(p2, [("3.1", "Discussion", True),
                 (None,
                  "A real dataset would show the same ordering but different "
                  "magnitudes. The point of this fixture is the layout, not the "
                  "physics. The ordering of the rows is what a parser has to "
                  "recover, and the merged header is what makes that hard: two "
                  "printed columns of values collapse into one logical column, so "
                  "the cell text has to carry the span rather than the geometry "
                  "alone.", False)],
            COL2_X, y3, COL_W, size=9.6, leading=11.4)

    p2.insert_text((W / 2 - 3, H - 40), "2", fontsize=9)
    doc.save(path)
    doc.close()


def _column(page, items, x, y, width, size=9.6, leading=11.4):
    import pymupdf

    for num, text, is_head in items:
        if is_head:
            nx = x
            if num is not None:
                # number in its own run, 2 pt lower than the title: the LaTeX split
                page.insert_text((x, y + 2.0), num, fontsize=11.4, fontname="hebo")
                nx = x + pymupdf.get_text_length(num, fontsize=11.4, fontname="hebo") + 6
            page.insert_text((nx, y), text, fontsize=11.4, fontname="hebo")
            y += leading + 6
        else:
            y = _wrap(page, text, x, y, width, size, leading)
            y += 4.5
    return y


def _wrap(page, text, x, y, width, size, leading):
    import pymupdf

    words = text.split()
    line: list[str] = []
    for w in words:
        cand = " ".join(line + [w])
        if pymupdf.get_text_length(cand, fontsize=size) > width and line:
            page.insert_text((x, y), " ".join(line), fontsize=size)
            y += leading
            line = [w]
        else:
            line.append(w)
    if line:
        page.insert_text((x, y), " ".join(line), fontsize=size)
        y += leading
    return y


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "demo.pdf"))
    a = ap.parse_args()
    build(a.out)
    print(f"wrote {a.out}")
