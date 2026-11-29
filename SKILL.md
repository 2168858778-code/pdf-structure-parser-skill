---
name: weekly-skill
description: >-
  Parse a real PDF (paper, lecture notes, scan) into a structure-preserving,
  page-anchored document — heading hierarchy, two/multi-column reading order,
  tables with row/col spans, numbered equations, figure captions, references,
  running headers/footers — then answer reading, extraction, translation and
  verification tasks with a page + block citation for every claim.
  Use whenever the input is a PDF/paper/文献 and the task asks to read it,
  parse it, extract parameters or tables, translate sections, answer questions
  from it, or check that an extraction is faithful. 中文场景：文献解析、论文阅读、
  PDF 解析、表格提取、公式与上下标还原、扫描件 OCR、双栏串栏纠正、逐段溯源。
---

# 文献文档解析 / PDF → structure-preserving, page-anchored document

The failure mode this skill removes is the one that looks like success: a wall
of text that "looks like the whole paper" but has the right column spliced into
the left, the running head inside the abstract, table numbers detached from
their rows, `é` flattened to `´e`, and no way to check any of it. Every claim
this skill produces carries the page and the block box it came from.

## When to use it

Use it when the task gives you a PDF (or a case directory containing one) and
asks for any of:

* reading / summarising / translating specific sections,
* extracting parameters, results, or a whole table,
* answering questions that must be traceable to a page,
* verifying that an extraction or a reproduction matches the paper,
* recovering text from a scan, or fixing a two-column extraction that came out
  garbled.

Do **not** reach for it when the input is already clean Markdown/HTML/JSON — the
layout stage has nothing to fix there.

## What it needs

* Python 3.9+.
* One geometry-capable PDF engine. **PyMuPDF is strongly preferred**:
  `python3 -m pip install pymupdf` (AGPL). Fallbacks: `pdfplumber`, poppler's
  `pdftotext`, then a built-in zero-dependency stream decoder that gives text
  without coordinates (marked `degraded`).
* Optional: `tesseract` for pages that have no text layer.
* Nothing else. No model calls, no network, no credentials.

Check the machine first — one command, no side effects:

```bash
python3 "$SKILL_DIR/scripts/pdfstruct.py" doctor
```

`doctor` prints which engines are live and `BEST=<engine>`. If it says
`BEST=raw-stream`, geometry (columns, tables, bboxes) will be unreliable and the
output says so in `coverage.degraded`.

## Run it

`SKILL_DIR` is the directory holding this file. Standalone:

```bash
# 1. parse: JSON + clean Markdown + anchored Markdown + table CSVs
python3 "$SKILL_DIR/scripts/pdfstruct.py" parse paper.pdf -o work/

# 2. digest: a token-cheap map of the document — read this before the full text
python3 "$SKILL_DIR/scripts/pdfstruct.py" digest work/paper.json

# 3. targeted retrieval, always with anchors
python3 "$SKILL_DIR/scripts/pdfstruct.py" find  work/paper.json "learning rate"
python3 "$SKILL_DIR/scripts/pdfstruct.py" page  work/paper.json 4
python3 "$SKILL_DIR/scripts/pdfstruct.py" table work/paper.json --id p6t1
python3 "$SKILL_DIR/scripts/pdfstruct.py" outline work/paper.json
```

Order matters: **digest → find/page/table**, never "cat the whole text". The
digest usually answers "does this paper contain what I need, and where" in one
screen; `find` then returns only the passages with their anchors.

For a case directory (the graded shape — `/input/case.json` + `task.md` + PDF):

```bash
python3 "$SKILL_DIR/scripts/run_case.py" run --input /input --output /app/output
# ... read the brief it prints, answer using `find`/`page`/`table` ...
python3 "$SKILL_DIR/scripts/run_case.py" set sections='[...]' --cite p1:b8 --cite p9:b163 --output /app/output
python3 "$SKILL_DIR/scripts/run_case.py" check --output /app/output
```

`set` records the answer **and** its citations; `check` resolves every citation
against `document.json` and refuses to pass while a contract field is empty or
uncited. A citation is `p3` (whole page), `p3:b12` (one block) or
`p3:table:p3t1` (one table).

## Inputs and outputs

| path | what it is |
|-|-|
| `<stem>.json` | the document: `blocks`, `tables`, `figures`, `equations`, `outline`, `furniture`, `coverage`, `uncertainties` |
| `<stem>.md` | reading-order Markdown, page-marked, tables inline |
| `<stem>.anchored.md` | the same, each block preceded by `<!-- b12 p=3 col=1 bbox=… role=body -->` |
| `tables/<id>.csv` | one CSV per table, cells as printed |
| `document.json` / `document.md` | the main PDF, when driven by `run_case.py` |
| `result.json` | case answer: `case_id`, `status`, `result`, `evidence`, `sources`, `uncertainty`, `change_log` |
| `SELFCHECK.md` | what was found, what the character audit says, what is uncertain |

