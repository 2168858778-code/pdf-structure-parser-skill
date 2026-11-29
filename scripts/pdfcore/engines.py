"""PDF engine adapters.

Every engine is normalised into the same geometry model so that all downstream
layout reasoning (reading order, columns, tables, headings) is engine agnostic.

Model
-----
Span   : one run of text sharing a font/size/position (the smallest atom).
Seg    : a visual line *segment* -- one horizontal run of a line that does not
         cross a large horizontal gap.  A two-column line produces two Segs.
Page   : width/height/rotation + Seg list + images + vector drawings + flags.

Why segments and not "lines": the single most common reading-order failure in
PDF extraction is a line that physically contains text from two columns.  If we
keep such a line as one atom we can never order it correctly.  Splitting on
large horizontal gaps makes the failure recoverable downstream.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from typing import Any


# --------------------------------------------------------------------------- #
# model
# --------------------------------------------------------------------------- #

@dataclass
class Span:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    size: float = 0.0
    flags: int = 0
    font: str = ""

    @property
    def bold(self) -> bool:
        return bool(self.flags & 16) or "bold" in self.font.lower() or "heavy" in self.font.lower()

    @property
    def italic(self) -> bool:
        return bool(self.flags & 2) or "italic" in self.font.lower() or "oblique" in self.font.lower()

    @property
    def superscript(self) -> bool:
        return bool(self.flags & 1)


@dataclass
class Seg:
    """A horizontal run of one visual line, bounded by large gaps."""
    x0: float
    y0: float
    x1: float
    y1: float
    spans: list[Span] = field(default_factory=list)
    text: str = ""
    consumed: bool = False          # claimed by a table / equation / caption
    in_table: bool = False          # text belongs to a detected table
    merged_into: int | None = None  # re-joined into another segment's text
    seg_id: int = -1

    # -- derived ---------------------------------------------------------- #
    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def size(self) -> float:
        """Dominant font size measured by character count."""
        if not self.spans:
            return 0.0
        best, best_n = 0.0, -1
        acc: dict[float, int] = {}
        for sp in self.spans:
            acc[round(sp.size, 1)] = acc.get(round(sp.size, 1), 0) + len(sp.text.strip())
        for s, n in acc.items():
            if n > best_n:
                best, best_n = s, n
        return best

    @property
    def bold(self) -> bool:
        n = sum(len(s.text.strip()) for s in self.spans if s.bold)
        tot = sum(len(s.text.strip()) for s in self.spans) or 1
        return n / tot > 0.6

    @property
    def italic(self) -> bool:
        n = sum(len(s.text.strip()) for s in self.spans if s.italic)
        tot = sum(len(s.text.strip()) for s in self.spans) or 1
        return n / tot > 0.6

    @property
    def font(self) -> str:
        if not self.spans:
            return ""
        return max(self.spans, key=lambda s: len(s.text)).font


@dataclass
class Page:
    number: int                      # 1-based
    width: float
    height: float
    segs: list[Seg] = field(default_factory=list)
    images: list[dict[str, Any]] = field(default_factory=list)
    drawings: list[dict[str, Any]] = field(default_factory=list)
    margin_text: list[dict[str, Any]] = field(default_factory=list)  # rotated / marginal
    rotation: int = 0
    has_text_layer: bool = True
    ocr_used: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def chars(self) -> int:
        return sum(len(s.text) for s in self.segs)


@dataclass
class Doc:
    path: str
    pages: list[Page]
    engine: str
    engine_version: str = ""
    geometry: bool = True
    degraded: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def n_pages(self) -> int:
        return len(self.pages)

    def sha256(self) -> str:
        h = hashlib.sha256()
        with open(self.path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()


# --------------------------------------------------------------------------- #
# helpers shared by word-based engines
# --------------------------------------------------------------------------- #

_CJK = re.compile(
    "[\u2e80-\u2fff\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]"
)


def is_cjk(ch: str) -> bool:
    return bool(_CJK.match(ch))


def join_words(words: list[Span], gap_split: float) -> list[Seg]:
    """Group word spans into segments, splitting on gaps wider than gap_split."""
    if not words:
        return []
    words = sorted(words, key=lambda s: (round(s.y0, 1), s.x0))
    # cluster into rough lines by vertical overlap of the word boxes
    lines: list[list[Span]] = []
    for w in words:
        placed = False
        for ln in lines:
            ref = ln[0]
            # same baseline band: vertical overlap > 50% of the smaller height
            ov = min(ref.y1, w.y1) - max(ref.y0, w.y0)
            h = min(ref.y1 - ref.y0, w.y1 - w.y0)
            if h > 0 and ov / h > 0.55 and abs(w.y1 - ref.y1) < max(3.0, 0.6 * h):
                ln.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])

    segs: list[Seg] = []
    for ln in lines:
        ln.sort(key=lambda s: s.x0)
        cur: list[Span] = [ln[0]]
        for w in ln[1:]:
            gap = w.x0 - cur[-1].x1
            if gap > gap_split:
                segs.append(_mkseg(cur))
                cur = [w]
            else:
                cur.append(w)
        segs.append(_mkseg(cur))
    segs.sort(key=lambda s: (round(s.y0, 1), s.x0))
    return segs


def repair_diacritics(text: str) -> str:
    """Recompose split accents produced by LaTeX T1/OT1 font encodings.

    A huge fraction of TeX-produced PDFs encode ``é`` as two glyphs: the accent
    and then the base letter, in that order.  Naive extraction yields
    ``Activit´e`` / ```equilibre`` / ``num´erique`` -- readable to a human,
    corrupt to every downstream comparison, translation and search.  This
    recomposes them with NFC so the emitted text matches the printed page.

    Guards that keep this from eating mathematics:
    * ``^`` and ``~`` are only treated as accents when a Latin letter follows
      immediately, so ``x^2`` and ``n~m`` survive untouched;
    * a mark with no recognisable base is left as a literal character.
    """
    if not text or not any(c in _ACCENTS for c in text):
        return text
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c not in _ACCENTS:
            out.append(c)
            i += 1
            continue
        comb = _ACCENTS[c]
        strict = c in "^~"                       # only ever "accent then base"

        # (1) accent immediately followed by its base letter  -- the T1 case
        if i + 1 < n and text[i + 1].isalpha() and text[i + 1].isascii():
            out.append(unicodedata.normalize("NFC", text[i + 1] + comb))
            i += 2
            continue
        # (2) accent, a space, then the base letter (kerning split)
        if (i + 2 < n and text[i + 1] == " " and text[i + 2].isalpha()
                and text[i + 2].isascii()):
            comp = unicodedata.normalize("NFC", text[i + 2] + comb)
            if out and out[-1].isalpha() and not out[-1].isascii():
                out.append(comp)                 # base already composed
            else:
                out.append(" ")
                out.append(comp)
            i += 3
            continue
        # (3) accent trailing a base already emitted
        if (not strict and out and out[-1].isalpha() and out[-1].isascii()
                and (i + 1 >= n or not text[i + 1].isalnum())):
            out[-1] = unicodedata.normalize("NFC", out[-1] + comb)
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


_ACCENTS = {
    "\u00b4": "\u0301",   # ´ acute
    "\u0060": "\u0300",   # ` grave
    "\u00a8": "\u0308",   # ¨ diaeresis
    "\u00b8": "\u0327",   # ¸ cedilla
    "\u02c6": "\u0302",   # ˆ circumflex
    "\u02dc": "\u0303",   # ˜ tilde
    "\u02c7": "\u030c",   # ˇ caron
    "\u00af": "\u0304",   # ¯ macron
    "\u02d8": "\u0306",   # ˘ breve
    "\u02da": "\u030a",   # ˚ ring
    "\u02d9": "\u0307",   # ˙ dot above
    "^": "\u0302",
    "~": "\u0303",
    "`": "\u0300",
}

