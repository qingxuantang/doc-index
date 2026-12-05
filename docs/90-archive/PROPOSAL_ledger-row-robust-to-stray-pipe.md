# Proposal: Ledger parser robust to a stray pipe in a Title cell

> Date: 2026-12-05 · Author: maintainer · Status: implemented

## Problem

The Proposal Ledger parser (`design_doc._find_ledger_table`) splits each table
row on `|` and accepts only rows that yield **exactly 7 cells**; a row of any
other width hits `else: break` ("don't touch a table we don't understand"). Its
splitter (`_split_ledger_row`) is a naive `strip("|").split("|")` that does not
honour markdown `\|` escaping.

So a single **unescaped literal `|` inside the free-text Title column** (easy to
type in a path/alternation like `en|zh`) over-splits that row to 8+ cells. The
parser then drops the row entirely. `sync_ledger` sees the proposal's slug as
"not yet listed" and **appends a fresh stub row**, while the original rich,
hand-authored row is silently discarded on rebuild.

Observed blast radius (2026-12-03, downstream repo `engine-michelin`): the daily
`scan.py` cron rewrote `DESIGN.md` row 17 to a stub every run. That left the git
tree dirty, which tripped a `build_site_v2` git-clean guard, which stopped
tarai.dev from rebuilding for 3 days. One typed pipe → silent content loss →
stalled downstream build. The ledger is shared by 5+ projects, so every one of
them carried the same latent trap.

## Change

Tolerate the over-split instead of dropping the row. New helper
`_coalesce_overwide_row(cells)`:

- Only Title is free text; `#` and `Date` are a fixed 2-cell head and
  `Status | Approved | Landed | Detail` a fixed 4-cell tail. For a row with >7
  cells, rejoin everything between head and tail back into Title with `|`.
- **Guarded**: only when the last cell still references a proposal
  (`PROPOSAL_...`). A genuinely foreign / misshapen table still falls through to
  the original `break` — conservative behaviour unchanged.
- **No escaping on write-back**: `_split_ledger_row` ignores `\|`, so escaping
  would not survive a round-trip. Tolerating the raw pipe keeps the row
  **idempotent** instead: re-parsing a rewritten over-wide row coalesces to the
  same 7 cells, so `sync_ledger` reports no change on the next pass.

`_find_ledger_table` calls the helper for any `len(cells) > 7` row before the
7-cell check; all other widths behave exactly as before.

## Why not just escape the pipe in the data

That fixes one instance (and we did, in the affected downstream row), but the
next typed pipe in any project re-arms the same silent-clobber + build-stall. The
durable fix is to make the parser not lose content on a single stray pipe. See
LL-014 / LL-015 (don't band-aid a single instance; fix the contract).

## Tests

`tests/test_ledger_robust.py` (self-contained, no network):
- unit: `_coalesce_overwide_row` repairs 8→7, rejoins the pipe into Title,
  returns None for exact-7 and for over-wide-but-not-a-proposal (conservative);
- parse: an over-wide row with a stray pipe is kept (not dropped), Title retains
  the pipe, slug still resolves; a foreign over-wide row still halts the scan;
- sync: the rich row survives the rebuild (no stub, no duplicate), status still
  advances, Approved/Landed still auto-fill, and a second pass is a no-op.

`tests/test_publish.py` stays green (20/20).

## Rollout

- `scripts/design_doc.py` in this repo (pushed to GitHub).
- The in-production **skill copy** `/root/.claude/skills/doc-index/scripts/`
  is a hand-synced duplicate (not a git tree); it is updated in the same change
  so cron picks up the fix. Both copies kept byte-identical (no drift).
