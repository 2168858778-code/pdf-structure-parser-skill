"""Serialisation: the structured JSON, the Markdown renderings, coverage audit."""

from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any

from .blocks import Para, body_size
from .engines import Doc, sha256_file
from .tables import FigureOut, TableOut

SCHEMA = "pdfstruct/1.1"


# --------------------------------------------------------------------------- #
# meta
# --------------------------------------------------------------------------- #

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
KW_RE = re.compile(r"^\s*(keywords?|key words|关键词)\s*[:：]\s*(.+)$", re.I)
ARXIV_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(v\d+)?")


LANG_STOPWORDS = {
    "en": {"the", "of", "and", "to", "in", "is", "that", "for", "with", "we", "this", "are"},
    "fr": {"le", "la", "les", "des", "et", "est", "que", "pour", "dans", "une", "nous", "sur", "au"},
    "de": {"der", "die", "das", "und", "ist", "von", "mit", "den", "sich", "auf", "ein", "nicht"},
    "es": {"el", "los", "las", "que", "de", "en", "y", "una", "por", "con", "para", "del"},
    "it": {"il", "di", "che", "e", "la", "per", "con", "una", "dei", "non", "sono"},
}


def language_guess(text: str) -> str:
    """Latin-script language guess from function words; CJK by codepoint share."""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    kana = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")
    latin = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    total = cjk + kana + latin
    if total < 40:
        return "unknown"
    if kana > 0.08 * total:
        return "ja"
    if cjk > 0.25 * total:
        return "zh"
    words = re.findall(r"[a-zà-ÿ]+", text.lower())
    if not words:
        return "unknown"
    counts = {lang: sum(1 for w in words if w in sw) / len(words)
              for lang, sw in LANG_STOPWORDS.items()}
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] > 0.03 else "unknown"


