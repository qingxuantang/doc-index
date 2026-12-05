#!/usr/bin/env python3
"""Tests for the ledger parser's tolerance of a stray '|' in a Title cell.

Regression guard for the failure where an unescaped literal '|' in a proposal
row's free-text Title over-split the row to 8 cells, the parser dropped it, and
sync_ledger re-appended a bare stub -- silently clobbering the rich row and
leaving the tree dirty (which blocked a downstream git-clean build guard).

Self-contained: builds a throwaway repo in a temp dir. No network, no pytest.
Run: python3 tests/test_ledger_robust.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import design_doc as dd  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  XX  {name}")


# The Title carries a stray unescaped pipe (en|zh), exactly the real-world shape.
STRAY = "fix rsync exclude: skip en|zh/skill/admin pages"
HEADER = "| # | Date | Title | Status | Approved by | Landed | Detail |"
SEP = "|---|------|-------|--------|-------------|--------|--------|"


def _design(title, status, approved="—", landed="—"):
    row = f"| 1 | 2026-12-05 | {title} | {status} | {approved} | {landed} | " \
          f"[P](docs/90-archive/PROPOSAL_sample.md) |"
    return "# X · Design Doc\n\n## Proposal Ledger\n\n" + \
        "\n".join([HEADER, SEP, row]) + "\n"


def _make_repo(root, status="proposed"):
    (root / "docs" / "90-archive").mkdir(parents=True)
    (root / "docs" / "DESIGN.md").write_text(_design(STRAY, status), encoding="utf-8")
    (root / "docs" / "90-archive" / "PROPOSAL_sample.md").write_text(
        "# Proposal: Sample hardening proposal\n\n"
        "> Date: 2026-12-05 · Author: maintainer · Status: implemented\n\n"
        "## Problem\n\nbody\n",
        encoding="utf-8",
    )


def test_unit_coalesce():
    # 8 cells: the Title over-split into "a" + "b" by a stray pipe
    overwide = ["1", "2026-12-05", "a", "b", "implemented", "me", "2026-12-05",
                "`PROPOSAL_x.md`"]
    out = dd._coalesce_overwide_row(overwide)
    check("coalesce: 8 cells -> 7", out is not None and len(out) == 7)
    check("coalesce: pipe rejoined into Title", out and out[2] == "a|b")
    check("coalesce: head/tail preserved",
          out and out[0] == "1" and out[-1] == "`PROPOSAL_x.md`"
          and out[3] == "implemented")
    seven = ["1", "d", "t", "s", "a", "l", "`PROPOSAL_x.md`"]
    check("coalesce: exact 7 cells -> None (no-op)",
          dd._coalesce_overwide_row(seven) is None)
    foreign = ["1", "d", "a|b", "s", "x", "y", "just some | text"]
    check("coalesce: over-wide but Detail not a proposal -> None (conservative)",
          dd._coalesce_overwide_row(foreign) is None)


def test_parse_preserves_overwide_row():
    text = _design(STRAY, "proposed")
    row_line = text.splitlines()[-1]
    check("sanity: stray pipe makes the raw row 8 cells",
          len(dd._split_ledger_row(row_line)) == 8)
    tbl = dd._find_ledger_table(text)
    rows = tbl["rows"]
    check("parse: over-wide row kept, not dropped", len(rows) == 1)
    check("parse: Title retains the stray pipe",
          rows and "en|zh" in rows[0]["title"])
    check("parse: slug still resolves from Detail",
          rows and dd._slug_from_detail(rows[0]["detail"]) == "PROPOSAL_sample")


def test_parse_breaks_on_foreign_overwide_row():
    # A good row, then an over-wide row whose Detail is NOT a proposal: the parser
    # must stop there (unchanged conservative behaviour), not misread it.
    good = "| 1 | 2026-12-05 | ok | implemented | me | 2026-12-05 | " \
           "[P](docs/90-archive/PROPOSAL_sample.md) |"
    foreign = "| 2 | 2026-12-05 | a | b | c | d | e | f | g |"
    text = "## Proposal Ledger\n\n" + "\n".join([HEADER, SEP, good, foreign]) + "\n"
    rows = dd._find_ledger_table(text)["rows"]
    check("parse: foreign over-wide row halts scan (only good row kept)",
          len(rows) == 1 and rows[0]["num"] == 1)


def test_sync_does_not_clobber_rich_row():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _make_repo(root, status="proposed")   # status behind proposal -> forces rewrite
        res = dd.sync_ledger({}, str(root), dry_run=False)
        out = (root / "docs" / "DESIGN.md").read_text(encoding="utf-8")
        check("sync: no duplicate stub row appended",
              out.count("PROPOSAL_sample") == 1)
        check("sync: rich Title survived the rebuild (not stubbed)",
              "en|zh" in out and "Sample hardening proposal" not in out)
        check("sync: status advanced proposed -> implemented",
              "| implemented |" in out)
        check("sync: Approved/Landed auto-filled from proposal",
              "maintainer" in out)
        check("sync: reported the row as updated, not added",
              res["updated"] == ["PROPOSAL_sample"] and res["added"] == [])
        # idempotency: a second pass must be a no-op
        res2 = dd.sync_ledger({}, str(root), dry_run=True)
        check("sync: idempotent second pass (no updates, no adds)",
              res2["updated"] == [] and res2["added"] == [])


if __name__ == "__main__":
    for t in (test_unit_coalesce, test_parse_preserves_overwide_row,
              test_parse_breaks_on_foreign_overwide_row,
              test_sync_does_not_clobber_rich_row):
        print(t.__name__)
        t()
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)
