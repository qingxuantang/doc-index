# Proposal: EPUB table of contents missing in most books — nav.xhtml silently dropped when any chapter contains an HTML comment
> Date: 2026-12-14 · Author: galimuse · Status: implemented

## Problem

On the e-ink reader, some generated EPUBs have a working table of contents
and some have none at all. For books with hundreds of pages this makes
navigation impractical. The builder (both the production pipeline and the
`reader/` contrib copy in this repo, same code) always constructs a TOC —
cover entry plus one entry per document — and adds both `EpubNcx` and
`EpubNav`, so the difference is not intentional.

## Evidence (measured 2026-12-14 on the production bookshelf, 45 books)

- 13 books contain `EPUB/nav.xhtml` with one link per document (+cover);
  **32 books have no nav.xhtml in the zip at all**, even though their
  `content.opf` declares it in the manifest (`properties="nav"`) and the
  spine references it. These are invalid EPUBs: a declared resource is
  missing.
- All 45 books have a complete `toc.ncx` (navPoint count = documents + 1).
  Readers that prefer the EPUB 3 nav document and do not fall back to NCX
  when the nav file is missing show no TOC — consistent with the observed
  NeoReader behaviour (inference; the missing-file defect itself is fact).
- Correlation is exact: **32/32 nav-less books contain at least one source
  markdown file with an HTML comment (`<!-- ... -->`); 13/13 nav-ful books
  contain none.** Book size, document count, and directory depth do not
  correlate (a 1-document book is affected; a 167-document book is not).
- Reproduction is deterministic per project and the failure is silent:
  the pipeline logs success and the book is published.

## Root cause

A chain of three defects, none of them in the TOC data itself:

1. **ebooklib 0.21 bug**: with the default `epub3_pages=True` option,
   `EpubWriter._get_nav()` scans every chapter for `epub:type="pagebreak"`
   markers (`ebooklib/utils.py:get_pages`). It iterates all lxml nodes,
   including HTML comment nodes, and calls
   `re.split(..., elem.get("epub:type", ""))`. For a comment node,
   `elem.get()` returns `None` (not the default), so `re.split` raises
   `TypeError: expected string or bytes-like object, got 'NoneType'`.
   Any chapter containing an HTML comment triggers it. HTML comments are
   common in these docs — e.g. this repo's own `docs/DESIGN.md` ledger
   status comment is enough to break the doc-index book itself.
2. **Swallowed exception**: `ebooklib.write_epub()` catches all exceptions
   and returns `False` unless `raise_exceptions` is set. The builder
   ignores the return value.
3. **Partial zip published as success**: `_write_items()` writes chapters
   and `toc.ncx` before `nav.xhtml`, so when nav generation raises, the
   zip is closed in a `finally` block missing exactly one file — the nav —
   and the builder atomically replaces the previous book with it.

## Fix

In both the production pipeline and `reader/build_epubs.py`:

1. **Disable the page-list scan**: pass
   `options={"epub3_pages": False}` to `write_epub`. We never emit
   pagebreak markers, so the page-list is always empty; disabling it
   removes the crashing code path with no loss. Verified in a sandbox
   rebuild of two affected books: nav.xhtml generated, link count =
   documents + 1.
2. **Fail loudly, never publish a partial book**: pass
   `raise_exceptions=True`, check the result, and after writing verify the
   zip contains `nav.xhtml` and `toc.ncx` and that every manifest href
   resolves to a zip entry. On failure keep the previous book and log an
   error instead of replacing it.
3. **Optional defence in depth**: strip HTML comments from chapter bodies
   before packaging (they carry no reading value and slightly bloat the
   book). Not required once (1) lands; decide during implementation.
4. **Force-rebuild the whole shelf once**: the incremental content hash
   will not change, so existing nav-less books would otherwise stay broken
   until their source next changes.
5. Report the comment-node crash upstream to ebooklib (or pin and note it
   in `reader/requirements.txt`).

## TOC structure improvement (same change, optional but recommended)

The current TOC is one flat level: cover + every document. That is usable
at 20 documents and painful at 300–1600. While touching this code:

- Group entries by top-level source directory into `Section`s when a book
  has subdirectories (e.g. `docs/10-next/`, `docs/90-archive/`), keeping
  document order and chapter file names (`chNNN.xhtml`) unchanged.
- Make the cover page's "recently updated" rows actual links to chapters
  (currently plain text), so the first page is also a navigation surface.

## Annotation-anchor impact

Handwriting annotations on the reader are stored outside the EPUB, keyed
by book path, and their survival across hourly rebuilds is still being
field-tested. This fix is anchor-neutral by construction: chapter file
names, order, and content do not change; only the previously missing
`nav.xhtml` appears (the spine already referenced it). The optional
section grouping changes TOC structure only, not chapter files. The
one-time force rebuild therefore carries no more anchor risk than a
normal hourly update.

## Validation

- Scripted check over the whole shelf: every EPUB contains nav.xhtml and
  toc.ncx, nav link count = NCX navPoint count = documents + 1, all OPF
  manifest hrefs present in the zip, nav/NCX parse as XML.
- Regression test in `reader/` (or `tests/`): a fixture project whose
  markdown contains an HTML comment must produce a book with nav.xhtml;
  a forced write failure must leave the previous book untouched.
- Spot-check on the device: one previously nav-less large book shows a
  TOC and jumps correctly; existing handwriting annotations still open
  on the right pages after the force rebuild.

## Outcome (2026-12-14)

Approved and implemented same day. Both builders (production pipeline
and `reader/build_epubs.py`) now pass `epub3_pages: False` +
`raise_exceptions: True` and run a post-write verify gate (nav.xhtml
and toc.ncx present, every manifest href resolves, nav link count =
documents + cover); on failure the previous book is kept and an error
logged. Regression test `tests/test_reader_nav.py` covers a fixture
with an HTML comment. Production shelf force-rebuilt once: 45/45
books verified with nav link count = docs + 1, 0 errors. Optional
TOC section grouping and cover links deferred — flat TOC restored
first; grouping can be its own proposal. Upstream ebooklib report
not filed; workaround noted in `reader/requirements.txt`.
