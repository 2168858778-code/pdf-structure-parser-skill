# Troubleshooting: symptom → cause → action

## Setup

**`doctor` shows `BEST=raw-stream`**
No geometry engine. Install one:

```bash
python3 -m pip install pymupdf            # preferred (AGPL)
python3 -m pip install pdfplumber         # alternative
# or, system-wide:
apt-get install -y poppler-utils          # gives pdftotext
```

Then re-run `doctor`; `BEST=pymupdf` is what you want.

**`ModuleNotFoundError: No module named 'pdfcore'`**
Run the scripts by path, not by import: `python3 "$SKILL_DIR/scripts/pdfstruct.py" …`.
The scripts add their own directory to `sys.path`; a bare `import pdfcore` from
another cwd will not work.

**Output looks like `?????` or `æ–‡çŒ®`**
A console encoding problem, not an extraction problem. The parse files are
always UTF-8. On Windows: `set PYTHONIOENCODING=utf-8`; the scripts already try
to reconfigure stdout, but a redirected pipe can bypass that.

## "It found nothing"

**`chars_extracted` is 0 or tiny, several pages listed in
`coverage.pages_needing_ocr`**
Scanned PDF. Re-run with `--ocr`. If `tesseract` is missing, `doctor` says so.
Without OCR the pages are reported as unreadable — that is deliberate.

**`pages: 0` and exit code 4**
The file is truncated or has a broken cross-reference table (a download that
stopped early). Check that the file ends with `%%EOF`:

```bash
tail -c 32 paper.pdf | xxd | tail -2
```

Re-fetch with a longer timeout.

**`not_a_pdf`**
The download is an HTML error page (publisher login wall, arXiv rate limit) or a
`.doc` with a renamed extension. Check the first bytes are `%PDF`.

**`encrypted`**
Password protected. `pymupdf` will accept an empty user password automatically;
anything else needs an unencrypted copy.

## "It found the wrong thing"

**Two columns are interleaved (right-column text inside left-column sentences)**
`pages[].n_columns` is 1 when the page is visually 2. Look for a `layout_note`
in `uncertainties` naming a rejected gutter. Causes and fixes, in order:

1. Gutter < 6 pt — re-parse with a smaller `min_gutter_pt` (edit
   `layout.detect_columns` or open an issue; it is one argument).
2. Ragged right edge being taken for a gutter — check the note; the "segments
   crossing" validation should have rejected it.
3. Text objects spanning both columns (some Word exports) — the segment splitting
   in `engines.join_words` did not fire; verify with
   `pdfstruct.py page <doc> <n>` and compare against the page image.

**A section number appears after its title (`"Introduction 1.1"`)**
The line-fragment merge did not fire. Check that both fragments have the same
`column` in `document.json`; if they do not, the gutter detection put them in
different columns.

**`"left-toright"` / `"task-specific"` wrong after a line break**
The document hyphenation vocabulary did not contain the unbroken compound (a
compound that only ever appears broken across lines). `text_verbatim_lines`
shows the original two lines; repair the phrase manually in your answer and note
it.

**A worksheet question became a section heading (`"11. Écrire"`)**
The numbered-heading vetoes are heuristic. Confirm with
`pdfstruct.py page <doc> <n>`; if the role is wrong, use the block text anyway —
`role` is a hint, `text` is the evidence.

**Diagram labels appear as sentences (`"E [SEP] T1"`)**
The figure box was not found (a plot drawn as a single small image can fall
below the area threshold). Re-run with a lower `min_area_frac` in
`tables.figure_boxes`, or ignore those blocks and say the figure was read as an
image.

**A table is missing**
Either it is borderless with < 3 columns (deliberately not detected — see
`references/limitations.md`), or it lives inside a figure image, or the cells
were too long/sparse for the geometric gate. Read the page with
`pdfstruct.py page` and report the table as read-by-eye.

**A table's rows are shifted by one**
Merged cells in a `geometric-grid` table. Check `cells` for `rowspan > 1`; if
absent, the detector missed the merge. Use the CSV and verify against the page.

**A paragraph repeats a number that is in a table**
The table was detected but its text was not consumed (only
`pymupdf.find_tables` tables are consumed, precisely because a geometric bbox is
approximate). Harmless duplication; do not double-count.

## "The answer is right but the check fails"

**`CHECK FAILED … citation 'p7:b142' does not resolve`**
The block id does not exist on that page in `document.json`. Either the page is
wrong (ids are per-page? no — ids are global; the *page* must match) or the
document was re-parsed and the ids changed. Re-parse, re-read, re-cite.

**`CHECK FAILED … contract field 'x' has no citation`**
Every contract field needs at least one `--cite`. A field you genuinely cannot
answer should be set explicitly to `null` **and** explained in `uncertainty`,
with `status` left at `partial` — do not leave it silently empty.

**`status is success but the run has unresolved uncertainty no_text_layer`**
You marked the task complete while some pages were unreadable. Either OCR them
or narrow the claim: set `status` to `partial` and state which pages were not
read.

## Performance

| symptom | cause | action |
|-|-|-|
| Minutes for a few pages | PyMuPDF missing, `raw-stream` fallback on a large file | install pymupdf |
| Very large JSON | a 100+ page dense book | `parse --no-geometric-tables` and read `blocks` selectively; or split the PDF |
| `parse` slow on a scan | `--ocr` at 300 dpi | OCR only the pages you need: extract them to a small PDF first |

## Still stuck

1. `pdfstruct.py selftest` — if this fails, the environment is broken, not the PDF.
2. `pdfstruct.py parse <file> --prefer pdftotext -o /tmp/x` — switch engines and
   compare. A disagreement between engines is diagnostic: the raw-stream engine
   has no geometry, so if `pdftotext` orders correctly and `pymupdf` does not,
   the problem is in the span geometry, not the file.
3. `pdfstruct.py page <doc> <n>` on the problem page and compare with a rendered
   image (`pdftoppm -r 150 -f N -l N`). The bbox in the anchor tells you exactly
   where the parser was looking.
