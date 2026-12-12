# E-ink reader runbook — doc-index bookshelf on an Android e-reader

How to read every project's doc-index on an Android e-ink device
(validated on a BOOX Max2 Pro, Android 6.0) with hourly refresh and no
per-site basic-auth logins on the device.

## Architecture

```
each producer device          shared git repo            builder host
scan + sync (hourly,    ──►   shared/doc-index/    ──►   reader/build_epubs.py
staggered)                    <project>/                  (hourly)
                                                                │ Syncthing
                                                                ▼
                                                      e-ink reader
                                                      <output>/<project>.epub
```

- Producers push directly to the shared repo; there is no central
  relay. The builder host is just one more consumer that pulls.
- **One producer per target.** If the same project exists on several
  devices, exactly one of them has `sync.enabled: true`; the rest are
  local serving copies. Multiple producers overwrite each other.
- Stagger the hourly scan+sync across devices (e.g. :05/:15/:25/:30)
  and run the builder after them (e.g. :40) to avoid push collisions.
- Windows producers: use a scheduled task with a hidden window, and
  verify it really runs without popping a console.

## Before you enable sync anywhere

> Mirroring is publishing to a git host. Review first, then automate.

1. Run `python3 scripts/sync.py <config.yaml> --dry-run` and read the
   full file list for a project's **first** sync. Check that
   `repo.path` does not sweep in originals you never meant to mirror
   (medical records, chat exports, credentials, …).
2. Sensitive projects need an explicit `repo.ignore` review. When in
   doubt, exclude more: a too-wide exclusion costs a missing doc, a
   too-narrow one costs a leak. Note `scan.py` ignore matching and
   `sync.py` ignore matching have historically differed (basename
   fnmatch vs substring) — use wildcard forms (`*pattern*`) and verify
   the generated `_index.html` does not even list excluded titles.
3. The hard exclusion (`doc-index.yaml`, `.env*`, `*.htpasswd`, names
   containing `secret`/`credential`/`token`) is permanent and cannot
   be turned off. It exists because a project's own `doc-index.yaml` —
   basic-auth password and token-bearing remote URL included — was
   found inside a shared repo after the yaml file-type whitelist
   mirrored the config itself.
4. Keep `sync.remote_url` clean. Tokens belong in
   `$DOC_INDEX_GIT_TOKEN`, `~/.config/doc-index/git-token` (0600), or
   the host credential helper — never embedded in yaml or in a clone's
   `.git/config`. Prefer one fine-grained token per device so a leak
   revokes one device, not the fleet.
5. Large projects: the mirror clone is sparse + blobless, so one
   gigabyte-scale project does not materialize into every other
   project's clone. But every *full* clone of the shared repo (dashboards,
   backups, other tooling) will still fetch those blobs — convert those
   to sparse/blobless too, or keep big attachments out of sync.

## Builder host

See [`reader/README.md`](../reader/README.md). Run hourly from cron;
the builder is incremental and only rebuilds changed projects. Share
its output directory with Syncthing as **send-only**; the device side
is **receive-only**, so device-side changes can never flow back.

## Device pairing pitfalls (the expensive lessons)

- **Allow background running first.** On BOOX, if the system has not
  allowed Syncthing-Fork to run in the background, the service simply
  never starts ("Syncthing is not running" on the STATUS tab) and
  nothing else matters — no prompts, no connection, no error that
  points at the cause. Grant storage permission, exempt from battery
  optimization, relax run conditions (charging/Wi-Fi-only), then
  force-start once.
- **Old Android + global discovery.** Android 6 root certificates may
  fail against the Syncthing global discovery servers, so the device
  never learns the builder's address. Workaround: add the builder
  device manually on the reader and pin its address
  (`tcp://<builder-host>:22000`) instead of `dynamic`. Also make sure
  any cloud security group in front of the builder actually allows
  inbound 22000 TCP/UDP — a host firewall being off does not imply
  the cloud firewall is.
- **Folder invite never renders.** The builder can have the device
  added and the folder shared, cluster config exchanged, and the
  reader still shows "no folders found" with no accept prompt.
  Workaround: create the folder manually on the reader with the
  **exact same folder ID** as the builder side, internal storage,
  receive-only, shared with the builder device. Matching IDs pair the
  folders without the invite step.
- **Read completion from the peer, not from local state.** A builder
  reporting `needFiles: 0` means the *builder* lacks nothing. Whether
  the reader received anything is the peer device's
  `needBytes`/`needItems` in the folder completion API. Confusing the
  two once produced a confident "1 GB synced, 100%" report when zero
  bytes had moved.
- No camera on many e-readers: QR pairing is out; type IDs or use the
  manual-folder route above. No SD card is fine — internal storage
  (`/sdcard/...`) is the path either way.

## Reading and handwriting annotations

- BOOX NeoReader is the built-in reading engine, not a separate app
  icon; opening an EPUB from the library or a file manager uses it.
  Font size: tap center → bottom **Style/Layout** → size slider.
  EPUBs are reflowable, so this re-paginates cleanly.
- Handwriting/highlights/bookmarks are stored in the reader app's
  internal database (NeoReader: `/data/data/com.onyx.kreader/databases`),
  keyed by book path — **not inside the EPUB**. Copying the EPUB does
  not carry annotations. (PDF annotations are the exception; they can
  be embedded.)
- Export path: Contents → Handwriting list → export PNG/PDF to
  `Note/<book-name>/`; highlights export to txt the same way.
- The builder overwrites each EPUB in place (stable filename/path and
  chapter anchors), which is the best case for annotation retention,
  but preservation across hourly rebuilds — and position drift when
  pagination changes — is still being field-tested. Export annotations
  you care about until that is settled.

## Kindle

Out of scope: Kindle is not Android, has no Syncthing and no usable
filesystem. Options are Send-to-Kindle digests for selected projects
(each send is a new book; old versions are not overwritten), USB copy
of AZW3, or jailbreak + KOReader (not recommended for a primary
device). None of these is the hourly full-bookshelf experience.
