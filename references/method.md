# How the parser decides things

This is the reasoning behind the code, in the order the pipeline runs. Every
threshold here is a deliberate trade-off and is named where it is set.

## 1. Engine ladder (`pdfcore/engines.py`)

| engine | geometry | why |
|-|-|-|
| PyMuPDF | full | spans with font/size/flags, drawings, images, `find_tables` |
| pdfplumber | words only | words with size, rects, images |
| `pdftotext -bbox-layout` | words only | poppler, very stable, no font weight |
| raw stream decoder | **none** | zlib-decode content streams, harvest `Tj`/`TJ`. Exists so a machine with no PDF library still produces *something*, explicitly marked `degraded` |

The ladder is walked in order and the chosen engine is written into
`engine.name`. A `PDFError` (missing / empty / not-a-pdf / encrypted /
zero-page) is raised before extraction, not after, so "0 pages" can never be
mistaken for "an empty document".

## 2. Word/span → segment

A **segment** is one horizontal run of a printed line, bounded by a gap wider
than `1.15 × median font size`. A two-column line therefore produces two
segments, and no downstream step can ever glue them together by accident.

Rotated lines (`dir` not horizontal — arXiv side stamps, vertical labels) are
moved to `page.margin_text` and become `margin_note` furniture. They are real
text; they are just not part of the flow.

## 3. Encoding repair

* **Split diacritics.** TeX with T1/OT1 encoding stores `é` as two glyphs:
  accent then base. Extraction gives `Activit´e`, `´Etude`, ```equilibre``.
  `repair_diacritics` recomposes with NFC. `^` and `~` are only treated as
  accents when a Latin letter follows immediately, so `x^2` and `n~m` survive.
* **Ligatures.** `ﬁ ﬂ ﬀ ﬃ ﬄ ﬅ` are expanded.
* **Symbol font.** Glyph codes in a font named `Symbol`/`Greek` are mapped to
  real Greek (`a → α`, `b → β`, …). Old papers lose every formula without this.

The raw `text_verbatim_lines` are kept so any repair can be audited.

## 4. Page furniture (`pdfcore/layout.py`)

Detected **across pages first**, because that is how a human spots a running
head: a line template (digits → `#`) that repeats in the top or bottom 12 % of
at least `max(2, 35 %)` of pages. Then per page: bare page-number patterns,
arXiv stamps, copyright lines in the bottom zone.

Furniture is **kept** in `furniture[]` with its evidence, and excluded from the
body. Deleting it would make the audit impossible.

## 5. Column detection

Gutters are found from **rows**, not from a global vertical projection.  The
page is grouped into rows of blocks (grouped by *baseline proximity to the row's
first block*, not by fixed bins -- the two columns of a page rarely share exact
baselines, and a fixed bin silently puts them on different rows).  Every
horizontal gap between adjacent blocks in a row is a candidate; gaps that agree
on the same vertical channel across rows are clustered, and the channel is the
intersection of those gaps.

A candidate becomes a gutter only if:

1. it is at least 4.5 pt wide;
2. at least 28 % of the multi-block rows support it (minimum 3 rows);
3. both sides hold at least 10 % of the segments and both are at least 18 % of
   the body width;
4. less than 45 % of the page *height* is crossed by text spanning it;
5. a second gutter is only accepted if all three resulting columns are at least
   20 % of the page width and its support is at least 65 % of the first
   gutter's -- otherwise a page picks up a phantom third column.

Why not a projection: a two-column page whose abstract spans the full width has
an *empty region* that connects to the real gutter.  A vertical projection merges
them into one wide clear band, and the balance test then rejects the whole
thing -- which is exactly how a two-column paper gets read as one column and
interleaved.  Rows do not have that failure: a row that has only one block simply
contributes no gap.

Rejections are logged into `uncertainties[].layout_note` so a wrong column count
is visible, not silent.

## 6. Bands and reading order

A segment that crosses a gutter by more than 3 pt is **spanning**. The merged
y-ranges of spanning segments are separators; between them lie columnar bands.
Order = ascending y, and inside a band, column 0 top-to-bottom, then column 1.

This is what makes the classic layout work:

```
[title, full width]        <- span band
[abstract, full width]     <- span band
[left column | right col]  <- columns band, read L then R
[wide table, full width]   <- span band
[left column | right col]  <- columns band, read L then R
```

## 7. Line-fragment re-joining

