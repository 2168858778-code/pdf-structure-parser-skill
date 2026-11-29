"""Table reconstruction and figure/caption association.

Two detectors:
* **ruled/structural** -- the PDF has actual table structure PyMuPDF can read
  (`page.find_tables()`); merged cells are recovered by matching each cell rect
  against the table's column/row boundaries.
* **geometric** -- no rulings, but the text is arranged in aligned columns; the
  grid is rebuilt from line segments by clustering edges.

Every table is emitted as a grid *and* as a list of cells carrying row/col spans,
because "the row/column of this number" is the part an agent cannot recover from
a pasted Markdown table.
"""

from __future__ import annotations

import statistics
from typing import Any

from .blocks import FigureOut, TableOut
from .engines import Doc, Seg


# --------------------------------------------------------------------------- #
# structural detector
# --------------------------------------------------------------------------- #

def _cell_span(rect, col_bounds: list[float], row_bounds: list[float]) -> tuple[int, int, int, int]:
    """Map a cell rect to (row, col, rowspan, colspan)."""
    cx = (rect[0] + rect[2]) / 2.0
    cy = (rect[1] + rect[3]) / 2.0
    col = 0
    for i in range(len(col_bounds) - 1):
        if col_bounds[i] <= cx <= col_bounds[i + 1]:
            col = i
            break
    else:
        col = max(0, min(len(col_bounds) - 2, _nearest_bin(cx, col_bounds)))
    row = 0
    for i in range(len(row_bounds) - 1):
        if row_bounds[i] <= cy <= row_bounds[i + 1]:
            row = i
            break
    else:
        row = max(0, min(len(row_bounds) - 2, _nearest_bin(cy, row_bounds)))

    colspan = 1
    for i in range(col + 1, len(col_bounds) - 1):
        if rect[2] > col_bounds[i] + 2:
            colspan += 1
        else:
            break
    rowspan = 1
    for i in range(row + 1, len(row_bounds) - 1):
        if rect[3] > row_bounds[i] + 2:
            rowspan += 1
        else:
            break
    return row, col, rowspan, colspan


def _nearest_bin(v: float, bounds: list[float]) -> int:
    best, bd = 0, 1e18
    for i in range(len(bounds) - 1):
        d = abs(v - (bounds[i] + bounds[i + 1]) / 2.0)
        if d < bd:
            best, bd = i, d
    return best