_LIG = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
        "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"}


def repair_ligatures(text: str) -> str:
    """Expand presentation-form ligatures (ﬁ -> fi)."""
    if not any(c in _LIG for c in text):
        return text
    for k, v in _LIG.items():
        text = text.replace(k, v)
    return text


class PDFError(Exception):
    """A PDF that cannot be read, with a machine-readable reason."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def check_openable(path: str, pdf) -> None:
    """Fail loudly and specifically instead of returning an empty document."""
    if getattr(pdf, "needs_pass", False) or getattr(pdf, "is_encrypted", False):
        if pdf.needs_pass:
            if not pdf.authenticate(""):
                raise PDFError("encrypted", "PDF is password protected; "
                                           "supply an unencrypted copy")
    if pdf.page_count == 0:
        raise PDFError("unreadable",
                       "PDF reports 0 pages -- usually a truncated download or a "
                       "damaged cross-reference table; re-fetch the file")


def _mkseg(spans: list[Span]) -> Seg:
    text_parts: list[str] = []
    prev: Span | None = None
    for sp in spans:
        t = sp.text
        if not t:
            continue
        # repair on the span so markup reconstruction sees the same characters
        t2 = repair_ligatures(repair_diacritics(t))
        if t2 != t:
            sp.text = t2
            t = t2
        if prev is not None:
            gap = sp.x0 - prev.x1
            # insert a synthetic space when the PDF omitted one but geometry
            # says there was a word boundary
            if (
                gap > 0.22 * max(sp.size, 1.0)
                and not text_parts[-1].endswith(" ")
                and not t.startswith(" ")
                and not (is_cjk(text_parts[-1][-1]) and is_cjk(t[0]))
            ):
                text_parts.append(" ")
        text_parts.append(t)
        prev = sp
    text = "".join(text_parts)
    text = re.sub(r"[ \t\u00a0]+", " ", text).strip()
    return Seg(
        x0=min(s.x0 for s in spans),
        y0=min(s.y0 for s in spans),
        x1=max(s.x1 for s in spans),
        y1=max(s.y1 for s in spans),
        spans=spans,
        text=text,
    )


def _gap_split_threshold(segs_sizes: list[float]) -> float:
    if not segs_sizes:
        return 10.0
    s = sorted(segs_sizes)[len(segs_sizes) // 2]
    return max(6.0, 1.15 * s)


# --------------------------------------------------------------------------- #
# engine: PyMuPDF  (preferred -- full geometry, fonts, tables, drawings)
# --------------------------------------------------------------------------- #

class PyMuPDFEngine:
    name = "pymupdf"

    def __init__(self) -> None:
        import pymupdf  # noqa: F401  (import guard)
        self._fitz = pymupdf
        self.version = getattr(pymupdf, "__version__", "?")

    @staticmethod
    def available() -> bool:
        try:
            import pymupdf  # noqa: F401
            return True
        except Exception:
            return False

    def load(self, path: str, ocr: bool = False) -> Doc:
        fitz = self._fitz
        pdf = fitz.open(path)
        check_openable(path, pdf)
        pages: list[Page] = []
        for i in range(pdf.page_count):
            pg = pdf[i]
            page = Page(number=i + 1, width=pg.rect.width, height=pg.rect.height,
                        rotation=int(pg.rotation or 0))
            raw_words: list[Span] = []
            try:
                d = pg.get_text("dict")
            except Exception as exc:  # pragma: no cover - broken page
                page.notes.append(f"get_text failed: {exc}")
                d = {"blocks": []}
            for blk in d.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                for line in blk.get("lines", []):
                    d = line.get("dir", (1, 0))
                    if len(d) >= 2 and abs(d[1]) > 0.15:
                        # rotated text (arXiv side stamp, vertical labels).  It is
                        # real text, but it is not part of the body flow; keeping
                        # it here stops it from being spliced into a paragraph.
                        txt = "".join(sp.get("text", "") for sp in line.get("spans", [])).strip()
                        if txt:
                            bb = line.get("bbox", (0, 0, 0, 0))
                            page.margin_text.append({
                                "text": txt, "bbox": [round(v, 2) for v in bb],
                                "reason": "rotated",
                            })
                        continue
                    spans = sorted(line.get("spans", []), key=lambda s: s["bbox"][0])
                    for sp in spans:
                        txt = sp.get("text", "")
                        if not txt:
                            continue
                        bb = sp["bbox"]
                        raw_words.append(Span(
                            x0=bb[0], y0=bb[1], x1=bb[2], y1=bb[3],
                            text=txt,
                            size=float(sp.get("size", 0) or 0),
                            flags=int(sp.get("flags", 0) or 0),
                            font=sp.get("font", "") or "",
                        ))
            sizes = [w.size for w in raw_words if w.text.strip()]
            page.segs = join_words(raw_words, _gap_split_threshold(sizes))
            page.has_text_layer = len([w for w in raw_words if w.text.strip()]) >= 3

            try:
                for im in pg.get_images(full=True):
                    xref = im[0]
                    for r in pg.get_image_rects(xref):
                        page.images.append({"bbox": [r.x0, r.y0, r.x1, r.y1], "xref": xref})
            except Exception:
                pass
            try:
                for dr in pg.get_drawings():
                    r = dr.get("rect")
                    if r is None:
                        continue
                    if r.width < 3 or r.height < 3:
                        continue
                    page.drawings.append({
                        "bbox": [r.x0, r.y0, r.x1, r.y1],
                        "kind": "fill" if dr.get("fill") else "stroke",
                        "n_items": len(dr.get("items", [])),
                    })
            except Exception:
                pass

            if ocr and not page.has_text_layer:
                self._ocr_page(pg, page)

            pages.append(page)
        doc = Doc(path=path, pages=pages, engine=self.name, engine_version=self.version)
        pdf.close()
        return doc

    # -- optional OCR fallback ------------------------------------------- #
    def _ocr_page(self, pg, page: Page) -> None:
        """Render + tesseract.  Only used when there is no text layer."""
        import tempfile
        if not shutil.which("tesseract"):
            page.notes.append("no text layer; tesseract not installed, OCR skipped")
            return
        try:
            pix = pg.get_pixmap(dpi=300)
            with tempfile.TemporaryDirectory() as td:
                png = os.path.join(td, "p.png")
                pix.save(png)
                out = subprocess.run(
                    ["tesseract", png, "stdout", "--psm", "3", "tsv"],
                    capture_output=True, text=True, timeout=180,
                ).stdout
            spans: list[Span] = []
            for row in out.splitlines()[1:]:
                cols = row.split("\t")
                if len(cols) < 12:
                    continue
                try:
                    conf = float(cols[10])
                except ValueError:
                    continue
                txt = cols[11]
                if conf < 30 or not txt.strip():
                    continue
                left, top, wid, hgt = (float(cols[6]), float(cols[7]),
                                       float(cols[8]), float(cols[9]))
                spans.append(Span(left, top, left + wid, top + hgt, txt,
                                  size=hgt * 0.8, flags=0, font="ocr"))
            if spans:
                page.segs = join_words(spans, _gap_split_threshold([s.size for s in spans]))
                page.has_text_layer = True
                page.ocr_used = True
        except Exception as exc:
            page.notes.append(f"OCR failed: {exc}")


# --------------------------------------------------------------------------- #
# engine: pdfplumber
# --------------------------------------------------------------------------- #

class PdfplumberEngine:
    name = "pdfplumber"

    @staticmethod
    def available() -> bool:
        try:
            import pdfplumber  # noqa: F401
            return True
        except Exception:
            return False

    def load(self, path: str, ocr: bool = False) -> Doc:
        import pdfplumber
        pages: list[Page] = []
        with pdfplumber.open(path) as pdf:
            for i, pg in enumerate(pdf.pages):
                page = Page(number=i + 1, width=float(pg.width), height=float(pg.height),
                            rotation=int(pg.rotation or 0))
                words = pg.extract_words(extra_attrs=["size"], keep_blank_chars=False) or []
                spans = [
                    Span(float(w["x0"]), float(w["top"]), float(w["x1"]), float(w["bottom"]),
                         w["text"], size=float(w.get("size") or 0))
                    for w in words
                ]
                page.segs = join_words(spans, _gap_split_threshold([s.size for s in spans]))
                page.has_text_layer = len(spans) >= 3
                try:
                    for im in pg.images:
                        page.images.append({"bbox": [im["x0"], im["top"], im["x1"], im["bottom"]],
                                            "xref": None})
                except Exception:
                    pass
                try:
                    for rect in pg.rects:
                        page.drawings.append({"bbox": [rect["x0"], rect["top"],
                                                       rect["x1"], rect["bottom"]],
                                              "kind": "rect", "n_items": 1})
                except Exception:
                    pass
                pages.append(page)
        import pdfplumber as _pp
        return Doc(path=path, pages=pages, engine=self.name,
                   engine_version=getattr(_pp, "__version__", "?"))


# --------------------------------------------------------------------------- #
# engine: poppler pdftotext -bbox-layout
# --------------------------------------------------------------------------- #

class PopplerEngine:
    name = "pdftotext"

    @staticmethod
    def available() -> bool:
        return bool(shutil.which("pdftotext"))

    def load(self, path: str, ocr: bool = False) -> Doc:
        import xml.etree.ElementTree as ET
        r = subprocess.run(
            ["pdftotext", "-bbox-layout", "-q", path, "-"],
            capture_output=True, text=True, timeout=300,
        )
        if r.returncode != 0 and not r.stdout:
            raise RuntimeError(f"pdftotext failed: {r.stderr[:400]}")
        # poppler emits XHTML with a default namespace
        txt = re.sub(r'xmlns="[^"]+"', "", r.stdout)
        root = ET.fromstring(txt)
        pages: list[Page] = []
        for i, pg in enumerate(root.iter("page")):
            w = float(pg.get("width", 612))
            h = float(pg.get("height", 792))
            page = Page(number=i + 1, width=w, height=h)
            spans: list[Span] = []
            for word in pg.iter("word"):
                t = (word.text or "")
                if not t.strip():
                    continue
                spans.append(Span(
                    float(word.get("xMin", 0)), float(word.get("yMin", 0)),
                    float(word.get("xMax", 0)), float(word.get("yMax", 0)),
                    t, size=float(word.get("yMax", 0)) - float(word.get("yMin", 0)),
                ))
            page.segs = join_words(spans, _gap_split_threshold([s.size for s in spans]))
            page.has_text_layer = len(spans) >= 3
            pages.append(page)
        d = Doc(path=path, pages=pages, engine=self.name, engine_version="poppler")
        d.notes.append("pdftotext path: no font weight/style information; "
                       "headings inferred from size and pattern only")
        return d


# --------------------------------------------------------------------------- #
# engine: pure-python last resort (no third-party deps, no geometry)
# --------------------------------------------------------------------------- #

class RawStreamEngine:
    """Decode PDF content streams with zlib and harvest Tj/TJ strings.

    This exists so the skill never fails outright on a machine with no PDF
    library.  It has no coordinates, so reading order is whatever the content
    stream says and multi-column pages come out interleaved.  Callers must
    treat `geometry=False` as a hard downgrade and say so in the output.
    """

    name = "raw-stream"
    version = "0.2"

    @staticmethod
    def available() -> bool:
        return True

    def load(self, path: str, ocr: bool = False) -> Doc:
        import zlib
        data = open(path, "rb").read()
        n_pages = len(re.findall(rb"/Type\s*/Page[^s]", data)) or 1
        texts: list[list[str]] = []
        for m in re.finditer(rb"stream\r?\n", data):
            start = m.end()
            end = data.find(b"endstream", start)
            if end < 0:
                continue
            blob = data[start:end]
            try:
                blob = zlib.decompress(blob)
            except Exception:
                try:
                    blob = zlib.decompressobj().decompress(blob)
                except Exception:
                    continue
            if b"Tj" not in blob and b"TJ" not in blob:
                continue
            texts.append(self._stream_text(blob))
        # naive page attribution: spread stream groups evenly over page count
        pages: list[Page] = []
        per = max(1, len(texts) // n_pages) if texts else 1
        for i in range(n_pages):
            chunk = texts[i * per:(i + 1) * per] if texts else []
            lines = [ln for grp in chunk for ln in grp if ln.strip()]
            page = Page(number=i + 1, width=612, height=792, has_text_layer=bool(lines))
            page.segs = [Seg(x0=0, y0=float(j), x1=0, y1=float(j) + 1, text=ln,
                             spans=[Span(0, float(j), 0, float(j) + 1, ln)])
                         for j, ln in enumerate(lines)]
            page.notes.append("geometry unavailable in raw-stream mode; "
                              "page attribution is approximate")
            pages.append(page)
        doc = Doc(path=path, pages=pages, engine=self.name,
                  engine_version=self.version, geometry=False, degraded=True)
        doc.notes.append("FALLBACK ENGINE: no coordinates, no table detection, "
                         "no column detection, approximate page mapping")
        return doc

    @staticmethod
    def _stream_text(blob: bytes) -> list[str]:
        out: list[str] = []
        buf: list[str] = []

        def flush() -> None:
            if buf:
                out.append("".join(buf))
                buf.clear()

        i = 0
        n = len(blob)
        while i < n:
            c = blob[i:i + 2]
            if c == b"Tj" or c == b"TJ" or c == b"'" or c == b'"':
                i += 1
                continue
            if c == b"T*" or c == b"Td" or c == b"TD" or c == b"ET":
                flush()
                i += 2
                continue
            if blob[i:i + 1] == b"(":
                s, i = _read_pdf_string(blob, i)
                buf.append(s)
                continue
            if blob[i:i + 1] == b"<" and blob[i:i + 2] != b"<<":
                j = blob.find(b">", i)
                if j < 0:
                    break
                buf.append(_decode_hex(blob[i + 1:j]))
                i = j + 1
                continue
            i += 1
        flush()
        return [s for s in out]


def _read_pdf_string(blob: bytes, i: int) -> tuple[str, int]:
    assert blob[i:i + 1] == b"("
    i += 1
    depth = 1
    raw = bytearray()
    while i < len(blob) and depth:
        ch = blob[i:i + 1]
        if ch == b"\\":
            i += 1
            if i >= len(blob):
                break
            e = blob[i:i + 1]
            raw += {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b",
                    b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}.get(e, e)
            i += 1
            continue
        if ch == b"(":
            depth += 1
        elif ch == b")":
            depth -= 1
            if depth == 0:
                i += 1
                break
        raw += ch
        i += 1
    return raw.decode("latin-1", "replace"), i


def _decode_hex(h: bytes) -> str:
    h = re.sub(rb"\s+", b"", h)
    if len(h) % 2:
        h += b"0"
    try:
        b = bytes.fromhex(h.decode("ascii"))
    except Exception:
        return ""
    if b[:2] in (b"\xfe\xff",):          # UTF-16BE BOM
        return b[2:].decode("utf-16-be", "replace")
    return b.decode("latin-1", "replace")


# --------------------------------------------------------------------------- #
# engine selection
# --------------------------------------------------------------------------- #

ENGINES = [PyMuPDFEngine, PdfplumberEngine, PopplerEngine, RawStreamEngine]


def pick_engine(prefer: str | None = None):
    """Return an instantiated engine, preferring full-geometry ones."""
    order = ENGINES
    if prefer:
        order = sorted(ENGINES, key=lambda e: 0 if e.name == prefer else 1)
    for cls in order:
        try:
            if not cls.available():
                continue
            return cls()
        except Exception:
            continue
    return RawStreamEngine()


def engine_report() -> list[dict[str, Any]]:
    rows = []
    for cls in ENGINES:
        row: dict[str, Any] = {"engine": cls.name}
        try:
            row["available"] = bool(cls.available())
        except Exception as exc:
            row["available"] = False
            row["error"] = str(exc)
        if row["available"]:
            try:
                inst = cls()
                row["version"] = getattr(inst, "version", "")
                row["geometry"] = cls.name != "raw-stream"
            except Exception as exc:
                row["available"] = False
                row["error"] = str(exc)
        rows.append(row)
    rows.append({"engine": "tesseract", "available": bool(shutil.which("tesseract")),
                 "note": "OCR fallback for pages without a text layer"})
    rows.append({"engine": "pdftoppm", "available": bool(shutil.which("pdftoppm")),
                 "note": "page rasterising for figure / scan checks"})
    return rows


def load_document(path: str, prefer: str | None = None, ocr: bool = False) -> Doc:
    if not os.path.exists(path):
        raise PDFError("missing", f"no such file: {path}")
    if os.path.getsize(path) == 0:
        raise PDFError("empty", f"file is 0 bytes: {path}")
    with open(path, "rb") as fh:
        head = fh.read(1024)
    if b"%PDF" not in head:
        raise PDFError("not_a_pdf", "file does not start with %PDF "
                                    "(an HTML error page or a .doc renamed?)")
    errors: list[str] = []
    for cls in ENGINES:
        try:
            if not cls.available():
                continue
        except Exception:
            continue
        if prefer and cls.name != prefer:
            continue
        try:
            return cls().load(path, ocr=ocr)
        except PDFError:
            raise
        except Exception as exc:
            errors.append(f"{cls.name}: {type(exc).__name__}: {exc}")
    # no preferred engine succeeded -- try the rest
    for cls in ENGINES:
        try:
            if not cls.available():
                continue
        except Exception:
            continue
        try:
            return cls().load(path, ocr=ocr)
        except PDFError:
            raise
        except Exception as exc:
            errors.append(f"{cls.name}: {type(exc).__name__}: {exc}")
    raise PDFError("engine_failed", "; ".join(errors[-4:]) or "no engine available")


# --------------------------------------------------------------------------- #
# text utilities used by several modules
# --------------------------------------------------------------------------- #

def nfkc(s: str) -> str:
    """Normalise for *comparison only* -- never for emitted text."""
    return unicodedata.normalize("NFKC", s)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
