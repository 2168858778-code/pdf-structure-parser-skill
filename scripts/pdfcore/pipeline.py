"""End-to-end pipeline: PDF file in, structured document out."""

from __future__ import annotations

from typing import Any

from . import blocks as blocks_mod
from . import emit, layout as layout_mod, tables as tables_mod
from .engines import load_document


def parse(path: str, prefer: str | None = None, ocr: bool | str = "auto",
          geometric_tables: bool = True) -> dict[str, Any]:
    import shutil

    doc = load_document(path, prefer=prefer, ocr=(ocr is True))
    ocr_used = ocr is True

    # A scanned paper looks "parsed" but is empty.  Switch to OCR when most pages
    # have no text layer and an OCR engine exists; otherwise say so plainly.
    if ocr == "auto" and doc.pages:
        textless = [p for p in doc.pages if not p.has_text_layer]
        if len(textless) / len(doc.pages) > 0.5 and shutil.which("tesseract"):
            doc = load_document(path, prefer=prefer, ocr=True)
            ocr_used = True

    # 1. tables -- independent of layout, and their cells must be out of the way
    #    before columns are measured (a table's internal columns are not page
    #    columns; leaving them in invents 3- and 4-column pages)
    tbls = tables_mod.structural_tables(path, doc)
    consumed = 0
    for pg in doc.pages:
        for t in [x for x in tbls if x.page == pg.number]:
            b = t.bbox
            for s in pg.segs:
                if s.consumed:
                    continue
                if b[0] - 1 <= s.x0 and s.x1 <= b[2] + 1 and b[1] - 1 <= s.y0 and s.y1 <= b[3] + 1:
                    s.consumed = True
                    s.in_table = True
                    consumed += 1

    # 2. figure regions -- diagram labels must not be measured as page columns
    fig_boxes: dict[int, list] = {}
    consumed_fig = 0
    for pg in doc.pages:
        boxes = tables_mod.figure_boxes(
            pg, exclude=[t.bbox for t in tbls if t.page == pg.number])
        fig_boxes[pg.number] = boxes
        consumed_fig += tables_mod.consume_figure_text(pg, boxes)

    # 3. furniture + reading order over what is left
    layouts, furniture = layout_mod.analyse(doc)

    # 3b. re-join line fragments split by font runs (section numbers, exponents)
    merged = 0
    for pg in doc.pages:
        merged += layout_mod.merge_same_line(pg, layouts[pg.number])

    # 3b. geometric tables on whatever text is left
    if geometric_tables and not doc.degraded:
        for pg in doc.pages:
            if any(t.page == pg.number for t in tbls):
                continue
            live = [s for s in pg.segs if not s.consumed]
            extra = tables_mod.geometric_tables(live, pg.width, pg.height, pg.number)
            tbls.extend(extra)
    tbls.sort(key=lambda t: (t.page, t.bbox[1]))

    # 4. paragraphs in reading order
    #    first learn the document's hyphenated vocabulary so end-of-line hyphens
    #    can be resolved as compound-or-hyphenation
    lexicon: set[str] = set()
    for pg in doc.pages:
        for s in pg.segs:
            for tok in s.text.split():
                if "-" in tok:
                    lexicon.add(tok)
    blocks_mod.set_hyphen_lexicon(lexicon)

    paras = []
    for pg in doc.pages:
        paras.extend(blocks_mod.assemble_page(pg, layouts[pg.number]))

    # 4b. roles
    blocks_mod.classify(paras, doc, layouts)
    blocks_mod.attach_equation_numbers(paras)
    blocks_mod.normalize_heading_levels(paras)
    _mark_page_continuations(paras)

    # 5. captions <-> tables / figures
    notes: list[dict[str, Any]] = []
    _attach_table_captions(tbls, paras, doc)
    notes.extend(tables_mod.link_continuations(tbls, doc))

    figs = []
    for pg in doc.pages:
        caps = [{"text": p.text, "bbox": p.bbox, "index": i}
                for i, p in enumerate(paras)
                if p.page == pg.number and p.role == "figure_caption"]
        figs.extend(tables_mod.figures(pg.number, pg, caps, boxes=fig_boxes.get(pg.number)))

    docjson = emit.build_document(path, doc, layouts, furniture, paras, tbls, figs, notes)
    docjson["pipeline"] = {
        "table_segments_consumed": consumed,
        "figure_segments_consumed": consumed_fig,
        "merged_line_fragments": merged,
        "geometric_tables_enabled": geometric_tables,
        "ocr_requested": ocr,
        "ocr_used": ocr_used,
    }
    return docjson


def _attach_table_captions(tbls, paras, doc) -> None:
    for t in tbls:
        best, bestd = None, 1e18
        for i, p in enumerate(paras):
            if p.page != t.page or p.role != "table_caption":
                continue
            vb = p.bbox
            if vb[3] <= t.bbox[1] + 2:
                d = abs(t.bbox[1] - vb[3])
                lim = 70
            elif vb[1] >= t.bbox[3] - 2:
                d = abs(vb[1] - t.bbox[3])
                lim = 40
            else:
                continue
            if d < lim and d < bestd:
                best, bestd = i, d
                t.caption = p.text
                t.caption_block = i


def _mark_page_continuations(paras) -> None:
    """Flag a block that is the tail of a paragraph split by a page break.

    Without this, a reader cannot tell "sentence starts mid-clause" from a broken
    extraction -- and a translator will produce a fragment.
    """
    import re
    prev = None
    for p in paras:
        if (prev is not None and p.page > prev.page
                and not re.search(r"[.!?:;。！？：；]\s*$", prev.text)
                and p.text[:1].islower()):
            p.continues = True
        prev = p


def parse_to_files(path: str, outdir: str, stem: str | None = None, **kw) -> dict[str, Any]:
    import os
    sj = parse(path, **kw)
    stem = stem or os.path.splitext(os.path.basename(path))[0]
    written = emit.write_outputs(sj, outdir, stem)
    sj["_written"] = written
    return sj
