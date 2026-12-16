# Proposal: Fast book intake channel — push only to the offline_meditation source repo, shared repo via hourly sync
> Date: 2026-12-16 · Author: galimuse · Status: implemented

## Problem

Getting a new book onto the e-ink reader is slow and manual. The book
library project `offline_meditation` lives on WinPC
(`D:\git_repo\offline_meditation`) with category directories
`Finance&Math/`, `Philosophy/`, `Other/` and `Scifi/` (`Programming/` is
excluded from the shared bookshelf). The existing pipeline is hourly on
both hops: the WinPC batch scans and syncs to the shared repo around
`:20`, and the builder host builds EPUBs and pushes them to the reader
around `:40`. Adding a book by hand means waiting for both ticks — and
any shortcut that pushes the shared repo directly risks diverging from
the source repo, which is the one place the library is curated.

## Decision (simplified version, confirmed by Mark 2026-12-16)

**Only ever push the `offline_meditation` source repo.** The shared repo
is never pushed by hand; the WinPC hourly batch `sync` carries the book
into it. Two intake channels feed the source repo, split by file size.
Everything else — dedup, category placement,
triggering the downstream hops immediately instead of waiting for the
hourly ticks — is procedure around those two channels.

## Category classification (shared by channels A and B)

Both channels classify a book by the same rules (confirmed by Mark
2026-12-16), in this order:

1. **A category specified in the caption takes priority.** If Mark
   writes `入书库 <分类>`, the book goes into `<分类>` as named.
2. **If no category is specified, infer it from the book's title and
   content**, matching the existing categories first (`Finance&Math/`,
   `Philosophy/`, `Other/`, `Scifi/`). If an existing category fits,
   use it — do not create a new one.
3. **If genuinely no existing category fits, create a new category
   folder automatically.** Name it in English `Title_Case` (multi-word
   names joined with underscores or `&`, consistent with the existing
   style). The intake report must explicitly state that a new category
   was created and what it is called; Mark can rename or merge it
   afterwards.
4. **If classification is uncertain, file the book under `Other/` and
   say so in the report.** Uncertainty never blocks intake.
5. **`Programming/` is special**: it is excluded by the doc-index
   ignore rules and does not sync to the Onyx bookshelf. If the caption
   specifies `Programming`, or the book is inferred to be a programming
   book, the intake report must explicitly remind Mark that this book
   will not reach the bookshelf. (For such a book, the absence of a
   `Pushed to` line for it is expected, not an intake failure.)

## Channel A: Telegram → WinPC Codex (books ≤ 20MB)