AFFIL_RE = re.compile(
    r"(universit|institut|department|departamento|laborator|college|school|academy|"
    r"centre|center|research|inc\.|ltd|corp|"
    r"大学|学院|研究所|实验室|研究院)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def derive_meta(paras: list[Para], doc: Doc, tables: list[TableOut]) -> dict[str, Any]:
    abstract = None
    keywords: list[str] = []
    doi = None
    arxiv = None

    p1 = [p for p in paras if p.page == 1]
    title_parts = [p.text.strip() for p in p1 if p.role == "title"]
    if not title_parts:
        big = max(p1, key=lambda p: p.size * len(p.text), default=None)
        if big is not None and big.size > 0:
            title_parts = [big.text.strip()]
    authors = [p.text.strip() for p in p1 if p.role == "authors"]
    affiliations: list[str] = []
    for p in p1:
        if p.role in ("title", "authors", "abstract", "abstract_heading"):
            continue
        if len(p.text) > 240:
            continue
        if AFFIL_RE.search(p.text) or EMAIL_RE.search(p.text):
            affiliations.append(p.text.strip())
        if len(affiliations) >= 6:
            break

    for p in paras:
        if p.role == "abstract" and abstract is None:
            abstract = p.text
        m = KW_RE.match(p.text.strip())
        if m and len(keywords) < 20:
            keywords.extend([k.strip() for k in re.split(r"[;,；，]", m.group(2)) if k.strip()])
    front = " ".join(p.text for p in paras[:12])
    m = DOI_RE.search(front)
    if m:
        doi = m.group(1)
    m = ARXIV_RE.search(front)
    if m:
        arxiv = m.group(0)
    full = "\n".join(p.text for p in paras[:40])
    return {
        "title": " ".join(title_parts) if title_parts else None,
        "authors": authors,
        "affiliations": affiliations,
        "abstract": abstract,
        "keywords": keywords,
        "doi": doi,
        "arxiv": arxiv,
        "language_guess": language_guess(full),
        "page_size": [doc.pages[0].width, doc.pages[0].height] if doc.pages else [0, 0],
    }


# --------------------------------------------------------------------------- #
# coverage audit -- the "nothing was silently dropped" invariant
# --------------------------------------------------------------------------- #

def coverage(doc: Doc, layouts, furniture, paras: list[Para], tables: list[TableOut]) -> dict[str, Any]:
    para_segs: set[tuple[int, int]] = set()
    for p in paras:
        for sid in p.seg_ids:
            para_segs.add((p.page, sid))
    total = placed_para = placed_furniture = placed_table = 0
    unplaced: list[dict[str, Any]] = []
    per_page: list[dict[str, Any]] = []
    for pg in doc.pages:
        n_chars = 0
        n_seg = 0
        n_furn = 0
        n_para = 0
        n_tab = 0
        n_unp = 0
        for sid, s in enumerate(pg.segs):
            if not s.text.strip():
                continue
            if s.merged_into is not None:
                # its characters were folded into the segment it merged into
                continue
            n_chars += len(s.text)
            n_seg += 1
            if sid in layouts[pg.number].furniture_ids:
                n_furn += len(s.text)
            elif s.in_table:
                n_tab += len(s.text)
            elif (pg.number, sid) in para_segs:
                n_para += len(s.text)
            else:
                n_unp += len(s.text)
                if len(unplaced) < 200:
                    unplaced.append({
                        "page": pg.number, "seg": sid, "text": s.text[:160],
                        "bbox": [round(s.x0, 1), round(s.y0, 1), round(s.x1, 1), round(s.y1, 1)],
                    })
        total += n_chars
        placed_furniture += n_furn
        placed_para += n_para
        placed_table += n_tab
        per_page.append({
            "page": pg.number, "chars": n_chars, "segments": n_seg,
            "chars_body": n_para, "chars_furniture": n_furn,
            "chars_table": n_tab, "chars_unplaced": n_unp,
            "has_text_layer": pg.has_text_layer, "ocr": pg.ocr_used,
            "n_columns": layouts[pg.number].n_columns,
            "n_tables": sum(1 for t in tables if t.page == pg.number),
        })
    return {
        "chars_extracted": total,
        "chars_in_body": placed_para,
        "chars_in_furniture": placed_furniture,
        "chars_in_tables": placed_table,
        "chars_unplaced": total - placed_para - placed_furniture - placed_table,
        "segments_total": sum(p["segments"] for p in per_page),
        "pages_needing_ocr": [p["page"] for p in per_page if not p["has_text_layer"]],
        "degraded": doc.degraded or not doc.geometry,
        "per_page": per_page,
        "unplaced_examples": unplaced,
    }


# --------------------------------------------------------------------------- #
# document JSON
# --------------------------------------------------------------------------- #

def build_document(path: str, doc: Doc, layouts, furniture, paras: list[Para],
                   tables: list[TableOut], figs: list[FigureOut],
                   extra_notes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    bsize = body_size(paras)
    blocks = []
    for i, p in enumerate(paras):
        blocks.append({
            "block_id": f"b{i + 1}",
            "index": i,
            "page": p.page,
            "column": p.column,
            "band": p.band,
            "role": p.role,
            "bbox": [round(v, 2) for v in p.bbox],
            "text": p.text,
            "text_markup": p.markup,
            "text_verbatim_lines": p.lines,
            "heading_level": p.heading_level,
            "number": p.number,
            "continues_previous_page": p.continues,
            "font": {"size": round(p.size, 2), "bold": p.bold,
                     "italic": p.italic, "family": p.font,
                     "size_ratio_to_body": round(p.size / bsize, 3) if bsize else None},
            "confidence": round(p.confidence, 2),
        })

    eqs = []
    for i, p in enumerate(paras):
        if p.role != "formula":
            continue
        m = re.search(r"\((\d{1,3}[a-zA-Z]?)\)\s*$", p.text)
        eqs.append({
            "equation_id": f"e{len(eqs) + 1}",
            "page": p.page,
            "block_id": f"b{i + 1}",
            "bbox": [round(v, 2) for v in p.bbox],
            "text": p.text,
            "text_markup": p.markup,
            "number": p.number or (m.group(1) if m else None),
        })

    outline = [
        {"level": p.heading_level, "text": p.text, "number": p.number,
         "page": p.page, "block_id": f"b{i + 1}",
         "bbox": [round(v, 2) for v in p.bbox]}
        for i, p in enumerate(paras) if p.heading_level
    ]

    tbl_json = []
    for t in tables:
        cap_block = None
        if t.caption_block is not None:
            cap_block = f"b{t.caption_block + 1}"
        tbl_json.append({
            "table_id": t.table_id, "page": t.page, "bbox": t.bbox,
            "n_rows": t.n_rows, "n_cols": t.n_cols, "header_rows": t.header_rows,
            "grid": t.grid, "cells": t.cells,
            "caption": t.caption, "caption_block_id": cap_block,
            "continued_from": t.continued_from,
            "detector": t.detector, "confidence": t.confidence,
        })

    fig_json = []
    for f in figs:
        fig_json.append({
            "figure_id": f.figure_id, "page": f.page, "bbox": f.bbox,
            "kind": f.kind, "caption": f.caption,
            "caption_block_id": (f"b{f.caption_block + 1}" if f.caption_block is not None else None),
            "confidence": f.confidence,
        })

    furn_json = []
    for page_no, items in sorted(furniture.items()):
        for it in items:
            furn_json.append({
                "page": page_no, "role": it["role"], "text": it["text"],
                "bbox": it["bbox"], "zone": it["zone"], "evidence": it["evidence"],
            })
    for pg in doc.pages:
        for mt in pg.margin_text:
            furn_json.append({
                "page": pg.number, "role": "margin_note", "text": mt["text"],
                "bbox": mt["bbox"], "zone": "margin",
                "evidence": [mt.get("reason", "margin")],
            })

    uncertainties: list[dict[str, Any]] = []
    for pg in doc.pages:
        for n in pg.notes:
            uncertainties.append({"code": "page_note", "page": pg.number, "detail": n})
    for pg in doc.pages:
        if not pg.has_text_layer:
            uncertainties.append({
                "code": "no_text_layer", "page": pg.number,
                "detail": "no extractable text; treat this page as read-by-image only",
            })
    for page_no, lay in layouts.items():
        for n in lay.notes:
            uncertainties.append({"code": "layout_note", "page": page_no, "detail": n})
    if doc.degraded:
        uncertainties.append({"code": "degraded_engine",
                              "detail": f"engine={doc.engine}; geometry-dependent "
                                        "features (columns, tables, bboxes) are unreliable"})
    for n in (extra_notes or []):
        uncertainties.append(n)

    cov = coverage(doc, layouts, furniture, paras, tables)
    return {
        "schema": SCHEMA,
        "input": {
            "path": path,
            "basename": os.path.basename(path),
            "bytes": os.path.getsize(path) if os.path.exists(path) else None,
            "sha256": sha256_file(path) if os.path.exists(path) else None,
            "pages": doc.n_pages,
        },
        "engine": {
            "name": doc.engine, "version": doc.engine_version,
            "geometry": doc.geometry, "degraded": doc.degraded,
            "notes": doc.notes,
        },
        "meta": derive_meta(paras, doc, tables),
        "stats": {
            "pages": doc.n_pages,
            "blocks": len(blocks),
            "headings": len(outline),
            "tables": len(tbl_json),
            "figures": len(fig_json),
            "equations": len(eqs),
            "footnotes": sum(1 for p in paras if p.role == "footnote"),
            "references": sum(1 for p in paras if p.role == "reference"),
            "furniture_items": len(furn_json),
        },
        "pages": cov["per_page"],
        "outline": outline,
        "blocks": blocks,
        "tables": tbl_json,
        "figures": fig_json,
        "equations": eqs,
        "furniture": furn_json,
        "coverage": {k: v for k, v in cov.items() if k != "per_page"},
        "uncertainties": uncertainties,
    }


# --------------------------------------------------------------------------- #
# markdown renderings
# --------------------------------------------------------------------------- #

def render_markdown(docjson: dict[str, Any], anchored: bool = False) -> str:
    out: list[str] = []
    meta = docjson["meta"]
    if meta.get("title"):
        out.append(f"# {meta['title']}\n")
    if meta.get("authors"):
        out.append("*" + " · ".join(meta["authors"]) + "*\n")
    if meta.get("affiliations"):
        out.append("<sub>" + " · ".join(meta["affiliations"]) + "</sub>\n")
    front = []
    if meta.get("doi"):
        front.append(f"DOI: {meta['doi']}")
    if meta.get("arxiv"):
        front.append(meta["arxiv"])
    if meta.get("keywords"):
        front.append("Keywords: " + ", ".join(meta["keywords"]))
    if front:
        out.append("> " + " · ".join(front) + "\n")

    tables_by_page: dict[int, list[dict]] = {}
    for t in docjson["tables"]:
        tables_by_page.setdefault(t["page"], []).append(t)
    figs_by_page: dict[int, list[dict]] = {}
    for f in docjson["figures"]:
        figs_by_page.setdefault(f["page"], []).append(f)

    cur_page = None
    for b in docjson["blocks"]:
        if b["page"] != cur_page:
            cur_page = b["page"]
            out.append(f"\n<!-- ===== page {cur_page} ===== -->\n")
            out.append(f"<sub>— p.{cur_page} —</sub>\n")
        if anchored:
            x0, y0, x1, y1 = b["bbox"]
            extra = f" lvl={b['heading_level']}" if b["heading_level"] else ""
            out.append(
                f"<!-- {b['block_id']} p={b['page']} col={b['column']} "
                f"bbox={x0},{y0},{x1},{y1} role={b['role']}{extra} -->")
        role = b["role"]
        text = b["text_markup"] if b["text_markup"] else b["text"]
        if role == "title":
            out.append(f"# {text}\n")
        elif role in ("heading", "abstract_heading", "reference_heading"):
            lvl = min(6, max(2, (b["heading_level"] or 2) + 1))
            num = f"{b['number']} " if b.get("number") else ""
            out.append(f"{'#' * lvl} {num}{text}\n")
        elif role in ("table_caption", "figure_caption"):
            out.append(f"**{text}**\n")
        elif role == "footnote":
            out.append(f"> [^p{b['page']}] {text}\n")
        elif role == "reference":
            out.append(f"- {text}")
        elif role == "formula":
            num = re.search(r"\((\d{1,3}[a-zA-Z]?)\)\s*$", text)
            tag = f"  ({num.group(1)})" if num else ""
            out.append(f"$$\n{text}\n$${tag}\n")
        elif role == "abstract":
            out.append(f"{text}\n")
        else:
            out.append(f"{text}\n")
        # inline tables right after their caption block
        if role == "table_caption":
            for t in tables_by_page.get(b["page"], []):
                if t["caption_block_id"] == b["block_id"]:
                    out.append(_md_table(t))

    # tables and figures with no caption block on that page
    for t in docjson["tables"]:
        if t["caption_block_id"] is None:
            out.append(f"\n<sub>— p.{t['page']} table {t['table_id']} —</sub>\n")
            out.append(_md_table(t))
    for f in docjson["figures"]:
        if f["caption_block_id"] is None:
            out.append(f"\n<sub>— p.{f['page']} figure {f['figure_id']} "
                       f"({f['kind']}) bbox={f['bbox']} —</sub>\n")

    cov = docjson["coverage"]
    out.append("\n---\n")
    out.append(
        f"<!-- coverage: {cov['chars_extracted']} chars extracted, "
        f"{cov['chars_in_body']} in body, {cov['chars_in_furniture']} in headers/footers, "
        f"{cov['chars_unplaced']} unplaced -->")
    return "\n".join(out)


def _md_table(t: dict[str, Any]) -> str:
    g = t["grid"]
    if not g:
        return ""
    cols = max(len(r) for r in g)
    rows = [list(r) + [""] * (cols - len(r)) for r in g]
    esc = lambda s: (s or "").replace("|", "\\|").replace("\n", " ").strip()
    out = [f"\n*Table {t['table_id']} (p.{t['page']}, bbox={t['bbox']}, "
           f"{t['n_rows']}×{t['n_cols']}, detector={t['detector']})*\n"]
    out.append("| " + " | ".join(esc(c) for c in rows[0]) + " |")
    out.append("|" + "|".join(["---"] * cols) + "|")
    for r in rows[1:]:
        out.append("| " + " | ".join(esc(c) for c in r) + " |")
    out.append("")
    return "\n".join(out)


def table_csv(t: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    for r in t["grid"]:
        w.writerow(r)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# writing
# --------------------------------------------------------------------------- #

def write_outputs(docjson: dict[str, Any], outdir: str, stem: str) -> dict[str, str]:
    os.makedirs(outdir, exist_ok=True)
    written: dict[str, str] = {}

    p = os.path.join(outdir, f"{stem}.json")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(docjson, fh, ensure_ascii=False, indent=1)
    written["json"] = p

    p = os.path.join(outdir, f"{stem}.md")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(docjson))
    written["md"] = p

    p = os.path.join(outdir, f"{stem}.anchored.md")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(docjson, anchored=True))
    written["anchored"] = p

    if docjson["tables"]:
        tdir = os.path.join(outdir, "tables")
        os.makedirs(tdir, exist_ok=True)
        for t in docjson["tables"]:
            cp = os.path.join(tdir, f"{t['table_id']}.csv")
            with open(cp, "w", encoding="utf-8", newline="") as fh:
                fh.write(table_csv(t))
        written["tables"] = tdir
    return written
