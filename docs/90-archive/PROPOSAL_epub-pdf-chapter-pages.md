# Proposal: PDF chapter pages — attachments reachable from the EPUB table of contents
> Date: 2026-12-14 · Author: galimuse · Status: abandoned

> **Abandoned 2026-12-14** — Mark decided PDFs are read directly as attachments (files/<project>/ on the device); no PDF chapter pages will be built. Archived without implementation.

## Problem

Only Markdown becomes EPUB chapters. Everything in `DOC_EXTS`
(`.pdf .doc .docx .ppt .pptx .xls .xlsx .csv .txt .mmd .epub .zip`) is
copied verbatim to `files/<project>/...` next to the EPUB, and the cover
page lists those attachments as plain text paths. For a project that *is*
a PDF library (39 PDFs, ~127MB, one README), the resulting EPUB is just
cover + README: the actual books are invisible from the table of
contents, and reading means leaving the book, opening a file manager,
and browsing `files/<project>/` by hand. The same gap exists, less
acutely, for every project with PDF attachments.

## Evidence (measured 2026-12-14 on the production bookshelf)

- 47 EPUBs; 23 projects have an attachment folder; **7 projects contain
  PDFs, 780 PDFs total**: one work archive with 708 PDFs (~921MB of
  attachments), the PDF-library project with 39 (~127MB), then 24, 6, 1,
  1, 1. Attachment impact is concentrated: two projects hold 747 of 780.
- Builder logic (production pipeline and `reader/build_epubs.py`, same
  code): `copy_attachments()` hardlinks `DOC_EXTS` files to
  `OUT/files/<project>/<relpath>` (60MB per-file cap, secret-name
  exclusions); `build_epub()` makes one `chNNN.xhtml` per Markdown file,
  TOC = cover + one flat entry per document; cover page appends
  attachment rows as unlinked text (`附件：files/<project>/<rel>（size）`).
- Proposal #7's `verify_epub` gate checks nav/ncx presence, manifest
  hrefs, and nav link count = TOC entries. Any new chapter type must
  extend this gate, not bypass it.

## Options

### (a) One generated chapter page per PDF — recommended

Each PDF gets a small XHTML chapter (cleaned title, category = top-level
directory, original filename, size, and a link to the attachment), added
to spine and TOC under a grouped "附件 / Attachments" section. The TOC
becomes the book list; the PDF itself stays where it is.

- Link form: chapter files live inside the EPUB container, attachments
  outside it, so the href is necessarily container-external, e.g.
  `../files/<project>/<url-encoded relpath>`. This is **not conforming
  EPUB** — a strict reader may ignore or block it. Whether the target
  e-ink reader (BOOX NeoReader) follows such a link and opens the PDF
  is **unknown and cannot be verified from the server; it is a
  device-validation gate** (see Validation). Even if the tap does
  nothing, the chapter page still shows the exact path and makes every
  PDF title visible/searchable in the TOC, which is most of the value.
- Cost: one tiny XHTML per PDF. The 708-PDF archive gains 708 chapter
  pages and a large TOC — grouping by top-level directory is therefore
  mandatory, not cosmetic (this also picks up the hierarchical-TOC item
  deferred in proposal #7, scoped to the attachment section first).
- Annotations: handwriting on the PDF itself is unaffected (the PDF
  file does not move or change). EPUB-side annotation anchors are
  protected by the naming rule below.

### (b) Embed PDFs inside the EPUB as spine items — rejected

EPUB requires a fallback for foreign resources in the spine; reader
support for PDF spine items is inconsistent and unknown on the target
device. It also duplicates the bytes (127MB–921MB inside the EPUB on
top of `files/`), makes every incremental rebuild resync the whole
book, and handwriting inside an embedded PDF is unlikely to persist.
All cost, speculative benefit.

### (c) Keep attachments out of the TOC, only linkify the cover list — insufficient alone

Cheap, and worth doing as part of (a) (same href on cover rows), but a
cover-page list is not navigation: no TOC entries, no grouping, and for
a 39-book library the cover becomes the whole interface. Rejected as
the sole fix.

## Design (option a)

- **Scope**: PDF only in v1. Other `DOC_EXTS` types stay cover-listed;
  extending later is a one-line set change once the mechanism is proven
  on device. Per-project opt-out via builder config
  (`attachment_chapters: auto|off`, default auto) for archives where
  hundreds of entries are noise.
- **Chapter page content**: cleaned title (filename stem, `_`/`-` →
  spaces), top-level directory as category, original relative path,
  human size, and the attachment link (link text = filename). No PDF
  text extraction, no thumbnails in v1.
- **File naming / anchor stability**: attachment chapters are appended
  *after* all Markdown chapters and named deterministically from the
  relative path, `att-<sha1(relpath)[:10]>.xhtml`. Existing `chNNN`
  names and order never change when PDFs are added/removed, so EPUB
  annotation anchors on Markdown chapters do not drift; an attachment
  chapter keeps its name across rebuilds as long as its path is stable.
- **TOC structure**: cover, flat Markdown entries (unchanged), then one
  `epub.Section` per top-level attachment directory (root-level PDFs
  under a single section), entries sorted by relpath. Markdown-side
  hierarchical TOC remains deferred; the grouping code should be
  written so it can be reused there later.
- **Cover page**: attachment rows become the same links; counts line
  gains the PDF count.
- **verify_epub extension**: expected TOC entries = 1 + Markdown + PDF
  chapters; every `att-*.xhtml` present in the zip; each contains the
  exact URL-encoded href for its attachment; manifest-href check must
  not flag the container-external links (they are deliberately not
  manifest items). Failure keeps the previous book, as in #7.
- **Incremental rebuild**: add a `BUILDER_VERSION` constant folded into
  the per-project content hash, so a builder change rebuilds every book
  exactly once instead of relying on manual state clearing (the #7
  forced rebuild, made systematic). Full rebuild measured at ~36s for
  45 books; only the 7 PDF projects change content, the rest rebuild
  byte-equivalent.
- **Both copies**: production pipeline and `reader/build_epubs.py`
  change together, with a regression test (fixture project with nested
  PDFs + Markdown) asserting chapter pages, grouped TOC, href encoding
  (spaces, CJK, `&` in filenames), and verify-gate counts.

## Validation

1. Unit/fixture tests as above; existing suites stay green.
2. Build the PDF-library book and the 708-PDF archive book locally;
   check EPUB size delta and TOC structure programmatically.
3. **Device gate (maintainer, on the e-ink reader)**: sync one test
   book; confirm (i) TOC shows grouped PDF entries, (ii) tapping a
   chapter link opens the PDF — or record that it does not, in which
   case ship anyway for TOC visibility if the maintainer accepts, or
   fall back to (c); (iii) existing handwriting annotations on a
   Markdown chapter and on a PDF are still in place after the rebuild.
4. Full rebuild via `BUILDER_VERSION` bump; verify 47/47 books pass
   the gate; confirm sync completion from the device-side need counts,
   not local state.

## Risks / open questions

- Container-external href behaviour is reader-specific; other readers
  may show dead links. The chapter page degrades gracefully (path is
  printed), and `reader/` documentation must state this plainly.
- A 708-entry TOC may be slow or unwieldy on device even grouped;
  the per-project opt-out is the escape hatch, default decided after
  the device gate.
- Filenames with characters that survive sync but break URL encoding
  or XHTML must be escaped, never dropped silently; the verify gate
  compares hrefs exactly so encoding bugs fail the build, not the book.
