#!/usr/bin/env python3
"""pdfstruct -- turn a PDF into a structured, page-anchored document.

Commands
--------
  doctor                        which extraction engines are usable here
  parse  FILE -o OUTDIR         full parse -> JSON + Markdown + table CSVs
  digest DOC.json               token-cheap map of the document (start here)
  outline DOC.json              heading tree with page/block anchors
  find   DOC.json QUERY         search blocks, return anchored hits
  page   DOC.json N             every block on page N in reading order
  table  DOC.json [--id ID]     one or all tables as Markdown
  selftest                      run internal checks on the parser itself

All commands exit non-zero on failure and print a single-line reason, so a
calling agent can branch on the exit code instead of parsing prose.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:  # keep CJK output from blowing up on a cp1252 console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _die(msg: str, code: int = 2) -> None:
    print(f"ERROR {msg}", file=sys.stderr)
    raise SystemExit(code)


def _load(path: str) -> dict:
    if not os.path.exists(path):
        _die(f"no such document json: {path}")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        _die(f"unreadable json {path}: {exc}")


def _anchor(b: dict) -> str:
    x0, y0, x1, y1 = b["bbox"]
    return f"[{b['block_id']} p{b['page']} bbox={x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f}]"


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #

def cmd_doctor(args) -> int:
    from pdfcore.engines import engine_report
    rows = engine_report()
    print(f"{'engine':<14}{'ok':<6}{'version':<16}note")
    for r in rows:
        print(f"{r['engine']:<14}{str(r.get('available')):<6}"
              f"{str(r.get('version', '')):<16}{r.get('note', r.get('error', ''))}")
    best = next((r["engine"] for r in rows if r.get("available") and r.get("geometry")), None)
    print(f"\nBEST={best or 'raw-stream'}")
    if not best:
        print("WARNING no geometry engine: columns/tables/bboxes will be unreliable")
    return 0


def cmd_parse(args) -> int:
    from pdfcore import parse_to_files
    from pdfcore.engines import PDFError
    if not os.path.exists(args.file):
        _die(f"no such file: {args.file}")
    outdir = args.out or os.path.join(".", "parsed")
    stem = args.stem or os.path.splitext(os.path.basename(args.file))[0]
    try:
        doc = parse_to_files(args.file, outdir, stem=stem,
                             prefer=args.prefer,
                             ocr=False if args.no_ocr else (True if args.ocr else "auto"),
                             geometric_tables=not args.no_geometric_tables)
    except PDFError as exc:
        _die(f"{exc.code}: {exc.detail}", 4)
    except Exception as exc:
        _die(f"parse failed: {type(exc).__name__}: {exc}", 3)
    w = doc["_written"]
    cov = doc["coverage"]
    print(f"OK engine={doc['engine']['name']} pages={doc['stats']['pages']} "
          f"blocks={doc['stats']['blocks']} tables={doc['stats']['tables']} "
          f"figures={doc['stats']['figures']} equations={doc['stats']['equations']}")
    print(f"chars extracted={cov['chars_extracted']} body={cov['chars_in_body']} "
          f"furniture={cov['chars_in_furniture']} unplaced={cov['chars_unplaced']}")
    if cov["pages_needing_ocr"]:
        print(f"WARN {len(cov['pages_needing_ocr'])} page(s) have no text layer "
              f"(scan): {cov['pages_needing_ocr'][:20]}")
        print("WARN use --ocr to run OCR on them; without it those pages are "
              "reported as unreadable rather than guessed")
    if cov["degraded"]:
        print("WARN degraded engine -- geometry-dependent fields are not trustworthy")
    for k, v in w.items():
        print(f"WROTE {k}: {v}")
    return 0


def cmd_digest(args) -> int:
    d = _load(args.doc)
    m = d["meta"]
    cov = d["coverage"]
    s = d["stats"]
    print(f"DOCUMENT {d['input']['basename']}  pages={s['pages']}  "
          f"engine={d['engine']['name']}{'  DEGRADED' if cov['degraded'] else ''}")
    if m.get("title"):
        print(f"TITLE {m['title']}")
    if m.get("authors"):
        print(f"AUTHORS {'; '.join(m['authors'])}")
    if m.get("affiliations"):
        print(f"AFFIL {'; '.join(m['affiliations'])}")
    if m.get("doi"):
        print(f"DOI {m['doi']}")
    if m.get("arxiv"):
        print(f"ARXIV {m['arxiv']}")
    if m.get("keywords"):
        print(f"KEYWORDS {', '.join(m['keywords'])}")
    print(f"LANG {m.get('language_guess')}  page_size={m.get('page_size')}")
    print(f"COVERAGE chars={cov['chars_extracted']} body={cov['chars_in_body']} "
          f"furniture={cov['chars_in_furniture']} unplaced={cov['chars_unplaced']} "
          f"segments={cov['segments_total']}")
    print(f"COUNTS blocks={s['blocks']} headings={s['headings']} tables={s['tables']} "
          f"figures={s['figures']} equations={s['equations']} footnotes={s['footnotes']} "
          f"references={s['references']}")

    print("\nPAGE MAP  (page: columns | tables | figures | chars)")
    for p in d["pages"]:
        flags = []
        if not p["has_text_layer"]:
            flags.append("NO-TEXT")
        if p["ocr"]:
            flags.append("OCR")
        print(f"  p{p['page']:<3} {p['n_columns']}col  t{p['n_tables']} f{'-'}  "
              f"chars={p['chars']:<6} {' '.join(flags)}")

    print(f"\nOUTLINE ({len(d['outline'])} headings)")
    for h in d["outline"][: args.max_headings]:
        indent = "  " * max(0, (h["level"] or 1) - 1)
        num = f"{h['number']} " if h["number"] else ""
        print(f"  {indent}{num}{h['text'][:90]}  "
              f"[{h['block_id']} p{h['page']} bbox={h['bbox'][1]:.0f}]")
    if len(d["outline"]) > args.max_headings:
        print(f"  ... {len(d['outline']) - args.max_headings} more")

    if d["tables"]:
        print(f"\nTABLES ({len(d['tables'])})")
        for t in d["tables"]:
            cap = (t["caption"] or "")[:70]
            cont = f" CONTINUES {t['continued_from']}" if t["continued_from"] else ""
            print(f"  {t['table_id']} p{t['page']} {t['n_rows']}x{t['n_cols']} "
                  f"hdr={t['header_rows']} conf={t['confidence']:.2f} "
                  f"bbox={[round(v) for v in t['bbox']]}{cont} | {cap}")
    if d["figures"]:
        print(f"\nFIGURES ({len(d['figures'])})")
        for f in d["figures"]:
            print(f"  {f['figure_id']} p{f['page']} {f['kind']} "
                  f"bbox={[round(v) for v in f['bbox']]} | {(f['caption'] or '')[:70]}")
    if d["equations"]:
        print(f"\nEQUATIONS ({len(d['equations'])})")
        for e in d["equations"]:
            print(f"  ({e['number'] or '-'}) p{e['page']} {e['block_id']} {e['text'][:70]}")

    if d["furniture"]:
        print(f"\nFURNITURE ({len(d['furniture'])}) — excluded from body")
        for f in d["furniture"][:12]:
            print(f"  p{f['page']} {f['role']}: {f['text'][:70]}")

    if d["uncertainties"]:
        print(f"\nUNCERTAINTIES ({len(d['uncertainties'])})")
        seen = set()
        for u in d["uncertainties"]:
            key = (u.get("code"), u.get("page"))
            if key in seen:
                continue
            seen.add(key)
            print(f"  {u.get('code')} p{u.get('page', '-')}: {str(u.get('detail', ''))[:110]}")
    return 0


def cmd_outline(args) -> int:
    d = _load(args.doc)
    for h in d["outline"]:
        print(f"{h['level']}\t{h['number'] or ''}\t{h['text']}\t"
              f"[{h['block_id']} p{h['page']} bbox={h['bbox'][1]:.0f}]")
    return 0


def cmd_find(args) -> int:
    d = _load(args.doc)
    if not args.query:
        _die("empty query")
    rx = None
    if args.regex:
        try:
            rx = re.compile(args.query, re.I)
        except re.error as exc:
            _die(f"bad regex: {exc}")
    q = args.query.lower()
    hits = []
    for b in d["blocks"]:
        t = b["text"]
        if rx:
            m = rx.search(t)
            ok = bool(m)
        else:
            ok = q in t.lower()
        if not ok:
            continue
        hits.append(b)
    for t in d["tables"]:
        flat = " | ".join(" | ".join(r) for r in t["grid"])
        ok = (rx.search(flat) if rx else q in flat.lower())
        if ok:
            hits.append({"block_id": t["table_id"], "page": t["page"], "bbox": t["bbox"],
                         "role": "table", "text": flat[:400], "table": t})
    if not hits:
        print(f"NO MATCH for {args.query!r} across {len(d['blocks'])} blocks")
        return 1
    print(f"{len(hits)} match(es) for {args.query!r}")
    for h in hits[: args.k]:
        if h.get("role") == "table":
            print(f"\n== {h['block_id']} p{h['page']} bbox={[round(v) for v in h['bbox']]} (table)")
            print("   " + h["text"][:300])
            continue
        txt = h["text"]
        if len(txt) > args.width:
            i = txt.lower().find(q) if not rx else 0
            i = max(0, i)
            txt = ("..." if i > 40 else "") + txt[max(0, i - 40): i - 40 + args.width] + "..."
        print(f"\n== {_anchor(h)} role={h['role']} size={h['font']['size']}")
        print(f"   {txt}")
    return 0


def cmd_page(args) -> int:
    d = _load(args.doc)
    blocks = [b for b in d["blocks"] if b["page"] == args.page]
    if not blocks:
        _die(f"page {args.page} has no blocks (total pages {d['stats']['pages']})")
    print(f"PAGE {args.page} of {d['stats']['pages']}  blocks={len(blocks)}")
    for b in blocks:
        print(f"\n{_anchor(b)} role={b['role']} col={b['column']} size={b['font']['size']}"
              + (f" lvl={b['heading_level']}" if b["heading_level"] else ""))
        print("   " + b["text"][: args.width])
    return 0


def cmd_table(args) -> int:
    d = _load(args.doc)
    tabs = d["tables"]
    if args.id:
        tabs = [t for t in tabs if t["table_id"] == args.id]
        if not tabs:
            _die(f"no table {args.id}; have {[t['table_id'] for t in d['tables']]}")
    if not tabs:
        print("NO TABLES DETECTED")
        return 1
    from pdfcore.emit import _md_table
    for t in tabs:
        print(_md_table(t))
        if t["cells"]:
            spans = [c for c in t["cells"] if c["rowspan"] > 1 or c["colspan"] > 1]
            if spans:
                print("merged cells:")
                for c in spans[:12]:
                    print(f"  r{c['row']}c{c['col']} rowspan={c['rowspan']} "
                          f"colspan={c['colspan']} {c['text'][:60]!r}")
    return 0


def cmd_selftest(args) -> int:
    """Verify the geometry primitives on synthetic pages (no PDF needed)."""
    from pdfcore.engines import Page, Seg, Span
    from pdfcore.layout import content_bbox, detect_columns, column_bounds_from_gutters, build_order

    fails: list[str] = []

    def mk(page, x0, y0, x1, y1, text, size=10.0):
        return Seg(x0=x0, y0=y0, x1=x1, y1=y1, text=text,
                   spans=[Span(x0, y0, x1, y1, text, size)])

    # --- two columns, 40 lines each ------------------------------------- #
    pg = Page(number=1, width=612, height=792)
    segs = []
    for i in range(40):
        segs.append(mk(pg, 54, 80 + i * 12, 290, 88 + i * 12, f"left{i}", 10))
        segs.append(mk(pg, 322, 80 + i * 12, 558, 88 + i * 12, f"right{i}", 10))
    cbox = content_bbox(pg, segs)
    pg.segs = segs
    for i, s in enumerate(pg.segs):
        s.seg_id = i
    gutters, _ = detect_columns(pg, segs, cbox)
    if not gutters:
        fails.append("two-column: no gutter found")
    cols = column_bounds_from_gutters(cbox, gutters)
    if len(cols) != 2:
        fails.append(f"two-column: expected 2 columns, got {len(cols)}")
    bands, order = build_order(pg, segs, cbox, gutters, cols)
    kinds = [k for _, k, _ in order]
    # every left segment must come before every right segment in a column layout
    left_pos = [i for i, (sid, c, b) in enumerate(order) if segs[sid].text.startswith("left")]
    right_pos = [i for i, (sid, c, b) in enumerate(order) if segs[sid].text.startswith("right")]
    if left_pos and right_pos and max(left_pos) > min(right_pos):
        fails.append("two-column: reading order interleaves columns")

    # --- spanning title above two columns ------------------------------- #
    title = mk(pg, 54, 40, 558, 62, "A title that spans both columns", 16)
    segs2 = [title] + segs
    pg.segs = segs2
    for i, s in enumerate(pg.segs):
        s.seg_id = i
    cbox2 = content_bbox(pg, segs2)
    g2, _ = detect_columns(pg, segs2, cbox2)
    cols2 = column_bounds_from_gutters(cbox2, g2)
    bands2, order2 = build_order(pg, segs2, cbox2, g2, cols2)
    first = segs2[order2[0][0]].text
    if not first.startswith("A title"):
        fails.append(f"spanning title: first block was {first!r}")
    if order2[0][0] != 0:
        fails.append("spanning title: order did not start at the title")

    # --- word join / hyphenation --------------------------------------- #
    from pdfcore.blocks import _join_lines
    if _join_lines(["inter-", "national"]) != "international":
        fails.append("hyphenation: 'inter-' + 'national' not joined")
    if _join_lines(["hello", "world"]) != "hello world":
        fails.append("wrapping: plain lines not space-joined")
    if _join_lines(["中文", "换行"]) != "中文换行":
        fails.append("CJK line join inserted a space")

    # --- sub/superscript markup ---------------------------------------- #
    from pdfcore.blocks import span_markup
    s = Seg(x0=0, y0=0, x1=60, y1=10, text="E=mc2",
            spans=[Span(0, 0, 30, 10, "E=mc", 10),
                   Span(30, 0, 40, 6, "2", 7)])
    markup, stats = span_markup(s)
    if "^{2}" not in markup:
        fails.append(f"superscript: markup was {markup!r}")

    if fails:
        print("SELFTEST FAILED")
        for f in fails:
            print("  - " + f)
        return 1
    print("SELFTEST OK (2 checks: column order, spanning title, line join, superscript)")
    return 0


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="pdfstruct", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("doctor", help="report engine availability")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("parse", help="parse a PDF")
    p.add_argument("file")
    p.add_argument("-o", "--out", default=None, help="output directory")
    p.add_argument("--stem", default=None)
    p.add_argument("--prefer", default=None, help="pymupdf|pdfplumber|pdftotext|raw-stream")
    p.add_argument("--ocr", action="store_true", help="force OCR on pages without a text layer")
    p.add_argument("--no-ocr", action="store_true", help="never fall back to OCR")
    p.add_argument("--no-geometric-tables", action="store_true")
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("digest", help="compact map of a parsed document")
    p.add_argument("doc")
    p.add_argument("--max-headings", type=int, default=60)
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("outline", help="heading tree")
    p.add_argument("doc")
    p.set_defaults(func=cmd_outline)

    p = sub.add_parser("find", help="search blocks with anchors")
    p.add_argument("doc")
    p.add_argument("query")
    p.add_argument("--regex", action="store_true")
    p.add_argument("-k", type=int, default=10)
    p.add_argument("--width", type=int, default=320)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("page", help="blocks on one page")
    p.add_argument("doc")
    p.add_argument("page", type=int)
    p.add_argument("--width", type=int, default=400)
    p.set_defaults(func=cmd_page)

    p = sub.add_parser("table", help="tables as Markdown")
    p.add_argument("doc")
    p.add_argument("--id", default=None)
    p.set_defaults(func=cmd_table)

    p = sub.add_parser("selftest", help="internal parser checks")
    p.set_defaults(func=cmd_selftest)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