def structural_tables(path: str, doc: Doc) -> list[TableOut]:
    try:
        import pymupdf
    except Exception:
        return []
    out: list[TableOut] = []
    try:
        pdf = pymupdf.open(path)
    except Exception:
        return []
    try:
        for pno in range(pdf.page_count):
            pg = pdf[pno]
            try:
                found = pg.find_tables()
            except Exception:
                continue
            for k, t in enumerate(getattr(found, "tables", []) or []):
                grid = t.extract()
                if not grid or len(grid) < 2:
                    continue
                ncols = max(len(r) for r in grid)
                if ncols < 2:
                    continue
                filled = sum(1 for r in grid for c in r if (c or "").strip())
                if filled / max(1, len(grid) * ncols) < 0.45:
                    continue
                # column / row boundaries from cell rects
                cb: list[float] = sorted({round(c[0], 1) for r in t.rows for c in r.cells if c})
                cb2: list[float] = sorted({round(c[2], 1) for r in t.rows for c in r.cells if c})
                col_bounds = sorted(set(cb + cb2))
                rb = sorted({round(c[1], 1) for r in t.rows for c in r.cells if c})
                rb2 = sorted({round(c[3], 1) for r in t.rows for c in r.cells if c})
                row_bounds = sorted(set(rb + rb2))
                if len(col_bounds) < 2:
                    col_bounds = [t.bbox[0] + i * (t.bbox[2] - t.bbox[0]) / ncols
                                  for i in range(ncols + 1)]
                if len(row_bounds) < 2:
                    row_bounds = [t.bbox[1] + i * (t.bbox[3] - t.bbox[1]) / len(grid)
                                  for i in range(len(grid) + 1)]

                cells: list[dict[str, Any]] = []
                seen: set[tuple[int, int]] = set()
                for r in t.rows:
                    for c in r.cells:
                        if not c:
                            continue
                        row, col, rs, cs = _cell_span(c, col_bounds, row_bounds)
                        if (row, col) in seen:
                            continue
                        seen.add((row, col))
                        txt = ""
                        try:
                            txt = (pg.get_textbox(pymupdf.Rect(c)) or "").strip()
                        except Exception:
                            pass
                        cells.append({
                            "row": row, "col": col, "rowspan": rs, "colspan": cs,
                            "text": " ".join(txt.split()),
                            "bbox": [round(c[0], 2), round(c[1], 2), round(c[2], 2), round(c[3], 2)],
                        })
                # fill the grid from the cells when extract() left holes
                grid2 = [["" for _ in range(ncols)] for _ in range(max(len(grid), (max((c["row"] for c in cells), default=0) + 1)))]
                for cell in cells:
                    if cell["row"] < len(grid2) and cell["col"] < ncols:
                        grid2[cell["row"]][cell["col"]] = cell["text"]
                for r_i, row in enumerate(grid):
                    for c_i, val in enumerate(row):
                        if r_i < len(grid2) and c_i < ncols and not grid2[r_i][c_i]:
                            grid2[r_i][c_i] = (val or "").strip()

                header_rows = 1 if _row_looks_header(grid2[0]) else 0
                out.append(TableOut(
                    table_id=f"p{pno + 1}t{k + 1}", page=pno + 1,
                    bbox=[round(v, 2) for v in t.bbox],
                    n_rows=len(grid2), n_cols=ncols, header_rows=header_rows,
                    grid=grid2, cells=cells, caption=None, caption_block=None,
                    continued_from=None, detector="pymupdf.find_tables", confidence=0.9,
                ))
    finally:
        pdf.close()
    return out


def _row_looks_header(row: list[str]) -> bool:
    vals = [c.strip() for c in row if c and c.strip()]
    if not vals:
        return False
    # header cells are usually short, capitalised labels rather than numbers
    numeric = sum(1 for v in vals if _is_numberish(v))
    return numeric == 0 and any(len(v) < 80 for v in vals)


def _is_numberish(v: str) -> bool:
    v = v.replace(",", "").replace("%", "").replace("±", "").replace("×", "").strip()
    if not v:
        return False
    try:
        float(v.split()[0])
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# geometric fallback
# --------------------------------------------------------------------------- #

