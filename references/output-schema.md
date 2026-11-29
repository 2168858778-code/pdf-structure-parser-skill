# `document.json` field reference (schema `pdfstruct/1.1`)

Everything below is produced by `pdfstruct.py parse` / `run_case.py run`.
Coordinates are PDF points, origin top-left, `[x0, y0, x1, y1]`.
Pages are 1-based everywhere.

## Top level

| field | type | meaning |
|-|-|-|
| `schema` | str | `pdfstruct/1.1` |
| `input` | obj | `path`, `basename`, `bytes`, `sha256`, `pages` |
| `engine` | obj | `name` (`pymupdf`/`pdfplumber`/`pdftotext`/`raw-stream`), `version`, `geometry` (false = no coordinates), `degraded`, `notes[]` |
| `meta` | obj | `title`, `authors[]`, `affiliations[]`, `abstract`, `keywords[]`, `doi`, `arxiv`, `language_guess`, `page_size` |
| `stats` | obj | counts: `blocks`, `headings`, `tables`, `figures`, `equations`, `footnotes`, `references`, `furniture_items` |
| `pages` | arr | one row per page: `page`, `chars`, `segments`, `chars_body`, `chars_furniture`, `chars_table`, `chars_unplaced`, `has_text_layer`, `ocr`, `n_columns`, `n_tables` |
| `outline` | arr | `level`, `number`, `text`, `page`, `block_id`, `bbox` — the heading tree only |
| `blocks` | arr | the body, in reading order (see below) |
| `tables` | arr | see *tables* |
| `figures` | arr | see *figures* |
| `equations` | arr | see *equations* |
| `furniture` | arr | see *furniture* |
| `coverage` | obj | the character audit (see below) |
| `uncertainties` | arr | `{code, page?, detail}` |
| `pipeline` | obj | `table_segments_consumed`, `figure_segments_consumed`, `merged_line_fragments`, `ocr_used` |

## `blocks[]`

| field | meaning |
|-|-|
| `block_id` | `b12` — stable within one parse, used by `--cite` |
| `index` | 0-based position in reading order |
| `page` | 1-based page number |
| `column` | 0-based column index inside the page's column layout |
| `band` | 0-based vertical band index (bands are separated by full-width items) |
| `role` | `title`, `authors`, `heading`, `abstract`, `abstract_heading`, `body`, `list_item`, `figure_caption`, `table_caption`, `formula`, `footnote`, `reference`, `reference_heading` |
| `bbox` | `[x0,y0,x1,y1]` |
| `text` | the text as printed, wrapped lines joined, end-of-line hyphens resolved |
| `text_markup` | same text with recovered sub/superscripts: `H_{2}O`, `mc^{2}` |
| `text_verbatim_lines` | the un-joined lines — use this to audit a join or hyphen decision |
| `heading_level` | 1..n for headings, else `null` |
| `number` | section number when the heading was numbered; the number is removed from `text` |
| `continues_previous_page` | `true` when the block is the tail of a paragraph split by a page break |
| `font` | `size`, `bold`, `italic`, `family`, `size_ratio_to_body` |
| `confidence` | 0..1 for the *role assignment* |

`role` is a decision, not a fact. `confidence` below 0.8 means "verify with
`pdfstruct.py page`"; `text` is always what was extracted.

## `tables[]`

| field | meaning |
|-|-|
| `table_id` | `p6t1` = page 6, first table |
| `page`, `bbox` | location |
| `n_rows`, `n_cols` | grid size |
| `header_rows` | 0 or 1 — how many leading rows are headers |
| `grid` | `n_rows × n_cols` of cell text, `""` where a merged cell does not reach |
| `cells[]` | `{row, col, rowspan, colspan, text, bbox}` — `bbox` is `null` for the geometric detector |
| `caption`, `caption_block_id` | the nearest caption block, if any |
| `continued_from` | `table_id` of the table this one continues across a page break |
| `detector` | `pymupdf.find_tables` (0.9 confidence) or `geometric-grid` (0.62) |
| `confidence` | 0..1 |

Reading a value out of a table: use `header_rows` to separate header from data,
`grid` to get the value, `cells` to name its row and column when spans exist, and
`bbox` to send a reader back to the rectangle on the page.

## `figures[]`

`figure_id`, `page`, `bbox`, `kind` (`image` | `vector`), `caption`,
`caption_block_id`, `confidence`. Text inside a figure box is *not* in `blocks`;
it was removed from the flow on purpose.

## `equations[]`

`equation_id`, `page`, `block_id`, `bbox`, `text`, `text_markup`, `number`
(from a trailing `(12)`). Equations are detected by centring + math-character
density + a right-margin number. The text is preserved verbatim, not converted
to LaTeX.

## `furniture[]`

Running heads, footers, page numbers, rotated stamps and margin notes.
`page`, `role` (`header` | `footer` | `page_number` | `margin_note`), `text`,
`bbox`, `zone` (`top` | `bottom` | `margin`), `evidence[]` — e.g.
`"repeats on 9/16 pages"`. This is the audit trail for "page furniture was
separated, not dropped".

## `coverage`

| field | meaning |
|-|-|
| `chars_extracted` | characters extracted from the text layer |
| `chars_in_body` | characters placed in `blocks` |
| `chars_in_furniture` | characters classified as header/footer/margin |
| `chars_in_tables` | characters belonging to detected tables |
| `chars_unplaced` | **the audit residual** — should be ~0 |
| `segments_total` | visual line segments processed |
| `pages_needing_ocr` | pages with no text layer |
| `degraded` | engine cannot supply geometry |
| `per_page[]` | the same accounting per page |
| `unplaced_examples[]` | up to 200 samples of unplaced text with bbox |

The identity to check:

```
chars_extracted == chars_in_body + chars_in_furniture + chars_in_tables + chars_unplaced
```

## `result.json` (case level)

| field | meaning |
|-|-|
| `case_id` | from `case.json`, else the input directory name |
| `status` | `success` \| `partial` \| `cannot_answer` |
| `status_reason` | one line, always filled |
| `input` | `input_dir`, `case_json`, `pdfs[]`, `task_chars`, `contract_fields[]` |
| `result` | one key per `output_contract` field; `null` while unanswered |
| `evidence` | per field, `[{ref, resolved}]` — refs are `p3`, `p3:b12`, `p3:table:p3t1` |
| `document` | pointers to the parse artifacts + `coverage` |
| `sources` | `{kind, path, sha256, pages}` |
| `uncertainty` | inherited from the parse + anything you could not determine |
| `change_log` | append-only record of `run` / `set` steps |