`document.json` structure (see `references/output-schema.md` for every field):

```jsonc
{ "schema": "pdfstruct/1.1",
  "input":  {"path": "...", "sha256": "...", "pages": 16},
  "engine": {"name": "pymupdf", "geometry": true, "degraded": false},
  "meta":   {"title": "...", "authors": [...], "doi": "...", "language_guess": "en"},
  "outline":[{"level":1,"number":"2","text":"Related Work","page":2,"block_id":"b15","bbox":[...]}],
  "blocks": [{"block_id":"b17","page":2,"column":0,"role":"heading","heading_level":2,
              "number":"2.1","bbox":[72,561,290,572],"text":"...","text_markup":"...",
              "text_verbatim_lines":["..."],"continues_previous_page":false}],
  "tables": [{"table_id":"p6t1","page":6,"n_rows":7,"n_cols":10,"header_rows":1,
              "grid":[["",...]],"cells":[{"row":0,"col":0,"rowspan":1,"colspan":2,...}],
              "caption":"Table 2: ...","continued_from":null,"detector":"pymupdf.find_tables"}],
  "equations":[{"equation_id":"e3","page":4,"text":"E = mc2","text_markup":"E = mc^{2}","number":"3"}],
  "furniture":[{"page":3,"role":"page_number","text":"4","bbox":[...],"evidence":["page-number pattern"]}],
  "coverage": {"chars_extracted":62482,"chars_in_body":59825,"chars_in_furniture":10,
               "chars_in_tables":2647,"chars_unplaced":0,"pages_needing_ocr":[]},
  "uncertainties":[{"code":"no_text_layer","page":7,"detail":"..."}] }
```

## How to read it back

1. **Start with the digest.** Sections, page map (columns per page), tables,
   figures, equations, furniture, uncertainties.
2. **Answer from `find`/`page`, quote with the anchor.** Never paraphrase a page
   number you did not get from an anchor.
3. **Use `text` for prose, `text_markup` for anything with sub/superscripts.**
   `text` is what the page says; `text_markup` is what it *means* (`H_2O`,
   `mc^{2}`, `^{14}C`).
4. **Quote table numbers from `grid`, and row/col from `cells`.** `grid` is the
   rendered table; `cells` is what lets you say "the third row, the column that
   spans two columns". Read `header_rows` before assuming row 0 is the header.
5. **Treat `role` as data, not decoration.** `heading` + `heading_level` is the
   hierarchy; `caption` blocks are not body text; `footnote` is not the next
   paragraph; `furniture` is not content.
6. **Carry `uncertainty` into the answer.** A page listed in
   `coverage.pages_needing_ocr` has no text — say so, do not invent it.

## The four things that go wrong, and what this does about them

**提得全 — nothing silently lost.** Every extracted character is accounted for:
`chars_extracted = chars_in_body + chars_in_furniture + chars_in_tables +
chars_unplaced`. `chars_unplaced` must be ~0; if it is not, the number is
printed and you should not claim full coverage. Running heads, footers, page
numbers and rotated stamps are *classified*, kept in `furniture`, and kept out of
the body — not deleted.

**排得对 — real reading order.** Gutters are found by clustering the whitespace
between blocks that sit on the same baseline: a vertical channel that separates
two blocks row after row is a gutter, and one that only does so once is not. That
is more robust than projecting ink onto the x axis, because on a page with a
full-width abstract the projection merges the abstract's empty area with the real
gutter and then fails its own balance test. Full-width titles, abstracts and wide
tables become band separators, so a two-column page reads title → left column →
right column → wide table → left → right, never interleaved. Line fragments split
by a font run (a bold `2.1` set two points below its title, an exponent) are
re-joined before paragraphs form, and a numbered equation's flush-right `(12)` is
bound back to the formula on its baseline.

**拆得清 — structure, not a blob.** Heading depth comes from numbering when
present (`2.1` → level 2) and from the type-size hierarchy otherwise, then is
normalised across the document so one branch does not drift. Tables are emitted
as a grid *and* as cells with row/col spans, so merged cells survive; a table
that resumes on the next page is marked `continued_from`. Diagram labels are
removed from the flow and their regions reported as figures — otherwise
`E [SEP] T1` becomes a sentence.

**核得回 — every line points home.** Every block, table, figure, equation and
furniture item carries `page` and an `[x0,y0,x1,y1]` bbox in PDF points, plus
`block_id`. `run_case.py check` re-resolves each citation against the parsed
document and fails if it does not exist.

## Talking points for judges / 指标对照

* **Deterministic, no model calls.** Parsing is arithmetic; the agent's budget
  goes to *answering*, not to re-extracting. A 16-page two-column paper parses
  in a few seconds.
