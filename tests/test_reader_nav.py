#!/usr/bin/env python3
"""Regression test: EPUB nav.xhtml must survive HTML comments (proposal #7).

ebooklib's page-list scan crashes on HTML comment nodes and write_epub
swallowed the exception, publishing books whose OPF declares a nav
document that is missing from the zip. The builder now disables
epub3_pages, raises on write errors, and verifies the result.

Self-contained, no network. Needs reader deps:
  pip install -r reader/requirements.txt
Run: python3 tests/test_reader_nav.py
"""
import sys, tempfile, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "reader"))
try:
    import build_epubs
except SystemExit as e:  # missing markdown/ebooklib
    print(f"SKIP {e}")
    sys.exit(0)

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  XX  {name}")


with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    proj = td / "fixture-proj"
    proj.mkdir()
    (proj / "a.md").write_text(
        "# Alpha\n\n<!-- ledger status comment -->\n\nbody\n",
        encoding="utf-8")
    (proj / "b.md").write_text("# Beta\n\nplain\n", encoding="utf-8")
    build_epubs.OUT = td / "out"
    build_epubs.OUT.mkdir()
    mds = sorted(proj.glob("*.md"))
    name, size, _ = build_epubs.build_epub(proj, mds, [], None, {})
    book = build_epubs.OUT / "fixture-proj.epub"
    check("book written", book.exists() and size > 0)
    with zipfile.ZipFile(book) as z:
        names = z.namelist()
    check("nav.xhtml present despite HTML comment",
          any(n.endswith("nav.xhtml") for n in names))
    check("toc.ncx present", any(n.endswith("toc.ncx") for n in names))
    try:
        build_epubs.verify_epub(book, len(mds) + 1)
        check("verify_epub passes (nav links = docs + cover)", True)
    except Exception as e:
        check(f"verify_epub passes ({e})", False)
    try:
        build_epubs.verify_epub(book, 999)
        check("verify_epub rejects wrong toc count", False)
    except RuntimeError:
        check("verify_epub rejects wrong toc count", True)

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
