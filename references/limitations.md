# Known limitations — read before trusting an answer

These are the honest edges. Each one is also visible at run time as a field in
`coverage` / `uncertainties` / `confidence`, so an answer can be qualified
instead of quietly wrong.

## Extraction

| limit | effect | how to detect | what to do |
|-|-|-|-|
| No text layer (scan / image-only page) | that page yields nothing | `coverage.pages_needing_ocr` lists it; `pages[].has_text_layer=false` | re-run with `--ocr`; if OCR is unavailable, answer only for the readable pages and say which ones you skipped |
| Custom CID font with no `ToUnicode` | mojibake, or `CID` glyph ids | text with high share of `\ufffd`/private-use codepoints | OCR the rendered page; never guess the characters |
| Rotated page (`/Rotate 90/270`) | geometry flags it, coordinates are not re-oriented | `pages[].rotation` (surfaced in `engine.notes`) | rotate the file first (`pymupdf` or `qpdf --rotate`) and re-parse |
| RTL scripts, vertical CJK | reading order is left-to-right, top-to-bottom only | the text will be obviously out of order | out of scope — say so |
| Multi-line headers/footers built from separate text objects | only the repeated part is caught | check `furniture` count vs what you see on the page | treat the residue as furniture manually |

## Layout

| limit | effect | how to detect |
|-|-|-|
| Gutter narrower than ~6 pt | columns not split, lines interleave | `pages[].n_columns == 1` on a visually two-column page; `layout_note` in `uncertainties` |
| Three or more columns | up to 3 supported; 4+ columns collapse | `n_columns` maxes at 3 |
| Sidebars / marginal notes at body size | may be read as body | `margin_note` entries that look like body text |
| A full-width element that does not actually touch the gutter | not treated as a band separator | check the order in `<stem>.md` |
| Table and prose in the same vertical band, no gutter between | order within the band is by column then y | compare with `page` output |

## Tables

| limit | effect |
|-|-|
| Borderless table with wrapped multi-line cells | `geometric-grid` may merge two rows or split one |
| Two-column table (label / value) | **not** detected by the geometric detector (minimum is 3 columns). "Table not found" is the honest answer, not a wrong table |
| Table continuing across a page with a shifted column edge | `continued_from` not set |
| A table inside a figure image | invisible to both detectors |

`detector` and `confidence` always say which path produced a table. A
`geometric-grid` table at 0.62 should be eyeballed against the page.

## Equations

* Equations are **located and transcribed**, not converted to LaTeX and not
  symbolically understood.
* Sub/superscript recovery uses span geometry. A formula set in a single span
  (no separate glyph runs) loses its scripts — it will read `mc2`, and
  `text_markup` will equal `text`.
* Matrices, cases, and multi-line aligned derivations come out as separate
  formula blocks with their original line breaks folded.
* Inline maths inside a paragraph stays inline; there is no `$…$` demarcation.

## Roles

* A footnote set at body size with no horizontal rule above it is read as body
  text.
* Reference entries are matched by position in a references section plus a
  leading `[n]` / `n.` marker. Numbered lists outside that section are
  `list_item`.
* A heading that is only distinguished by colour (same size, same weight) is not
  recognised.
* `confidence < 0.8` on a role means exactly this: the role was inferred, not
  evidenced. The text itself is still trustworthy.

## Meta

`meta.title`, `authors` and `affiliations` are heuristics over page 1. They are
good on conventional papers, weak on: preprint templates with a vertical author
strip, journals with the author list in the footer, and Chinese theses with a
cover page. When in doubt, read `blocks` on page 1 yourself.

## Scale

The parser is single-process and holds one page's geometry at a time. A 400-page
book is fine (linear), but a 2,000-page volume should be split first — parsing
allocates roughly 2–5 KB of JSON per page of dense text.

## What this skill deliberately does not do

* It does not summarise, translate, or answer anything. That is the agent's job;
  the skill's job is to make the source trustworthy and addressable.
* It does not call a model, so it cannot resolve an ambiguous glyph by context.
* It does not write LaTeX, DOCX or a re-typeset PDF from the parse.
* It does not silently repair a value it could not read. Unreadable is reported
  as unreadable.