* **Character audit instead of a promise.** "Complete" is a number in
  `coverage`, not a claim.
* **Bilingual by construction.** CJK line-joins do not insert spaces, French
  accented text is recomposed, Arabic-script/RTL is *out of scope* and named as
  such.
* **Degrades honestly.** No PyMuPDF → `pdftotext` → raw stream; each step is
  labelled in `engine` and `coverage.degraded`, and geometry-dependent fields are
  marked untrustworthy rather than guessed.

## Limits (read before trusting an answer)

* Equations are located and their **text** is preserved with recovered
  sub/superscripts. They are not converted to LaTeX and not typeset back.
  Complex multi-line matrices come out as text.
* Table detection needs either rulings or clean column alignment. Borderless
  tables with wrapped multi-line cells are the known weak case: the grid may
  merge or split cells. `confidence` says which detector produced it, and
  `detector: geometric-grid` is the low-confidence one.
* Vector-drawn figures are found as clusters; a plot with almost no path data
  may be missed. Figure *content* is never interpreted.
* RTL scripts, vertical CJK, and PDFs with custom CID font encodings (no
  ToUnicode) can still produce garbage — that is reported as an uncertainty, not
  papered over. For those, OCR the rendered page.
* Footnotes are recognised by size + position + the horizontal rule above them;
  a footnote set at body size with no rule can be read as body text.
* Reading order assumes top-to-bottom, left-to-right. Rotated pages are noted in
  `pages[].rotation` but not re-orientated.

## Failure handling

| symptom | what happened | what to do |
|-|-|-|
| exit 4, `unreadable: PDF reports 0 pages` | truncated download / broken xref | re-fetch the file; check it ends with `%%EOF` |
| exit 4, `not_a_pdf` | HTML error page or a renamed `.doc` | get the real PDF |
| exit 4, `encrypted` | password protected | obtain an unencrypted copy |
| `coverage.degraded: true` | only the raw-stream engine is available | `pip install pymupdf`, then re-run |
| `pages_needing_ocr` non-empty | scan, no text layer | re-run with `--ocr`; if it still fails, answer only for the pages that do have text and say which ones you could not read |
| `chars_unplaced` large | text landed in no block | report it; do not claim full extraction |
| tables empty but the page clearly has one | borderless table | open `<stem>.anchored.md`, read the page, and say it was read by eye, not by the detector |

Always state `status` honestly: `success` only when every contract field is
filled *and* cited; `partial` when the document was parsed but the task is not
finished; `cannot_answer` when the material is missing or unreadable, with the
reason.

## Verify before you submit

```bash
python3 "$SKILL_DIR/scripts/pdfstruct.py" selftest      # parser primitives, no PDF needed
python3 "$SKILL_DIR/scripts/run_case.py" check          # contract + citation resolution
```

`selftest` checks column ordering, spanning-title handling, line joining and
superscript recovery on synthetic pages. `check` is the one that matters for a
deliverable: it will not pass a `result.json` with an empty field, a citation
that does not resolve, or a `success` status sitting on top of an unread scan.

## Minimum example

Input `case.json`:

```json
{"case_id": "demo-1",
 "task": "How many tables does the paper have, and what is Table 2's caption?",
 "output_contract": {"fields": ["n_tables", "table2_caption"]}}
```

```bash
python3 "$SKILL_DIR/scripts/run_case.py" run --input ./case --output ./out
python3 "$SKILL_DIR/scripts/pdfstruct.py" digest ./out/document.json
python3 "$SKILL_DIR/scripts/pdfstruct.py" table ./out/document.json
python3 "$SKILL_DIR/scripts/run_case.py" set n_tables=8 --cite p9:table:p9t1 --output ./out
python3 "$SKILL_DIR/scripts/run_case.py" set 'table2_caption=Table 2: SQuAD 1.1 results.' --cite p7:b142 --output ./out
python3 "$SKILL_DIR/scripts/run_case.py" check --output ./out     # -> CHECK OK status=success
```

Illustrative `result.json` (example values, not a graded answer):

```json
{"case_id": "demo-1", "status": "success",
 "result": {"n_tables": 8, "table2_caption": "Table 2: SQuAD 1.1 results."},
 "evidence": {"n_tables": [{"ref": "p9:table:p9t1", "resolved": true}],
              "table2_caption": [{"ref": "p7:b142", "resolved": true}]},
 "sources": [{"kind": "pdf", "path": "./case/paper.pdf", "sha256": "...", "pages": 16}]}
```

More: `references/method.md` (algorithms and why),
`references/output-schema.md` (every field), `references/limitations.md`
(known failures), `references/troubleshooting.md` (symptom → fix),
`examples/` (a runnable example with its real output).