The default path. Mark sends the book file to the WinPC Codex session
over Telegram with the caption `入书库 <分类>` ("add to library
<category>"), or with no category specified, in which case the shared
classification rules above decide the category. Codex then, in order:

1. **Confirm the attachment actually arrived.** The Telegram Bot API
   caps bot downloads at 20MB; an oversized file fails silently from
   the sender's side. If no attachment is present, stop and report —
   never proceed as if the book arrived. Books over 20MB go through
   channel B.
2. **Dedup before writing**: check the target category directory for an
   existing copy (same filename, and content hash where names differ).
   A duplicate is reported, not committed twice.
3. **Place the file** in the category directory decided by the shared
   classification rules above (caption-specified first, otherwise
   inferred, auto-creating a new category folder only when no existing
   category fits, `Other/` when uncertain), named for the book. A
   `Programming/` placement is allowed but never reaches the Onyx
   bookshelf — see rule 5.
4. **Commit and push the source repo, adding only the book file.**
   Never `git add -A`: the working tree contains an untracked
   `doc-index.yaml` that must not be swept into the commit.
5. **Run `scan.py` for this project immediately** (single run, not
   waiting for the `:20` batch) so the book syncs to the shared repo
   right away. Success is judged by the `Pushed to` line in the scan
   output — the exit code is not trustworthy and must not be the only
   check.
6. **Report back** on Telegram: category, filename, commit, and whether
   the `Pushed to` line was seen — plus, where applicable, that a new
   category was created (and its name), that the book was filed under
   `Other/` because classification was uncertain, or that a
   `Programming/` book will not sync to the Onyx bookshelf.

Timing: avoid running step 5 concurrently with the `:20` hourly batch
on WinPC; if intake lands on the tick, let the batch finish (or let the
batch itself carry the book) rather than racing two scans.

## Channel B: Galimuse → SSH to WinPC (large books)

For books over the 20MB Telegram limit, Mark sends the book to
Galimuse (approved variant, confirmed by Mark 2026-12-16, replacing
the earlier direct-push/PAT design). Galimuse then, in order:

1. **Transfer the file to WinPC over SSH** into the category directory
   of the `offline_meditation` clone decided by the shared
   classification rules above (a category Mark specifies takes
   priority; otherwise infer, auto-create only when no existing
   category fits, `Other/` when uncertain; same dedup and
   add-only-the-book rules as channel A).
2. **Commit and push the source repo from WinPC using WinPC's existing
   credentials** — no new PAT is created for this channel.
3. **Run `scan.py` for this project immediately** on WinPC (single run,
   not waiting for the `:20` batch), judging success by the
   `Pushed to` line as in channel A.
4. **Manually trigger the mm builder** (below) so the EPUB reaches the
   reader without waiting for the `:40` hourly build.
5. **Report back**: category, filename, commit, and whether the
   `Pushed to` line was seen — plus, where applicable, that a new
   category was created (and its name), that the book was filed under
   `Other/` because classification was uncertain, or that a
   `Programming/` book will not sync to the Onyx bookshelf.

A fine-grained PAT scoped to the `offline_meditation` repo is demoted
to an optional future item, to be revisited only if WinPC is offline
for an extended period; it is not a prerequisite for channel B. If
WinPC is briefly offline, channel B simply waits for it to return.

## Supporting changes

- **`doc-index.yaml` `file_types` gains `epub`**, so EPUB books are
  surfaced by the scan instead of being filtered out of the library
  project. (The untracked-yaml caution in channel A stands regardless:
  intake commits add the book file only.)
- **Shared `add_book` intake script on WinPC**: WinPC keeps one common
  `add_book` script (dedup, category placement per the shared
  classification rules above — including auto-creating a new category
  folder when no existing category fits — add-only-the-book
  commit/push, immediate scan) shared by the Codex intake rules
  (channel A) and Galimuse's SSH intake (channel B), so both channels
  run exactly the same procedure instead of two copies of it.
- **WinPC batch pulls before it scans**: for each project, the hourly
  batch runs `git pull --ff-only` before `scan.py`, so any source-repo
  push made outside WinPC is aligned into the WinPC clone before
  syncing to the shared repo. Fast-forward only — a diverged clone
  fails loudly instead of merging silently.
- **Trigger the builder immediately after intake**: once the book is in
  the shared repo, manually run the builder host's `run.sh` instead of
  waiting for the `:40` hourly build, so the EPUB reaches the reader in
  minutes. The hourly build remains the safety net for anything the
  manual trigger misses.
- **Dedup is directory + hash**, on both channels, before any commit.
- **`Programming/` stays out of the shared repo and off the Onyx
  bookshelf** — it is excluded by the doc-index ignore rules. Intake
  may still file a book there when the caption specifies `Programming`
  or the book is inferred to be a programming book, but the report
  must explicitly remind Mark it will not sync to the bookshelf.

## Validation

- Channel A end to end with a small test book: caption intake → file in
  the right category → source-repo commit containing only that file
  (verify with `git show --stat`, `doc-index.yaml` absent) → scan output
  shows `Pushed to` → manual builder run → book visible on the reader.
- Oversized-file drill: send a >20MB file via channel A and confirm the
  missing attachment is detected and reported, not silently dropped.
- Duplicate drill: re-send an existing book; confirm dedup reports it
  and no second commit is made.
- Channel B end to end with a large (>20MB) test book: Galimuse SSH
  transfer to WinPC → `add_book` commit/push with WinPC's existing
  credentials (commit contains only that file) → immediate scan shows
  `Pushed to` → manual mm builder run → book visible on the reader.
- Confirm no `Programming/` content appears in the shared repo after a
  batch cycle.
- Classification drills: a book sent with no category is inferred into
  an existing category when one fits; a book fitting no existing
  category auto-creates a new `Title_Case` category folder and the
  report names it; an uncertain book lands in `Other/` with the
  uncertainty stated in the report and intake not blocked; a
  `Programming` book (caption-specified or inferred) is reported with
  the explicit reminder that it will not sync to the Onyx bookshelf.

## Risks / open questions

- **Concurrent scans** (manual single run vs the `:20` batch) can race
  on the shared repo; the procedure avoids the tick, but there is no
  lock enforcing it yet.
- **`scan.py` exit code is unreliable** — every intake must check the
  `Pushed to` output line; a green exit with no push line is a failure
  to report, not a success.
- **Channel B depends on WinPC being reachable over SSH.** Brief
  outages just delay intake; only if WinPC is offline for an extended
  period is the optional fine-grained PAT (scoped to this one repo)
  revisited as a fallback.
- **Inferred and auto-created categories can be wrong.** The mitigation
  is the report, not a gate: every intake report states the category
  used, names any newly created category, and flags `Other/` filings
  made out of uncertainty, so Mark can rename, merge or move afterwards.
  Intake is never blocked waiting for classification clarification.

## Outcome (2026-12-16)

Approved by Mark and implemented same day, including the channel B
variant (SSH transfer to WinPC, no new PAT) and the five category
classification rules above. Landed:

- **Shared intake script on WinPC**:
  `C:\Users\zhoub\ops\doc-index\add_book.ps1` — content-hash dedup,
  adds only the book file to the commit, commit/push of the
  `offline_meditation` source repo, immediate single-project scan with
  success judged by the `Pushed to` line, auto-creation of a new
  category folder when none fits, and an explicit warning marker for
  `Programming/` placements (excluded from the bookshelf). Verified by
  DryRun across these paths.
- **WinPC Codex intake rules** in its `AGENTS.md`: the five category
  classification rules, calling the shared script (channel A).
- **`offline_meditation` `doc-index.yaml` `file_types` gains `epub`**;
  dry-run verified EPUB books are picked up and `Programming/` stays
  excluded.
- **WinPC hourly batch pull guard**: all 6 projects now run
  `git pull --ff-only` before scan; one manual full round passed,
  6 projects OK, fail=0.

Not yet verified end to end: a real book intake (either channel) has
not been run for real — the first real book is the end-to-end test
(caption/SSH intake → source-repo commit with only that file → scan
`Pushed to` → builder → visible on the reader). The fine-grained PAT
scoped to `offline_meditation` remains an optional future item, to be
revisited only if WinPC is offline for an extended period; channel B
as implemented needs no new credential.
