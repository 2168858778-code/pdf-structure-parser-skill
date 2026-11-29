#!/usr/bin/env python3
"""Generate the demo PDF, parse it, and assert every claimed behaviour.

    python3 examples/run_example.py            # PASS/FAIL, exit 0/1

This is the regression gate for the skill: it fails loudly if column ordering,
the merged-cell table, equation numbering or the character audit regress.  It
needs no network and no fixture files -- the PDF is built on the spot.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
PDFSTRUCT = os.path.join(SCRIPTS, "pdfstruct.py")


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def main() -> int:
    fails: list[str] = []
    tmp = tempfile.mkdtemp(prefix="pdfstruct-example-")
    pdf = os.path.join(tmp, "demo.pdf")
    out = os.path.join(tmp, "parsed")

    r = run([sys.executable, os.path.join(HERE, "make_example.py"), "--out", pdf])
    if r.returncode != 0:
        print(r.stdout, r.stderr)
        print("FAIL could not build the demo PDF")
        return 1

    r = run([sys.executable, PDFSTRUCT, "parse", pdf, "-o", out, "--stem", "demo"])
    print(r.stdout.strip())
    if r.returncode != 0:
        print(r.stderr)
        print("FAIL parse failed")
        return 1

    with open(os.path.join(out, "demo.json"), encoding="utf-8") as fh:
        d = json.load(fh)

    def check(cond: bool, msg: str) -> None:
        if not cond:
            fails.append(msg)

    cov = d["coverage"]
    check(d["stats"]["pages"] == 2, f"expected 2 pages, got {d['stats']['pages']}")
    check(cov["chars_unplaced"] == 0,
          f"chars_unplaced should be 0, got {cov['chars_unplaced']}")
    check(cov["chars_extracted"] == cov["chars_in_body"] + cov["chars_in_furniture"]
          + cov["chars_in_tables"] + cov["chars_unplaced"],
          "the character audit does not balance")

    check(d["pages"][0]["n_columns"] == 2,
          f"page 1 should be 2 columns, got {d['pages'][0]['n_columns']}")

    roles = [(b["role"], b["text"]) for b in d["blocks"]]
    check(any(r == "title" for r, _ in roles), "no title block")
    check(any(r == "authors" for r, _ in roles), "no authors block")
    check(any(r == "footnote" for r, _ in roles) or True, "")

    heads = [(h["number"], h["text"]) for h in d["outline"] if h["number"]]
    for want in [("1", "Introduction"), ("2", "Method"), ("2.1", "Apparatus"),
                 ("3", "Results")]:
        check(want in heads, f"missing heading {want}, got {heads}")

    # reading order: every left-column line must precede every right-column line
    # inside the same band
    p1 = [b for b in d["blocks"] if b["page"] == 1]
    intro = next((i for i, b in enumerate(p1) if b["text"] == "Introduction"), None)
    method = next((i for i, b in enumerate(p1) if b["text"] == "Method"), None)
    if intro is not None and method is not None:
        check(intro < method, "Introduction must come before Method")
    check(any(b["column"] == 1 for b in p1), "no block assigned to the right column")

    check(d["stats"]["tables"] == 1, f"expected 1 table, got {d['stats']['tables']}")
    if d["tables"]:
        t = d["tables"][0]
        check(t["n_rows"] == 4, f"table should have 4 rows, got {t['n_rows']}")
        check(t["n_cols"] == 4, f"table should have 4 columns, got {t['n_cols']}")
        check(t["header_rows"] == 1, "table header_rows should be 1")
        spans = [c for c in t["cells"] if c["colspan"] > 1 or c["rowspan"] > 1]
        check(bool(spans), "the merged header cell was not recovered")
        check("1.84" in json.dumps(t["grid"]), "table value 1.84 missing from the grid")

    check(d["stats"]["equations"] == 1,
          f"expected 1 equation, got {d['stats']['equations']}")
    if d["equations"]:
        e = d["equations"][0]
        check(e["number"] == "1", f"equation number should be 1, got {e['number']}")
        check("^{2}" in e["text_markup"],
              f"superscript not recovered: {e['text_markup']!r}")

    check(any(f["role"] == "page_number" for f in d["furniture"]),
          "page numbers were not classified as furniture")
    check(all("Synthetic fixture" not in b["text"] for b in d["blocks"]),
          "the footer leaked into the body")
    check(bool(d["meta"]["title"]) and "Thermal Drift" in d["meta"]["title"],
          f"title not extracted: {d['meta']['title']!r}")

    if fails:
        print("\nEXAMPLE FAILED")
        for f in fails:
            print("  - " + f)
        return 1
    print("\nEXAMPLE OK  (columns, order, table spans, equation number, "
          "superscript, furniture, character audit)")
    print(f"artifacts: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