LaTeX sets a section number as its own run, a couple of points below the title
baseline. Sorted by `(y, x)` the title comes first and the number trails it —
`"Introduction 1.1"`. `merge_same_line` re-joins segments when they share a
column index, their baselines differ by < 0.45 em, and the horizontal gap is
< 2.8 em. Sharing a column index is what makes this safe: a genuine two-column
spread can never be stitched here.

The same pass repairs split exponents (`k[A]` + `n` → `k[A]^{n}`), because the
span geometry that identifies a superscript survives the merge.

## 8. Paragraph assembly

Consecutive segments in one column and band form a paragraph unless:

* vertical gap > `0.75 × body font size`;
* font size changes by > 0.9 pt;
* a short bold run starts a line after roman text — an ACM/IEEE heading set at
  body size;
* roman text follows a short all-bold block — the heading has ended;
* the line starts further right by more than 1.2 em — a new indent.

Blocks that vertically overlap after assembly are folded back together: in
reading order, two paragraphs never overlap, so an overlap means one printed line
was split by a font change.

**Hyphenation.** A hyphen at a line break is ambiguous. The parser builds the
document's own hyphenated vocabulary (every `-`-containing token that appears
unbroken on some line) and keeps the hyphen only when the joined form exists in
that vocabulary:

```
"left-to-" + "right"  ->  left-to-right   (compound: seen unbroken elsewhere)
"inter-"   + "national" -> international  (hyphenation point)
```

Default when the vocabulary has no opinion: drop the hyphen, which is the
commoner case. `text_verbatim_lines` always shows what was actually on the page.

## 9. Roles

Order of precedence: caption → equation → abstract → references → heading →
footnote → list item → body.

Heading depth: numbering wins (`2.1` → 2, `III.` → 1, `一、` → 1, `(三)` → 2),
else type size (`≥1.45×` body → 1, `≥1.18×` → 2, bold at body size → 3). Then
`normalize_heading_levels` aligns unnumbered headings to the depth that numbered
headings of the same size use, so a document with `Partie 1` (unnumbered) and
`1.1` (numbered) does not produce a 1/2/3/2 staircase.

Two absolute vetoes on any heading: it is never set smaller than body text (that
is a subscript), and it must contain one real word (that is not a diagram label
like `E [SEP]`). Numbered candidates additionally have to look like labels, not
sentences — short, no `?`, no `=`, not ending in a full stop, and at body size
no comma-spliced clause. This is what stops worksheet question `11. Écrire la
loi de vitesse…` from becoming section 11.

## 10. Tables

1. `page.find_tables()` — ruled or structurally inferable tables. Merged cells
   are recovered by mapping each cell rect onto the table's own row/column
   boundaries, producing `rowspan`/`colspan`.
2. Geometric fallback — cluster aligned text into rows, cluster left edges into
   column boundaries. Requires ≥ 3 columns, ≥ 3 rows, no cell longer than 70
   chars, and a minimum share of numeric or terse cells. Defaulting to 3 columns
   is deliberate: a 2-column arrangement of short lines is far more often a
   heading beside a title than a table, and a false table deletes prose.

Table text is marked `in_table` and removed from the prose so a number does not
appear twice. A table that resumes on the next page (same column edges, no new
caption) is linked with `continued_from`.

## 11. Figures

Figure boxes come from images plus clusters of ≥ 6 large vector paths, excluding
boxes over 62 % of the page (backgrounds) and boxes overlapping a known table.
Text whose centre lies inside a box is removed from the flow — but never a
segment longer than 120 characters, because a figure does not contain a full
sentence and swallowing one would lose body text. Captions are attached by
proximity: above within 90 pt, or below within 60 pt.

## 12. The character audit

```
chars_extracted = chars_in_body + chars_in_furniture + chars_in_tables + chars_unplaced
```

`chars_unplaced` is the number this skill exists to keep at zero. A non-zero
value is printed by `parse`, carried into `SELFCHECK.md`, and is the reason a
`status: partial` is honest.

## 13. Self-checking

`pdfstruct.py selftest` builds synthetic pages and asserts the invariants that
are easy to regress: left column precedes right column, a spanning title comes
first, plain lines are space-joined, CJK lines are not, `inter-`+`national` is
joined without a hyphen, and `mc`+`2` becomes `mc^{2}`. It needs no PDF, so it
runs anywhere, including a CI step.