def geometric_tables(page_segs: list[Seg], page_w: float, page_h: float,
                     page_no: int, min_rows: int = 3, min_cols: int = 3) -> list[TableOut]:
    """Rebuild a grid from aligned text without rulings.

    Only fires on blocks that are *clearly* tabular.  The default is 3 columns
    because a 2-column arrangement of short lines is far more often a numbered
    heading beside a title than a real table, and a false table is worse than a
    missed one: it silently deletes prose from the body.
    """
    segs = [s for s in page_segs if s.text.strip() and s.width < 0.6 * page_w]
    if len(segs) < min_rows * min_cols:
        return []
    segs = sorted(segs, key=lambda s: (round(s.y0, 1), s.x0))

    rows: list[list[Seg]] = []
    for s in segs:
        if rows and abs(s.y0 - rows[-1][0].y0) < max(3.0, 0.4 * (s.size or 10)):
            rows[-1].append(s)
        else:
            rows.append([s])
    cand = [r for r in rows if len(r) >= min_cols]
    if len(cand) < min_rows:
        return []

    # a table run = consecutive candidate rows with similar vertical spacing
    runs: list[list[list[Seg]]] = []
    for r in rows:
        ok = len(r) >= min_cols
        if ok and runs:
            prev = runs[-1][-1]
            gap = r[0].y0 - prev[0].y1
            if 0 <= gap < 2.5 * (r[0].size or 10):
                runs[-1].append(r)
                continue
        if ok:
            runs.append([r])

    out: list[TableOut] = []
    for run in runs:
        if len(run) < min_rows:
            continue
        lefts = [round(s.x0, 0) for r in run for s in r]
        bounds = _cluster_edges(sorted(lefts))
        if len(bounds) < min_cols + 1:
            continue
        grid: list[list[str]] = []
        cells: list[dict[str, Any]] = []
        for ri, r in enumerate(run):
            line = [""] * (len(bounds) - 1)
            for s in r:
                ci = 0
                for i in range(len(bounds) - 1):
                    if bounds[i] - 3 <= s.x0 < bounds[i + 1] - 3:
                        ci = i
                        break
                else:
                    ci = max(0, len(line) - 1)
                line[ci] = (line[ci] + " " + s.text).strip()
            grid.append(line)
            for ci, txt in enumerate(line):
                if txt:
                    cells.append({"row": ri, "col": ci, "rowspan": 1, "colspan": 1,
                                  "text": txt, "bbox": None})
        bbox = [round(min(s.x0 for s in r), 2), round(run[0][0].y0, 2),
                round(max(s.x1 for s in r), 2), round(run[-1][-1].y1, 2)]
        if not _grid_looks_tabular(grid):
            continue
        out.append(TableOut(
            table_id=f"p{page_no}t{len(out) + 1}", page=page_no, bbox=bbox,
            n_rows=len(grid), n_cols=len(bounds) - 1,
            header_rows=1 if _row_looks_header(grid[0]) else 0,
            grid=grid, cells=cells, caption=None, caption_block=None,
            continued_from=None, detector="geometric-grid", confidence=0.62,
        ))
    return out


def _cluster_edges(edges: list[float], tol: float = 6.0) -> list[float]:
    if not edges:
        return []
    out = [edges[0]]
    for e in edges[1:]:
        if e - out[-1] > tol:
            out.append(e)
    return out


def _grid_looks_tabular(grid: list[list[str]]) -> bool:
    """Reject grids whose cells read as running text rather than data."""
    cells = [c.strip() for row in grid for c in row if c and c.strip()]
    if not cells:
        return False
    if max(len(c) for c in cells) > 70:
        return False
    if len(cells) < 6:
        return False
    numeric = sum(1 for c in cells if _is_numberish(c))
    short = sum(1 for c in cells if len(c) <= 14)
    if numeric / len(cells) >= 0.15:
        return True
    if short / len(cells) >= 0.6:
        # a table where most cells are terse labels
        avg = sum(len(c) for c in cells) / len(cells)
        return avg <= 18
    return False


# --------------------------------------------------------------------------- #
# cross-page continuation
# --------------------------------------------------------------------------- #

def link_continuations(tables: list[TableOut], doc: Doc) -> list[dict[str, Any]]:
    """Detect a table that resumes on the following page."""
    notes: list[dict[str, Any]] = []
    by_page: dict[int, list[TableOut]] = {}
    for t in tables:
        by_page.setdefault(t.page, []).append(t)
    for page, tabs in by_page.items():
        if page + 1 not in by_page or page + 1 > doc.n_pages:
            continue
        h = doc.pages[page - 1].height
        for a in tabs:
            if a.bbox[3] < h * 0.68:
                continue
            for b in by_page[page + 1]:
                if b.bbox[1] > doc.pages[page].height * 0.3:
                    continue
                if b.n_cols != a.n_cols:
                    continue
                if abs(b.bbox[0] - a.bbox[0]) < 8 and abs(b.bbox[2] - a.bbox[2]) < 8:
                    b.continued_from = a.table_id
                    notes.append({
                        "kind": "table_continued",
                        "detail": f"{b.table_id} continues {a.table_id} across pages {page}->{page + 1}",
                        "page": page + 1,
                    })
    return notes


# --------------------------------------------------------------------------- #
# figures
# --------------------------------------------------------------------------- #

