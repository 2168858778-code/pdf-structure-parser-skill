"""Layout analysis: page furniture, column detection, banded reading order.

The two failures this module exists to prevent
------------------------------------------------
1. **Column bleed** -- text from the right column landing inside a left-column
   sentence.  Caused by treating the PDF's content order (or a naive
   top-to-bottom sort) as reading order.
2. **Furniture in the body** -- running heads, footers, page numbers, arXiv
   stamps and copyright lines spliced into paragraphs.

Approach
--------
* Furniture is detected *across pages* first (a template that repeats), which is
  how a human spots it, and only then inside a page (page-number regex, isolated
  sliver at the very top/bottom).
* Columns come from an occupancy raster: column gutters are the narrow vertical
  bands with almost no ink.  Validating with "how many segments actually *cross*
  this band" makes ragged-right text hard to mistake for a gutter.
* Reading order is then banded: full-width items (title, abstract, wide table)
  act as separators; between them each column is consumed top to bottom.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .engines import Doc, Page, Seg

# --------------------------------------------------------------------------- #
# patterns
# --------------------------------------------------------------------------- #

PAGE_NUM_PATTERNS = [
    re.compile(r"^\s*[-–—\[(]?\s*\d{1,4}\s*[-–—\])]?\s*$"),
    re.compile(r"^\s*page\s+\d+\s*(of\s*\d+)?\s*$", re.I),
    re.compile(r"^\s*\d+\s*/\s*\d+\s*$"),
    re.compile(r"^\s*[ivxlcdm]{1,7}\s*$", re.I),
    re.compile(r"^\s*[-–—]\s*\d+\s*[-–—]\s*$"),
    re.compile(r"第\s*\d+\s*页"),
    re.compile(r"^\s*p\.?\s*\d+\s*$", re.I),
]

ARXIV_STAMP = re.compile(r"^(arXiv:\S+(\s+\[[^\]]+\])?(\s+\d+\s+\w+\s+\d{4})?)\s*$", re.I)
DOI_LINE = re.compile(r"^\s*(https?://)?(dx\.)?doi\.org/\S+\s*$", re.I)


def _norm_template(text: str) -> str:
    """Digits -> #, collapse whitespace: how running heads are matched."""
    t = re.sub(r"\d+", "#", text.lower())
    t = re.sub(r"[^a-z#\u4e00-\u9fff]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_SENT_END = re.compile(r"[.?!。！？]\s*$")


def _looks_like_page_number(text: str) -> bool:
    t = text.strip()
    if not t or len(t) > 40:
        return False
    return any(p.match(t) for p in PAGE_NUM_PATTERNS)


# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #

@dataclass
class Band:
    y0: float
    y1: float
    kind: str                     # "span" | "columns"
    seg_ids: list[int] = field(default_factory=list)


@dataclass
class PageLayout:
    page: int
    content_bbox: tuple[float, float, float, float]
    n_columns: int
    column_bounds: list[tuple[float, float]]
    gutters: list[tuple[float, float]]
    bands: list[Band]
    order: list[tuple[int, int, int]]     # (seg_id, column_index, band_index)
    furniture_ids: set[int]
    span_ratio: float
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# furniture
# --------------------------------------------------------------------------- #

def detect_furniture(doc: Doc, zone: float = 0.12) -> dict[int, list[dict[str, Any]]]:
    """Return {page_number: [{seg_id, role, text, bbox, evidence}]}."""
    out: dict[int, list[dict[str, Any]]] = {}
    if not doc.pages:
        return out
    n = len(doc.pages)

    # --- pass 1: cross-page repetition of a template in the top/bottom zone -- #
    template_pages: dict[tuple[str, str], set[int]] = {}
    for pg in doc.pages:
        top, bot = pg.height * zone, pg.height * (1 - zone)
        for sid, s in enumerate(pg.segs):
            if not s.text.strip():
                continue
            where = None
            if s.y1 <= top + 2:
                where = "top"
            elif s.y0 >= bot - 2:
                where = "bottom"
            if where is None:
                continue
            key = (where, _norm_template(s.text))
            if len(key[1]) < 3:
                continue
            template_pages.setdefault(key, set()).add(pg.number)

    threshold = max(2, int(round(n * 0.35)))
    repeating = {k for k, pages in template_pages.items() if len(pages) >= threshold and len(pages) >= 2}

    # --- pass 2: per page --------------------------------------------------- #
    for pg in doc.pages:
        found: list[dict[str, Any]] = []
        top, bot = pg.height * zone, pg.height * (1 - zone)
        for sid, s in enumerate(pg.segs):
            t = s.text.strip()
            if not t:
                continue
            in_top = s.y1 <= top + 2
            in_bottom = s.y0 >= bot - 2
            if not (in_top or in_bottom):
                continue
            where = "top" if in_top else "bottom"
            role = None
            evidence = []
            if _looks_like_page_number(t):
                role = "page_number"
                evidence.append("page-number pattern")
            elif ARXIV_STAMP.match(t):
                role = "header"
                evidence.append("arxiv stamp")
            elif (where, _norm_template(t)) in repeating:
                role = "header" if where == "top" else "footer"
                evidence.append(f"repeats on {len(template_pages[(where, _norm_template(t))])}/{n} pages")
            elif in_bottom and s.size and s.size < 8.5 and len(t) < 120 and re.search(r"(©|copyright|all rights reserved)", t, re.I):
                role = "footer"
                evidence.append("copyright line in bottom zone")
            elif in_bottom and s.y0 > pg.height - 50 and len(t) < 120 and not _SENT_END.search(t):
                # a short line hugging the bottom edge: the bottom margin proper
                role = "footer"
                evidence.append("isolated line inside the bottom margin")
            if role:
                found.append({
                    "seg_id": sid, "role": role, "text": t,
                    "bbox": [round(s.x0, 2), round(s.y0, 2), round(s.x1, 2), round(s.y1, 2)],
                    "zone": where, "evidence": evidence,
                })
        # a page with no repetition evidence still gets its bare page number
        out[pg.number] = found
    return out


# --------------------------------------------------------------------------- #
# column detection
# --------------------------------------------------------------------------- #

def _occupancy(page: Page, segs: list[Seg], content: tuple[float, float, float, float],
               xbin: float = 1.0, ybin: float = 4.0):
    """Rasterise text coverage.

    Bins are filled by their **centre** lying inside the box, not by integer
    range truncation.  Truncation inflates every segment by up to one bin on each
    side, which on a 10 pt gutter between two columns silently eats the gutter --
    that is how a two-column page ends up measured as one column.
    """
    x0, y0, x1, y1 = content
    nx = max(1, int((x1 - x0) / xbin) + 1)
    ny = max(1, int((y1 - y0) / ybin) + 1)
    grid = [bytearray(ny) for _ in range(nx)]
    for s in segs:
        i0 = int(round((s.x0 - x0) / xbin - 0.5))
        i1 = int(round((s.x1 - x0) / xbin - 0.5))
        j0 = int(round((s.y0 - y0) / ybin - 0.5))
        j1 = int(round((s.y1 - y0) / ybin - 0.5))
        for i in range(max(0, i0), min(nx, i1 + 1)):
            col = grid[i]
            for j in range(max(0, j0), min(ny, j1 + 1)):
                col[j] = 1
    frac = [sum(col) / ny for col in grid]
    longest = [_longest_clear_run(col) for col in grid]
    return frac, longest, nx, ny, xbin


def _longest_clear_run(col: bytearray) -> int:
    """Longest stretch of empty y cells in one x column.

    This, not the *average* occupancy, is what defines a gutter: a two-column
    page whose full-width abstract occupies the top 20 % still has one long clear
    vertical channel, while a false gutter from ragged-right text is clear only
    in short broken stretches.
    """
    best = cur = 0
    for v in col:
        if v:
            cur = 0
        else:
            cur += 1
            if cur > best:
                best = cur
    return best


def detect_columns(page: Page, segs: list[Seg], content: tuple[float, float, float, float],
                   min_gutter_pt: float = 4.5,
                   max_occupancy: float = 0.30,
                   max_cross_height: float = 0.45) -> tuple[list[tuple[float, float]], list[str]]:
    """Find column gutters by clustering the whitespace between same-row blocks.

    Why not a pure vertical projection: a page whose full-width abstract occupies
    the top third has an *empty region* that connects to the real gutter, so the
    projection merges them into one wide "clear band" and the balance test then
    rejects the whole thing -- which is exactly how a two-column page gets read
    as one column and interleaved.

    Reading the page as rows of adjacent blocks is closer to what a human does:
    if the same vertical channel separates two blocks, row after row, it is a
    gutter.  Rows are 4 pt bands; the channel is the intersection of the gaps;
    the support is the number of rows that agree.
    """
    notes: list[str] = []
    x0, y0, x1, y1 = content
    W = x1 - x0
    H = max(1.0, y1 - y0)
    if W <= 20 or len(segs) < 8:
        return [], notes

    # --- rows of blocks --------------------------------------------------- #
    # Grouped by vertical overlap, not by fixed bins: the two columns of a page
    # rarely share exact baselines, and a fixed bin silently puts them on
    # different rows, so no gap is ever seen between them.
    ordered = sorted(segs, key=lambda s: s.y0)
    row_list: list[list[Seg]] = []
    for s in ordered:
        h = max(1.0, s.y1 - s.y0)
        for row in row_list[-3:]:
            ref = row[0]
            ref_h = max(1.0, ref.y1 - ref.y0)
            # compare against the row's *first* baseline, never its aggregate
            # extent -- otherwise the row keeps growing and swallows the whole
            # column, and no two-column row is ever seen
            if abs(s.y0 - ref.y0) <= 0.55 * max(h, ref_h):
                row.append(s)
                break
        else:
            row_list.append([s])
    rows: dict[int, list[Seg]] = {i: r for i, r in enumerate(row_list)}
    for r in rows.values():
        r.sort(key=lambda s: s.x0)

    gaps: list[tuple[float, float, set[int]]] = []
    n_multi = 0
    for key, row in rows.items():
        if len(row) < 2:
            continue
        n_multi += 1
        for i in range(1, len(row)):
            a, b = row[i - 1].x1, row[i].x0
            if b - a < min_gutter_pt:
                continue
            gaps.append((a, b, {key}))
    if n_multi < 3 or not gaps:
        return [], notes

    gaps.sort(key=lambda g: (g[0] + g[1]) / 2.0)
    clusters: list[dict[str, Any]] = []
    for a, b, rk in gaps:
        placed = False
        for cl in clusters:
            lo, hi = max(cl["a"], a), min(cl["b"], b)
            if hi - lo >= 0.5 * min(cl["b"] - cl["a"], b - a):
                cl["a"], cl["b"] = lo, hi
                cl["rows"] |= rk
                placed = True
                break
        if not placed:
            clusters.append({"a": a, "b": b, "rows": set(rk)})

    need = max(3, int(0.28 * n_multi))
    cands = []
    for cl in clusters:
        gw = cl["b"] - cl["a"]
        if gw < min_gutter_pt:
            notes.append(f"rejected gutter {cl['a']:.0f}-{cl['b']:.0f}pt: only {gw:.1f}pt wide")
            continue
        if len(cl["rows"]) < need:
            notes.append(f"rejected gutter {cl['a']:.0f}-{cl['b']:.0f}pt: supported by "
                         f"{len(cl['rows'])}/{n_multi} rows")
            continue
        if (cl["a"] - x0) < 0.18 * W or (x1 - cl["b"]) < 0.18 * W:
            notes.append(f"rejected gutter {cl['a']:.0f}-{cl['b']:.0f}pt: side too narrow")
            continue
        cands.append((cl["a"], cl["b"], len(cl["rows"])))

    cands.sort(key=lambda c: -c[2])
    gutters: list[tuple[float, float]] = []
    best_support = cands[0][2] if cands else 0
    for a, b, n in cands:
        if gutters and n < 0.65 * best_support:
            notes.append(f"rejected second gutter {a:.0f}-{b:.0f}pt: support {n} "
                         f"is much weaker than the first ({best_support})")
            break
        if any(not (b <= ga or a >= gb) for ga, gb in gutters):
            continue
        trial = sorted(gutters + [(a, b)])
        cols: list[tuple[float, float]] = []
        cur = x0
        for ga, gb in trial:
            cols.append((cur, ga))
            cur = gb
        cols.append((cur, x1))
        if any((cb - ca) < 0.20 * W for ca, cb in cols):
            notes.append(f"rejected gutter {a:.0f}-{b:.0f}pt: would leave a column "
                         f"narrower than 20% of the page")
            continue
        gutters = trial
        if len(gutters) == 2:
            break
    gutters.sort()

    # a gutter that most of the page's text crosses is not a gutter
    kept: list[tuple[float, float]] = []
    for gx0, gx1 in gutters:
        crossing = [s for s in segs if s.x0 < gx0 - 2 and s.x1 > gx1 + 2]
        ch = _union_height([(s.y0, s.y1) for s in crossing])
        if ch / H > max_cross_height:
            notes.append(f"rejected gutter {gx0:.0f}-{gx1:.0f}pt: {ch / H:.0%} of the "
                         f"page height crosses it")
            continue
        kept.append((gx0, gx1))
    return kept, notes


def _union_height(intervals: list[tuple[float, float]]) -> float:
    if not intervals:
        return 0.0
    iv = sorted(intervals)
    total = 0.0
    cur_a, cur_b = iv[0]
    for a, b in iv[1:]:
        if a <= cur_b:
            cur_b = max(cur_b, b)
        else:
            total += cur_b - cur_a
            cur_a, cur_b = a, b
    total += cur_b - cur_a
    return total


def column_bounds_from_gutters(content: tuple[float, float, float, float],
                               gutters: list[tuple[float, float]]) -> list[tuple[float, float]]:
    x0, _, x1, _ = content
    if not gutters:
        return [(x0, x1)]
    bounds: list[tuple[float, float]] = []
    cur = x0
    for g0, g1 in gutters:
        bounds.append((cur, g0))
        cur = g1
    bounds.append((cur, x1))
    return bounds


# --------------------------------------------------------------------------- #
# bands / reading order
# --------------------------------------------------------------------------- #

def build_order(page: Page, segs: list[Seg], content: tuple[float, float, float, float],
                gutters: list[tuple[float, float]],
                cols: list[tuple[float, float]]) -> tuple[list[Band], list[tuple[int, int, int]]]:
    idx = {id(s): i for i, s in enumerate(page.segs)}

    def sid_of(s: Seg) -> int:
        i = idx.get(id(s))
        if i is None:
            i = s.seg_id if s.seg_id is not None and s.seg_id >= 0 else 0
        return i

    def is_spanning(s: Seg) -> bool:
        for g0, g1 in gutters:
            if s.x0 < g0 - 3 and s.x1 > g1 + 3:
                return True
        if gutters and s.width > 0.8 * (content[2] - content[0]):
            return True
        return False

    tags = [(sid_of(s), s, is_spanning(s)) for s in segs]
    tags.sort(key=lambda t: (t[1].y0, t[1].x0))

    # horizontal separators = merged y-ranges of spanning segments
    spans = sorted([(t[1].y0, t[1].y1) for t in tags if t[2]], key=lambda p: p[0])
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a - merged[-1][1] < 4.0:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    sep = [(a, b) for a, b in merged]

    def seg_sep_index(s: Seg) -> int:
        """Which separator this segment belongs to, by *overlap share*.

        Using overlap rather than containment is what stops a segment that
        straddles a separator edge from falling out of every band and vanishing
        from the document.
        """
        h = max(1e-6, s.y1 - s.y0)
        for k, (a, b) in enumerate(sep):
            ov = min(b + 1, s.y1) - max(a - 1, s.y0)
            if ov / h > 0.5:
                return k
        return -1

    # column regions are the gaps left between separators
    regions: list[tuple[int, int, float, float]] = []
    cursor = content[1]
    for k, (a, b) in enumerate(sep):
        if a - cursor > 2:
            regions.append((k, 0, cursor, a))
        cursor = max(cursor, b)
    if content[3] - cursor > 2:
        regions.append((len(sep), 0, cursor, content[3]))
    if not regions:
        regions = [(len(sep), 0, content[1], content[3])]

    def region_of(s: Seg) -> int:
        yc = (s.y0 + s.y1) / 2.0
        for r, (_, _, a, b) in enumerate(regions):
            if a <= yc <= b:
                return r
        best, bd = 0, 1e18
        for r, (_, _, a, b) in enumerate(regions):
            d = min(abs(yc - a), abs(yc - b))
            if d < bd:
                best, bd = r, d
        return best

    # every body segment is assigned to exactly one slot
    sep_members: dict[int, list[tuple[int, Seg]]] = {}
    region_members: dict[int, list[tuple[int, Seg]]] = {}
    for sid, s, _spanning in tags:
        k = seg_sep_index(s)
        if k >= 0:
            sep_members.setdefault(k, []).append((sid, s))
        else:
            region_members.setdefault(region_of(s), []).append((sid, s))

    events: list[tuple[float, int, str, Any]] = []
    for k, members in sep_members.items():
        a, b = sep[k]
        events.append((a, k, "span", (a, b, members)))
    for r, members in region_members.items():
        _, _, a, b = regions[r]
        events.append((a, len(sep) + r, "columns", (a, b, members)))
    events.sort(key=lambda e: (e[0], e[1]))

    bands: list[Band] = []
    order: list[tuple[int, int, int]] = []
    for bi, (_y, _tie, kind, (a, b, members)) in enumerate(events):
        bands.append(Band(y0=a, y1=b, kind=kind, seg_ids=[m[0] for m in members]))
        if kind == "span":
            for sid, s in sorted(members, key=lambda m: (m[1].y0, m[1].x0)):
                order.append((sid, _which_col(s, cols), bi))
        else:
            for ci in range(len(cols)):
                sub = [(sid, s) for sid, s in members if _which_col(s, cols) == ci]
                for sid, s in sorted(sub, key=lambda m: (m[1].y0, m[1].x0)):
                    order.append((sid, ci, bi))
    return bands, order


def _which_col(s: Seg, cols: list[tuple[float, float]]) -> int:
    xc = (s.x0 + s.x1) / 2.0
    for i, (a, b) in enumerate(cols):
        if a <= xc <= b:
            return i
    # outside every column band: clamp to nearest
    best, bestd = 0, 1e18
    for i, (a, b) in enumerate(cols):
        d = min(abs(xc - a), abs(xc - b))
        if d < bestd:
            best, bestd = i, d
    return best


# --------------------------------------------------------------------------- #
# page / doc driver
# --------------------------------------------------------------------------- #

def content_bbox(page: Page, segs: list[Seg], margin_guard: bool = True):
    if not segs:
        return (0.0, 0.0, page.width, page.height)
    xs0 = sorted(s.x0 for s in segs)
    xs1 = sorted(s.x1 for s in segs)
    ys0 = sorted(s.y0 for s in segs)
    ys1 = sorted(s.y1 for s in segs)
    k = max(0, int(len(xs0) * 0.01))
    x0 = xs0[min(k, len(xs0) - 1)]
    x1 = xs1[max(0, len(xs1) - 1 - k)]
    y0 = max(0.0, ys0[0])
    y1 = min(page.height, ys1[-1])
    return (x0, y0, x1, y1)


def merge_same_line(page: Page, lay: PageLayout, max_gap_em: float = 2.8) -> int:
    """Re-join segments that belong to one printed line but were split by font runs.

    LaTeX sets a section number as its own text run sitting a couple of points
    below the title baseline.  Sorted by ``(y, x)`` the title then comes *first*
    and the number trails it, which is how "Introduction 1.1" happens.

    Segments are only re-joined when they share a column index -- so a real
    two-column spread can never be stitched together here.
    """
    from .engines import _mkseg
    order = lay.order
    if not order:
        return 0
    merged = 0
    cur = None
    k = 0
    while k < len(order):
        sid, ci, bi = order[k]
        s = page.segs[sid]
        if cur is None:
            cur = (sid, ci, bi)
            k += 1
            continue
        a = page.segs[cur[0]]
        if s.consumed or not s.text.strip() or a.consumed:
            cur = (sid, ci, bi)
            k += 1
            continue
        if ci != cur[1] or bi != cur[2]:
            cur = (sid, ci, bi)
            k += 1
            continue
        em = max(a.size, s.size, 1.0)
        if abs(a.y0 - s.y0) > 0.45 * em:
            cur = (sid, ci, bi)
            k += 1
            continue
        if s.x0 <= a.x1 and s.x1 >= a.x0:
            # horizontally overlapping boxes are two lines, not one
            cur = (sid, ci, bi)
            k += 1
            continue
        gap = max(s.x0 - a.x1, a.x0 - s.x1)
        if gap > max_gap_em * em:
            cur = (sid, ci, bi)
            k += 1
            continue
        spans = sorted(a.spans + s.spans, key=lambda sp: sp.x0)
        new = _mkseg(spans)
        a.x0, a.y0, a.x1, a.y1 = new.x0, new.y0, new.x1, new.y1
        a.spans, a.text = new.spans, new.text
        s.consumed = True
        s.merged_into = a.seg_id
        merged += 1
        k += 1
    return merged


def analyse(doc: Doc) -> tuple[dict[int, PageLayout], dict[int, list[dict[str, Any]]]]:
    furniture = detect_furniture(doc)
    layouts: dict[int, PageLayout] = {}
    for pg in doc.pages:
        furn = {f["seg_id"] for f in furniture.get(pg.number, [])}
        for sid, s in enumerate(pg.segs):
            s.seg_id = sid
        body = [s for sid, s in enumerate(pg.segs)
                if sid not in furn and s.text.strip() and not s.consumed]
        if not body:
            layouts[pg.number] = PageLayout(
                page=pg.number, content_bbox=(0, 0, pg.width, pg.height), n_columns=1,
                column_bounds=[(0, pg.width)], gutters=[], bands=[],
                order=[], furniture_ids=furn, span_ratio=0.0,
                notes=["no body text on this page"],
            )
            continue
        cbox = content_bbox(pg, body)
        # drop background/watermark slivers that are far outside the body column
        gutters, notes = detect_columns(pg, body, cbox)
        cols = column_bounds_from_gutters(cbox, gutters)

        # margin notes: narrow slivers outside the outermost column
        if len(cols) >= 1:
            outer_lo, outer_hi = cols[0][0], cols[-1][1]
            for sid, s in enumerate(pg.segs):
                if sid in furn or not s.text.strip():
                    continue
                if s.width < 0.30 * (cbox[2] - cbox[0]) and (
                    s.x1 < outer_lo - 2 or s.x0 > outer_hi + 2
                ):
                    notes.append(f"margin note candidate at x={s.x0:.0f}-{s.x1:.0f}")

        bands, order = build_order(pg, body, cbox, gutters, cols)
        span_ratio = (sum(1 for b in bands if b.kind == "span") / len(bands)) if bands else 0.0
        layouts[pg.number] = PageLayout(
            page=pg.number, content_bbox=cbox, n_columns=len(cols),
            column_bounds=cols, gutters=gutters, bands=bands, order=order,
            furniture_ids=furn, span_ratio=span_ratio, notes=notes,
        )
    return layouts, furniture
