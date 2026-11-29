"""Paragraph assembly, block classification and symbol fidelity.

Segment -> paragraph is the step where "no lost lines" and "no stitched
sentences" are won or lost.  The rules are deliberately conservative and every
merge is recorded so a reader can undo it.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .engines import Doc, Page, Seg, is_cjk

# --------------------------------------------------------------------------- #
# patterns
# --------------------------------------------------------------------------- #

FIG_CAP = re.compile(
    r"^\s*(?:fig(?:ure)?s?\.?|scheme|chart|plate|照片|插图)\s*"
    r"(?P<num>[0-9]+(?:[.\-–][0-9]+)*[a-zA-Z]?)\s*[.:|:：]?\s*(?P<rest>.*)$", re.I)
TAB_CAP = re.compile(
    r"^\s*(?:tab(?:le)?s?\.?|表|表格)\s*"
    r"(?P<num>[0-9]+(?:[.\-–][0-9]+)*[a-zA-Z]?)\s*[.:|:：]?\s*(?P<rest>.*)$", re.I)
EQ_NUM_TAIL = re.compile(r"\((\d{1,3}[a-zA-Z]?)\)\s*$")

NUM_HEAD = re.compile(r"^(?P<num>\d{1,2}(?:\.\d{1,3}){0,4})\.?(?:\s+|$)(?P<title>.+)$")
ROMAN_HEAD = re.compile(r"^(?P<num>[IVXLC]{1,7})\.(?:\s+|$)(?P<title>.+)$")
LETTER_HEAD = re.compile(r"^(?P<num>[A-Z])\.(?:\s+|$)(?P<title>.+)$")
CN_HEAD = re.compile(r"^(?P<num>[一二三四五六七八九十百]+[、.．]|第[一二三四五六七八九十百\d]+[章节部分])\s*(?P<title>.*)$")
CN_HEAD2 = re.compile(r"^(?P<num>[（(][一二三四五六七八九十\d]{1,3}[)）])\s*(?P<title>.*)$")

ABSTRACT_HEADS = {"abstract", "summary", "摘要", "内容摘要", "摘 要"}
REF_HEADS = {"references", "reference", "bibliography", "literature cited",
             "works cited", "参考文献", "引用文献"}
ACK_HEADS = {"acknowledgements", "acknowledgments", "致谢", "鸣谢"}
APPENDIX_HEADS = {"appendix", "appendices", "附录", "supplementary information"}
INTRO_HEADS = {"introduction", "引言", "绪论", "前言"}

AFFIL_RE = re.compile(
    r"(universit|institut|department|departamento|laborator|college|school|academy|"
    r"centre|center|research|inc\.|ltd|corp|大学|学院|研究所|实验室|研究院)", re.I)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

MATH_CHARS = set("=+−–-×÷∑∏∫∬√∂∇±∓≤≥≪≫≠≈≡∞∝∈∉⊂⊃∪∩→←↔⇒⇔∀∃πθλμσφωαβγδεζηκνξρτχψΔΩΣΠΛΘΦΨ°′″·⋅∘⊕⊗≈‰µℓℏ^")
GREEK_RANGE = set(chr(c) for c in range(0x370, 0x400))

FOOTNOTE_START = re.compile(r"^\s*(?:[\*\†\‡\§\¶]\s*|\d{1,2}\s*[.)]?\s+|[a-z]\)\s+)")
REF_ITEM = re.compile(r"^\s*(?:\[\d{1,3}\]|\(\d{1,3}\)|\d{1,3}\.\s)")

# Adobe Symbol font code -> Unicode.  Old papers embed Greek this way and a
# naive extractor returns latin letters, which silently corrupts every formula.
SYMBOL_MAP = {
    "a": "α", "b": "β", "c": "χ", "d": "δ", "e": "ε", "f": "φ", "g": "γ",
    "h": "η", "i": "ι", "j": "ϕ", "k": "κ", "l": "λ", "m": "μ", "n": "ν",
    "o": "ο", "p": "π", "q": "θ", "r": "ρ", "s": "σ", "t": "τ", "u": "υ",
    "v": "ϖ", "w": "ω", "x": "ξ", "y": "ψ", "z": "ζ",
    "A": "Α", "B": "Β", "C": "Χ", "D": "Δ", "E": "Ε", "F": "Φ", "G": "Γ",
    "H": "Η", "I": "Ι", "J": "ϑ", "K": "Κ", "L": "Λ", "M": "Μ", "N": "Ν",
    "O": "Ο", "P": "Π", "Q": "Θ", "R": "Ρ", "S": "Σ", "T": "Τ", "U": "Υ",
    "V": "ς", "W": "Ω", "X": "Ξ", "Y": "Ψ", "Z": "Ζ",
    "∑": "∑", "∏": "∏", "∫": "∫", "∂": "∂", "∞": "∞", "≤": "≤", "≥": "≥",
    "≠": "≠", "≈": "≈", "≡": "≡", "→": "→", "←": "←", "↔": "↔", "⇒": "⇒",
    "±": "±", "×": "×", "÷": "÷", "⊗": "⊗", "⊕": "⊕", "∈": "∈", "∉": "∉",
    "⊂": "⊂", "⊃": "⊃", "∪": "∪", "∩": "∩", "∧": "∧", "∨": "∨", "¬": "¬",
    "∀": "∀", "∃": "∃", "∅": "∅", "∇": "∇", "√": "√", "∠": "∠", "⊥": "⊥",
    "∥": "∥", "∼": "∼", "≅": "≅", "∝": "∝", "∴": "∴", "∵": "∵",
}

LIGATURES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi",
             "\ufb04": "ffl", "\ufb05": "st", "\ufb06": "st"}


def desymbol(text: str, font: str) -> tuple[str, bool]:
    """Map Adobe Symbol codes to Greek. Returns (text, transformed)."""
    if "symbol" not in (font or "").lower() and "greek" not in (font or "").lower():
        return text, False
    out = []
    changed = False
    for ch in text:
        rep = SYMBOL_MAP.get(ch)
        if rep and rep != ch:
            out.append(rep)
            changed = True
        else:
            out.append(ch)
    return "".join(out), changed


def unfuck_ligatures(text: str) -> str:
    for k, v in LIGATURES.items():
        text = text.replace(k, v)
    return text


# --------------------------------------------------------------------------- #
# span-level markup (sub/superscript recovery)
# --------------------------------------------------------------------------- #

def span_markup(seg: Seg) -> tuple[str, dict[str, int]]:
    """Rebuild `_{}` / `^{}` markup for one segment.

    The raw text is never modified -- the markup is an additional rendering so
    that a formula can still be read as a formula without falsifying the
    extraction.
    """
    spans = [s for s in seg.spans if s.text]
    stats = {"sup": 0, "sub": 0}
    if len(spans) <= 1:
        return seg.text, stats
    base = max(spans, key=lambda s: len(s.text.strip()))
    bsize = base.size or max(s.size for s in spans) or 1.0
    by1 = base.y1
    by0 = base.y0
    parts: list[str] = []
    mode = None
    buf: list[str] = []

    def flush() -> None:
        nonlocal buf, mode
        if not buf:
            return
        txt = "".join(buf)
        if mode == "sup":
            parts.append("^{" + txt + "}")
        elif mode == "sub":
            parts.append("_{" + txt + "}")
        else:
            parts.append(txt)
        buf = []
        mode = None

    for sp in spans:
        t = sp.text
        small = sp.size <= 0.86 * bsize
        raised = sp.y1 <= by1 - 0.16 * bsize
        lowered = sp.y0 >= by0 + 0.16 * bsize
        if sp.superscript and small:
            want = "sup"
        elif small and raised:
            want = "sup"
        elif small and lowered:
            want = "sub"
        else:
            want = None
        if want != mode:
            flush()
            mode = want
        if want:
            stats[want] += 1
        buf.append(t)
    flush()
    return "".join(parts), stats


# --------------------------------------------------------------------------- #
# paragraph assembly
# --------------------------------------------------------------------------- #

@dataclass
class Para:
    seg_ids: list[int]
    page: int
    column: int
    band: int
    bbox: tuple[float, float, float, float]
    lines: list[str]
    text: str
    markup: str
    size: float
    bold: bool
    italic: bool
    font: str
    joins: list[dict[str, Any]] = field(default_factory=list)
    role: str = "body"
    heading_level: int | None = None
    number: str | None = None
    continues: bool = False
    centred: float = 0.0
    confidence: float = 0.9

    @property
    def y0(self) -> float:
        return self.bbox[1]


def _median_gap(segs: list[Seg]) -> float:
    gaps = []
    for i in range(1, len(segs)):
        g = segs[i].y0 - segs[i - 1].y1
        if 0 <= g < 200:
            gaps.append(g)
    if not gaps:
        return 3.0
    return max(1.0, statistics.median(gaps))


def _should_join(prev: Para, seg: Seg, gap: float, para_gap: float) -> bool:
    if seg.size and prev.size and abs(seg.size - prev.size) > 0.9:
        return False
    # a bold run at the start of a line, after roman text, is a heading set at
    # body size (very common in ACM/IEEE styles) -- not a sentence continuation
    if seg.bold and not prev.bold and len(seg.text) < 130:
        return False
    # ... and the roman text right after a short all-bold block is a new paragraph
    if prev.bold and not seg.bold and len(prev.lines) <= 2:
        return False
    if seg.bold != prev.bold and seg.size and prev.size and abs(seg.size - prev.size) > 0.3:
        return False
    if gap > para_gap:
        return False
    # a line that starts a new indent far to the right is a fresh paragraph
    if seg.x0 - prev.bbox[0] > 1.2 * (seg.size or 10):
        return False
    return True


def assemble_page(page: Page, layout, para_gap_factor: float = 0.75) -> list[Para]:
    body_segs = [s for s in page.segs
                 if s.text.strip() and s.seg_id not in layout.furniture_ids and not s.consumed]
    if not body_segs:
        return []
    by_col: dict[int, list[Seg]] = {}
    for sid, ci, bi in layout.order:
        s = page.segs[sid]
        by_col.setdefault(ci, []).append(s)
    para_gap = max(2.5, para_gap_factor * (statistics.median([s.size or 10 for s in body_segs]) or 10))

    out: list[Para] = []
    pos = {(sid): k for k, (sid, _, _) in enumerate(layout.order)}

    # walk the global reading order, cutting a paragraph at column/band changes
    cur: list[Seg] = []
    cur_col = cur_band = None

    def emit(segs: list[Seg]) -> None:
        if not segs:
            return
        lines = [s.text for s in segs]
        text = _join_lines(lines)
        markup_lines = [span_markup(s)[0] for s in segs]
        markup = _join_lines(markup_lines)
        bold_n = sum(1 for s in segs if s.bold)
        ital_n = sum(1 for s in segs if s.italic)
        sizes = [s.size for s in segs if s.size]
        bbox = (min(s.x0 for s in segs), min(s.y0 for s in segs),
                max(s.x1 for s in segs), max(s.y1 for s in segs))
        out.append(Para(
            centred=_centredness(bbox, cur_col, layout),
            seg_ids=[s.seg_id for s in segs],
            page=page.number,
            column=cur_col if cur_col is not None else 0,
            band=cur_band if cur_band is not None else 0,
            bbox=(min(s.x0 for s in segs), min(s.y0 for s in segs),
                  max(s.x1 for s in segs), max(s.y1 for s in segs)),
            lines=lines, text=text, markup=markup,
            size=statistics.median(sizes) if sizes else 0.0,
            bold=bold_n > len(segs) / 2,
            italic=ital_n > len(segs) / 2,
            font=max((s.font for s in segs), key=lambda f: len(f)) if segs else "",
        ))

    for sid, ci, bi in layout.order:
        seg = page.segs[sid]
        if not seg.text.strip() or seg.consumed:
            continue
        if cur_col is None:
            cur, cur_col, cur_band = [seg], ci, bi
            continue
        if ci != cur_col or bi != cur_band:
            emit(cur)
            cur, cur_col, cur_band = [seg], ci, bi
            continue
        gap = seg.y0 - cur[-1].y1
        if not _should_join(_para_preview(cur), seg, gap, para_gap):
            emit(cur)
            cur = [seg]
        else:
            cur.append(seg)
    emit(cur)
    return _merge_overlapping(out)


def _merge_overlapping(paras: list[Para]) -> list[Para]:
    """Fold a block that vertically overlaps its predecessor back into it.

    LaTeX frequently splits one printed line across two blocks when the leading
    run changes font (a bold-italic "11." before roman text).  Sorted by
    ``(y, x)`` the fragment can land *after* the text it belongs to.  Two
    consecutive blocks in reading order whose vertical extents overlap are never
    two separate paragraphs -- at most they are one paragraph plus a split
    baseline -- so they are re-joined here.
    """
    if not paras:
        return paras
    out = [paras[0]]
    for p in paras[1:]:
        a = out[-1]
        same_col = (a.column == p.column and a.page == p.page)
        overlap = a.bbox[3] - p.bbox[1]
        em = max(a.size, p.size, 1.0)
        if same_col and overlap > 0.3 * em and p.bbox[0] <= a.bbox[0] + 3:
            a.lines = a.lines + p.lines
            a.text = _join_lines(a.lines)
            a.markup = _join_lines([a.markup] + [p.markup]) if a.markup else p.markup
            a.bbox = (min(a.bbox[0], p.bbox[0]), min(a.bbox[1], p.bbox[1]),
                      max(a.bbox[2], p.bbox[2]), max(a.bbox[3], p.bbox[3]))
            a.seg_ids = a.seg_ids + p.seg_ids
            a.bold = a.bold and p.bold
            continue
        out.append(p)
    return out


def _para_preview(segs: list[Seg]) -> Para:
    sizes = [s.size for s in segs if s.size]
    return Para(
        seg_ids=[s.seg_id for s in segs], page=0, column=0, band=0,
        bbox=(min(s.x0 for s in segs), min(s.y0 for s in segs),
              max(s.x1 for s in segs), max(s.y1 for s in segs)),
        lines=[s.text for s in segs], text=" ".join(s.text for s in segs),
        markup="", size=statistics.median(sizes) if sizes else 0.0,
        bold=sum(1 for s in segs if s.bold) > len(segs) / 2, italic=False, font="",
    )


_HYPHEN_LEXICON: set[str] = set()


def set_hyphen_lexicon(tokens: set[str]) -> None:
    """Hyphenated tokens that appear *unbroken* somewhere in the document.

    Used to decide whether a hyphen at a line break is a real part of a compound
    ("left-to-" / "right") or just a hyphenation point ("inter-" / "national").
    Without this, one of the two is always wrong.
    """
    global _HYPHEN_LEXICON
    _HYPHEN_LEXICON = {t.lower().strip(",.;:()[]") for t in tokens if "-" in t}


def _join_lines(lines: list[str]) -> str:
    """Join wrapped lines, resolving end-of-line hyphens.

    A hyphen at a line break is ambiguous: it may belong to a compound
    (``left-to-`` + ``right``) or be a hyphenation point (``inter-`` + ``national``).
    The decision uses the document's own hyphenated vocabulary; the un-joined
    lines always remain available in ``Para.lines``.
    """
    if not lines:
        return ""
    out = lines[0].rstrip()
    for nxt in lines[1:]:
        nxt = nxt.strip()
        if not nxt:
            continue
        if out.endswith("-") and len(out) > 1 and out[-2].isalpha() and nxt[0].islower():
            prev_tok = re.split(r"[\s]", out)[-1]
            nxt_tok = re.split(r"[\s]", nxt)[0]
            keep = (prev_tok + nxt_tok).lower().strip(",.;:()[]")
            drop = (prev_tok[:-1] + nxt_tok).lower().strip(",.;:()[]")
            if keep in _HYPHEN_LEXICON and drop not in _HYPHEN_LEXICON:
                out = out + nxt                       # compound: hyphen stays
            else:
                out = out[:-1] + nxt                  # hyphenation point
        elif out.endswith("\u00ad"):
            out = out[:-1] + nxt
        elif is_cjk(out[-1]) and is_cjk(nxt[0]):
            out += nxt
        else:
            out += " " + nxt
    return re.sub(r"\s+", " ", out).strip()


# --------------------------------------------------------------------------- #
# classification
# --------------------------------------------------------------------------- #

def _centredness(bbox, column: int, layout) -> float:
    """1.0 = the block sits on the centre line of its column."""
    if layout is None or not layout.column_bounds:
        return 0.0
    ci = min(max(0, column), len(layout.column_bounds) - 1)
    a, b = layout.column_bounds[ci]
    half = max(1.0, (b - a) / 2.0)
    mid = (a + b) / 2.0
    pc = (bbox[0] + bbox[2]) / 2.0
    return max(0.0, 1.0 - abs(pc - mid) / half)


EQ_TAG = re.compile(r"^\(\s*(\d{1,3}[a-zA-Z]?)\s*\)$")


def attach_equation_numbers(paras: list[Para]) -> None:
    """Bind a flush-right "(12)" to the equation on its baseline.

    Numbered equations are typeset with the tag pushed to the right margin, so
    the tag and the formula are separate text objects.  Without binding them the
    formula has no number and the tag reads as a stray line.
    """
    for i, p in enumerate(paras):
        t = p.text.strip()
        m = EQ_TAG.match(t)
        if not m or len(p.lines) > 1:
            continue
        best, bd = None, 1e9
        for j, q in enumerate(paras):
            if j == i or q.page != p.page:
                continue
            if not (q.bbox[3] > p.bbox[1] and q.bbox[1] < p.bbox[3]):
                continue
            if q.bbox[2] <= p.bbox[0] + 2:
                d = p.bbox[0] - q.bbox[2]
                if d < bd:
                    best, bd = j, d
        if best is None or bd > 260:
            continue
        q = paras[best]
        q.role = "formula"
        q.number = m.group(1)
        q.confidence = max(q.confidence, 0.85)
        p.role = "equation_number"


def body_size(paras: list[Para]) -> float:
    chars: Counter = Counter()
    for p in paras:
        chars[round(p.size, 1)] += len(p.text)
    if not chars:
        return 10.0
    return chars.most_common(1)[0][0]


def _section_style(paras: list[Para], bsize: float) -> str | None:
    """Does this document write section numbers as "1" or as "1."?

    Learned from the headings that are clearly headings (larger than body text).
    It is then used to veto body-size "N." candidates, which are list items in a
    document that numbers its sections without a trailing dot.
    """
    dots = nodots = 0
    for p in paras:
        if p.size < bsize * 1.05:
            continue
        t = p.text.strip()
        m = NUM_HEAD.match(t)
        if not m:
            continue
        n = len(m.group("num"))
        if t[n:n + 1] == ".":
            dots += 1
        else:
            nodots += 1
    if dots == nodots:
        return None
    return "nodot" if nodots > dots else "dot"


def classify(paras: list[Para], doc: Doc, layouts: dict) -> None:
    """Assign roles in place.  Order of tests == order of precedence."""
    bsize = body_size(paras)
    style = _section_style(paras, bsize)
    ref_started = False
    in_abstract = False

    # first heading-ish block on page 1 wins "title"
    for p in paras:
        if p.page != 1:
            break
        if p.size >= bsize * 1.25 and len(p.text) > 3:
            p.role = "title"
            p.heading_level = 1
            p.confidence = 0.92
            break

    for i, p in enumerate(paras):
        if p.role == "title":
            continue
        t = p.text.strip()
        low = re.sub(r"[^a-z\u4e00-\u9fff ]", " ", t.lower()).strip()

        # ---- captions --------------------------------------------------- #
        m_fig = FIG_CAP.match(t)
        m_tab = TAB_CAP.match(t)
        if m_tab and len(t) < 400:
            p.role = "table_caption"
            p.number = m_tab.group("num")
            p.confidence = 0.9
            continue
        if m_fig and len(t) < 400:
            p.role = "figure_caption"
            p.number = m_fig.group("num")
            p.confidence = 0.9
            continue

        # ---- equation --------------------------------------------------- #
        eq = _equation_score(p, bsize)
        if eq >= 0.55:
            p.role = "formula"
            p.confidence = min(0.95, 0.55 + eq / 3)
            continue

        # ---- abstract --------------------------------------------------- #
        if low in ABSTRACT_HEADS:
            p.role = "abstract_heading"
            p.heading_level = 2
            in_abstract = True
            continue
        if in_abstract:
            if _is_heading_like(p, bsize) and low not in ABSTRACT_HEADS:
                in_abstract = False
            else:
                p.role = "abstract"
                continue

        # ---- references -------------------------------------------------- #
        if low in REF_HEADS and len(t) < 40:
            p.role = "reference_heading"
            p.heading_level = 2
            ref_started = True
            continue
        if low in ACK_HEADS and len(t) < 60:
            p.role = "heading"
            p.heading_level = 2
            ref_started = False
            continue
        if low in APPENDIX_HEADS and len(t) < 60:
            p.role = "heading"
            p.heading_level = 2
            continue
        if ref_started:
            if _is_heading_like(p, bsize) and not REF_ITEM.match(t) and p.size > bsize * 1.08:
                ref_started = False
            else:
                p.role = "reference"
                p.confidence = 0.85
                continue

        # ---- headings ---------------------------------------------------- #
        lvl, num = heading_level(p, bsize, style)
        if lvl:
            p.role = "heading"
            p.heading_level = lvl
            p.number = num
            p.confidence = 0.88
            if num:
                _strip_number(p, num)
            continue

        # ---- footnotes --------------------------------------------------- #
        if _footnote_like(p, bsize, doc.pages[p.page - 1]):
            p.role = "footnote"
            p.confidence = 0.75
            continue

        # ---- list items / plain body ------------------------------------- #
        if re.match(r"^\s*(?:[•·▪◦‣●]|[-–—]\s|\d{1,2}[.)]\s|[a-zA-Z][.)]\s)", t) and len(t) < 400:
            p.role = "list_item"
            continue
        if p.size >= bsize * 1.15 and len(t) < 90:
            # short oversized line that failed the numbering test: still a heading
            p.role = "heading"
            p.heading_level = 2 if p.size >= bsize * 1.3 else 3
            p.confidence = 0.7
            continue
        p.role = "body"

    _role_front_matter(paras)
    normalize_heading_levels(paras)


def looks_like_names(t: str) -> bool:
    """Comma/bullet-separated proper names, or a run of Capitalised words."""
    if len(t) > 200 or re.search(r"[.?!]\s*$", t):
        return False
    parts = [x.strip() for x in re.split(r"[,;·•]|\band\b|&", t) if x.strip()]
    if not parts:
        return False
    ok = 0
    for part in parts:
        toks = part.split()
        if not 1 <= len(toks) <= 5:
            continue
        caps = sum(1 for w in toks if w[:1].isupper())
        if caps >= max(1, len(toks) - 1) and not any(ch.isdigit() for ch in part):
            ok += 1
    return ok >= max(1, int(0.7 * len(parts)))


def _role_front_matter(paras: list[Para]) -> None:
    """Label title continuations and the author block.

    Front matter is the part of the page that most often ends up mislabelled:
    a wrapped title becomes "two headings" and the author list becomes either
    body text or a heading.  Both are fixed here, using the title as an anchor.
    """
    p1 = [p for p in paras if p.page == 1]
    ti = next((i for i, p in enumerate(p1) if p.role == "title"), None)
    if ti is None:
        return
    tsize = p1[ti].size
    last = p1[ti].text.rstrip()[-12:].lower()
    cont = ("of", "for", "the", "and", "a", "an", "in", "on", "to", "with",
            "via", "by", "from", "-", ":", "using", "under")
    j = ti + 1
    while j < len(p1) and j < ti + 5:
        q = p1[j]
        if q.role not in ("heading", "title"):
            break
        if abs(q.size - tsize) > 0.6:
            break
        if AFFIL_RE.search(q.text) or EMAIL_RE.search(q.text):
            break
        if not last.endswith(cont):
            break
        q.role = "title"
        q.heading_level = None
        last = q.text.rstrip()[-12:].lower()
        j += 1
    # authors: name-like blocks between the title and the abstract
    known_heads = (ABSTRACT_HEADS | REF_HEADS | ACK_HEADS | APPENDIX_HEADS | INTRO_HEADS)
    start = ti + 1
    for q in p1[start:start + 8]:
        if q.role in ("abstract", "abstract_heading", "figure_caption", "table_caption"):
            break
        if q.role == "title":
            continue
        t = q.text.strip()
        if not t:
            break
        if t.lower().strip(" .:") in known_heads:
            break
        if AFFIL_RE.search(t) or EMAIL_RE.search(t):
            continue
        if len(t) > 140:
            break
        if looks_like_names(t) and q.size <= tsize and len(t.split()) <= 12:
            q.role = "authors"
            q.heading_level = None
            q.number = None
            continue
        if q.number:                       # a numbered section is not a name
            break
        break


def _finalise(paras: list[Para]) -> None:
    normalize_heading_levels(paras)



def normalize_heading_levels(paras: list[Para]) -> None:
    """Make heading depth consistent across the document.

    Numbered headings carry their own depth.  Unnumbered ones (part titles,
    "Acknowledgements", section names set in caps) are given the depth of the
    numbered headings that share their type size, so a two-branch hierarchy does
    not come out as 1/2/3/2 by accident.
    """
    heads = [p for p in paras if p.role == "heading" and p.heading_level]
    if not heads:
        return
    size_to_level: dict[float, int] = {}
    for p in heads:
        if p.number:
            k = round(p.size, 1)
            size_to_level[k] = min(size_to_level.get(k, 99), p.heading_level)
    sizes = sorted({round(p.size, 1) for p in heads}, reverse=True)
    for p in heads:
        k = round(p.size, 1)
        if p.number:
            continue
        if k in size_to_level:
            p.heading_level = size_to_level[k]
        elif k in sizes:
            p.heading_level = sizes.index(k) + 1


def _is_heading_like(p: Para, bsize: float) -> bool:
    lvl, _ = heading_level(p, bsize)
    return lvl is not None


def heading_level(p: Para, bsize: float,
                  section_style: str | None = None) -> tuple[int | None, str | None]:
    """Decide whether a paragraph is a heading, and at what depth.

    Numbering is the strongest signal but also the biggest trap: numbered
    *questions* in a worksheet or numbered *steps* in a method section look
    exactly like numbered sections.  A numbered candidate therefore still has to
    behave like a label -- short, not a sentence, not smaller than body text.

    Two absolute vetoes come first: a heading is never set *smaller* than the
    body text (that is a subscript or a footnote marker), and it always contains
    at least one real word (that is not a diagram label like "E [SEP]").
    """
    t = p.text.strip()
    if not t or len(t) > 220:
        return None, None
    if len(p.lines) > 3:
        return None, None
    if bsize and p.size < bsize * 0.93:
        return None, None
    if not any(len(w) >= 3 and w.isalpha() for w in re.findall(r"[^\W\d_]+", t)):
        return None, None
    if t[0] in "([{":                 # caption continuations, formulas, tags
        return None, None
    if "=" in t or "?" in t:          # an equation or a question is not a heading
        return None, None
    ratio = (p.size / bsize) if bsize else 1.0

    for rx, base in ((NUM_HEAD, 1), (ROMAN_HEAD, 1), (LETTER_HEAD, 1),
                     (CN_HEAD, 1), (CN_HEAD2, 2)):
        m = rx.match(t)
        if not m:
            continue
        rem = m.group("title").strip()
        if not rem:
            continue
        if not _numbered_ok(p, rem, bsize, ratio):
            continue
        # a document whose section numbers carry no trailing dot does not use
        # "1." for headings: at body size that is a numbered list item
        if (section_style == "nodot" and ratio < 1.05
                and t[len(m.group("num")):len(m.group("num")) + 1] == "."):
            continue
        # "A. N. Example, B. M. Sample" is an author list with initials, not
        # appendix section A -- a single capital letter is the most ambiguous
        # numbering form there is.
        if rx is LETTER_HEAD and looks_like_names(rem):
            continue
        num = m.group("num")
        if rx is NUM_HEAD:
            depth = num.rstrip(".").count(".") + 1
        elif rx is CN_HEAD2 or rx is LETTER_HEAD:
            depth = 2
        else:
            depth = 1
        return depth, num.rstrip(".")
    if ratio >= 1.45 and len(t) < 160:
        return 1, None
    if ratio >= 1.18 and len(t) < 180 and not t.endswith("."):
        return 2, None
    if p.bold and ratio >= 1.02 and len(t) < 90 and t[-1:] not in ".。,，;；:：":
        return 3, None
    if t.isupper() and 3 < len(t) < 90:
        return 3, None
    return None, None


_SENT_END = re.compile(r"[.?!。！？]\s*$")


def _strip_number(p: Para, num: str) -> None:
    """Move the section number out of the prose and into ``Para.number``.

    "2.1 Methods" becomes text="Methods", number="2.1" so that a heading can be
    cited by number without the number appearing twice in the text.
    """
    for attr in ("text", "markup"):
        val = getattr(p, attr)
        if not val:
            continue
        new = re.sub(r"^\s*" + re.escape(num) + r"[.、]?\s*", "", val, count=1)
        if new and new != val:
            setattr(p, attr, new)


def _numbered_ok(p: Para, rem: str, bsize: float, ratio: float) -> bool:
    if len(rem) > 110:
        return False
    if len(rem) > 70 and ratio < 1.15:
        return False
    # a numbered label does not end like a sentence unless it is very short
    if _SENT_END.search(rem) and len(rem) > 45:
        return False
    # "1. Do this, then that, and finally ..." is prose, not a section
    if ratio < 1.05:
        if "," in rem and len(rem) > 34:
            return False
        if re.search(r"\b(this|these|the|a|an|then|and|or|which|that)\b", rem.lower()) and len(rem) > 40:
            return False
        if rem[:1].islower():
            return False
        if p.size < bsize * 0.97:
            return False
    return True


def _equation_score(p: Para, bsize: float) -> float:
    t = p.text.strip()
    if not t or len(t) > 300:
        return 0.0
    math_n = sum(1 for ch in t if ch in MATH_CHARS or ch in GREEK_RANGE)
    digits = sum(1 for ch in t if ch.isdigit())
    alpha = sum(1 for ch in t if ch.isalpha())
    ratio = math_n / max(1, len(t))
    score = 0.0
    if ratio >= 0.18:
        score += 0.35
    if ratio >= 0.30:
        score += 0.2
    if EQ_NUM_TAIL.search(t):
        score += 0.3
    if p.centred > 0.62 and "=" in t and len(t) < 130:
        score += 0.35
    if alpha and digits / max(1, alpha) > 0.6 and "=" in t:
        score += 0.15
    if len(t) < 12:
        score -= 0.15
    return max(0.0, score)


def _footnote_like(p: Para, bsize: float, page: Page) -> bool:
    if not p.text.strip():
        return False
    if p.size > bsize * 0.95:
        return False
    if p.y0 < page.height * 0.62:
        return False
    if not FOOTNOTE_START.match(p.text.strip()):
        return False
    # a horizontal rule just above the block is strong corroboration
    for d in page.drawings:
        bx0, by0, bx1, by1 = d["bbox"]
        if by1 <= p.y0 + 2 and p.y0 - by1 < 26 and (bx1 - bx0) > 0.4 * page.width:
            return True
    return p.size <= bsize * 0.9


# --------------------------------------------------------------------------- #
# tables / figures / equations extraction glue
# --------------------------------------------------------------------------- #

@dataclass
class TableOut:
    table_id: str
    page: int
    bbox: list[float]
    n_rows: int
    n_cols: int
    header_rows: int
    grid: list[list[str]]
    cells: list[dict[str, Any]]
    caption: str | None
    caption_block: int | None
    continued_from: str | None
    detector: str
    confidence: float


@dataclass
class FigureOut:
    figure_id: str
    page: int
    bbox: list[float]
    kind: str
    caption: str | None
    caption_block: int | None
    confidence: float