def figure_boxes(page, min_area_frac: float = 0.012,
                 exclude: list[list[float]] | None = None) -> list[tuple[str, list[float]]]:
    """Locate figure regions before any text is assembled.

    Diagram labels ("E[CLS] T1 ... [SEP]") are text inside a figure.  If they are
    left in the flow they become bogus headings and bogus sentences, so the
    boxes are computed first and their text is set aside.
    """
    W, H = page.width, page.height
    page_area = W * H
    cands: list[tuple[str, list[float]]] = []
    for im in page.images:
        b = im["bbox"]
        if (b[2] - b[0]) * (b[3] - b[1]) < min_area_frac * page_area:
            continue
        cands.append(("image", list(b)))
    if page.drawings:
        big = [d for d in page.drawings
               if (d["bbox"][2] - d["bbox"][0]) * (d["bbox"][3] - d["bbox"][1])
               > min_area_frac * page_area * 0.6]
        if len(big) >= 6:
            cands.append(("vector", [
                min(d["bbox"][0] for d in big), min(d["bbox"][1] for d in big),
                max(d["bbox"][2] for d in big), max(d["bbox"][3] for d in big),
            ]))

    kept: list[tuple[str, list[float]]] = []
    for kind, b in cands:
        area = (b[2] - b[0]) * (b[3] - b[1])
        if area > 0.62 * page_area:      # a page background, not a figure
            continue
        dup = False
        for kk, kb in kept:
            ix = min(b[2], kb[2]) - max(b[0], kb[0])
            iy = min(b[3], kb[3]) - max(b[1], kb[1])
            if ix > 0 and iy > 0 and (ix * iy) / max(1.0, area) > 0.5:
                dup = True
                break
        if dup:
            continue
        if exclude and any(_overlaps(b, e, 0.5) for e in exclude):
            continue
        kept.append((kind, b))
    return kept


def _overlaps(a: list[float], b: list[float], frac: float = 0.5) -> bool:
    ix = min(a[2], b[2]) - max(a[0], b[0])
    iy = min(a[3], b[3]) - max(a[1], b[1])
    if ix <= 0 or iy <= 0:
        return False
    inter = ix * iy
    return inter / max(1.0, min((a[2] - a[0]) * (a[3] - a[1]),
                               (b[2] - b[0]) * (b[3] - b[1]))) > frac


def consume_figure_text(page, boxes: list[tuple[str, list[float]]]) -> int:
    """Set aside text whose centre sits inside a figure box.

    Long segments (prose) are never consumed -- a figure does not contain a full
    sentence, and swallowing one would lose body text.
    """
    n = 0
    for s in page.segs:
        if s.consumed or not s.text.strip() or len(s.text) > 120:
            continue
        cx, cy = (s.x0 + s.x1) / 2.0, (s.y0 + s.y1) / 2.0
        for _, b in boxes:
            if b[0] - 1 <= cx <= b[2] + 1 and b[1] - 1 <= cy <= b[3] + 1:
                s.consumed = True
                s.in_table = True
                n += 1
                break
    return n


def figures(page_no: int, page, captions: list[dict[str, Any]],
            boxes: list[tuple[str, list[float]]] | None = None,
            min_area_frac: float = 0.012) -> list[FigureOut]:
    kept = boxes if boxes is not None else figure_boxes(page, min_area_frac)
    out: list[FigureOut] = []
    for k, (kind, b) in enumerate(kept):
        cap = None
        cap_i = None
        best = 1e18
        for c in captions:
            vb = c["bbox"]
            # caption must be above (within 90pt) or below (within 60pt)
            if vb[3] <= b[1] + 2:
                d = b[1] - vb[3]
                lim = 90
            elif vb[1] >= b[3] - 2:
                d = vb[1] - b[3]
                lim = 60
            else:
                continue
            if d < lim and d < best:
                best = d
                cap = c["text"]
                cap_i = c["index"]
        out.append(FigureOut(
            figure_id=f"p{page_no}f{k + 1}", page=page_no,
            bbox=[round(v, 2) for v in b],
            kind=kind, caption=cap, caption_block=cap_i,
            confidence=0.85 if cap else 0.6,
        ))
    return out
