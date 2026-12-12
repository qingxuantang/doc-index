# Proposal: E-ink reader integration — sync hardening upstream, EPUB builder as contrib, ops runbook as docs
> Date: 2026-12-12 · Author: galimuse · Status: implemented

## Problem

A working end-to-end setup now exists outside this repo: every project's
doc-index mirrors its source documents into a shared git repo
(`shared/doc-index/<project>/`), a builder turns each project into one EPUB,
and Syncthing delivers the bookshelf to an Android e-ink reader (BOOX Max2
Pro, Android 6.0) for local reading with handwriting annotations — no
per-site basic-auth logins on the device, hourly refresh. It was built and
validated across a multi-device fleet (42 projects) in December 2026.

Three parts of that work currently live only as uncommitted working-tree
changes and per-device copies, which is a divergence risk: any pull of this
repo can silently overwrite them.

1. **sync.py hardening** (already deployed on every device, not in this repo):
   - hard exclusion of `doc-index.yaml`, `.env*`, `*.htpasswd`, and files
     whose names contain secret/credential/token — never mirrored, regardless
     of per-project ignore config. This closes a real leak: a project's own
     `doc-index.yaml` (containing its basic-auth password and a token-bearing
     remote URL) was found inside the shared repo, because the file-type
     whitelist includes yaml and ignore did not exclude the config itself.
   - token externalization: remote URLs stay clean; the token is read from a
     0600 file / credential helper instead of being embedded in every yaml.
   - sparse-checkout + blobless fetch in the mirror clone, so one large
     project (1.1 GiB) does not make every project's fetch materialize
     gigabytes on every device.
   - NTFS-illegal filename sanitization (CR/LF in attachment names broke
     Windows clones) and timestamp-churn suppression (no commit when nothing
     changed).
2. **EPUB builder pipeline**: consumes `shared/doc-index/`, rebuilds only
   changed projects, embeds images, copies attachments alongside. Currently
   wired to one operator's paths and Syncthing target.
3. **Fleet operations knowledge**: staggered hourly scan/sync schedules,
   one-producer-per-target rule, e-ink pairing pitfalls (BOOX background-run
   permission silently blocking Syncthing-Fork; Android 6 root certificates
   vs. global discovery; folder invites not rendering, worked around by
   creating the folder manually with a matching folder ID; completion must
   be read from the peer device's needBytes, not local state).

## Proposal

Integrate in three layers, in this order:

### Layer 1 — sync hardening into core (bugfix, do first)
Land the sync.py changes above as a normal commit to this repo. They are not
an e-ink feature; they are correctness/security fixes for the existing sync
mechanism, and every doc-index user who enables sync is exposed to the
config-leak without them. The hard exclusion stays permanent and
non-configurable (defense in depth: the basic-auth password lives in
`doc-index.yaml` by design, so that file must never mirror).

### Layer 2 — EPUB builder as optional contrib (experimental)
Generalize the builder (paths, project list, output dir, optional Syncthing
target become configuration) and ship it as an optional module — e.g. a
`reader/` directory or an `epub` subcommand — explicitly marked
experimental. This is doc-index's differentiator ("documentation sites plus
an offline e-ink bookshelf" has no off-the-shelf equivalent), but it also
carries maintenance and issue load, so it should not become a core promise
until it has users beyond the original fleet.

### Layer 3 — operations runbook as docs only
The fleet-specific deployment (device list, cron layout, large-project
handling) does not enter the repo as code. A sanitized runbook does:
pairing steps, the Android 6 / BOOX pitfalls above, one-producer-per-target,
and handwriting-annotation storage behavior (annotations live in the
reader app's internal database, not inside the EPUB; export before relying
on them across rebuilds).

### Responsibility surface (README, prominent)
Publishing a "mirror everything + read on e-ink" recipe means users may
mirror sensitive documents to a git host. The README must state, up front:
dry-run file-list review is on by default for a project's first sync,
sensitive projects need an explicit ignore review, and the hard exclusion
cannot be turned off.

## Notes

- Audience is niche (doc-index users with an Android e-ink reader), which is
  why Layer 2 is contrib/experimental rather than core. Layer 1 is justified
  regardless of audience size.
- Kindle is out of scope: not Android, no Syncthing, no filesystem access.
  A Send-to-Kindle digest for selected projects is a possible later
  proposal, not part of this one.
- Open questions for approval: (a) Layer 2 placement — `reader/` directory
  vs. subcommand; (b) whether the builder should also emit a single merged
  "daily" EPUB; (c) annotation preservation across hourly EPUB rebuilds is
  still being field-tested — results should land in the runbook before
  Layer 2 is promoted out of experimental.

## Outcome (2026-12-12)

Approved and implemented in three commits (ledger #6 after
rebasing onto newer upstream proposals): sync hardening in core
(layer 1), EPUB builder generalized into `reader/` as experimental
contrib (layer 2, validated equivalent against the production
bookshelf: 42 projects, 0 errors), sanitized runbook at
`docs/eink-reader.md` plus README warning (layer 3). Open question
(a) resolved as `reader/` directory; (b) merged daily EPUB deferred;
(c) annotation preservation still field-testing, noted in runbook.
