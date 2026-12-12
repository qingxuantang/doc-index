# reader/ — EPUB bookshelf builder (experimental contrib)

Turns a doc-index sync mirror (`shared/doc-index/<project>/` in a shared
git repo) into one EPUB per project plus verbatim attachments, so the
whole documentation set can be read offline on an Android e-ink reader —
no per-site basic-auth logins on the device.

**Status: experimental.** It is validated on one multi-device fleet
(42 projects, hourly rebuilds, BOOX Max2 Pro). Interfaces may change;
it is not a core doc-index promise yet. Full setup + pitfalls:
[`docs/eink-reader.md`](../docs/eink-reader.md).

## Usage

```bash
pip install -r reader/requirements.txt

# Clone/pull the mirror repo and build the bookshelf:
python3 reader/build_epubs.py \
    --repo-url https://github.com/you/your-shared-repo.git \
    --workdir ~/.cache/doc-index-reader \
    --output ~/bookshelf

# Or build from an existing checkout, no git pull:
python3 reader/build_epubs.py \
    --source-dir /path/to/checkout/shared/doc-index \
    --repo-dir /path/to/checkout \
    --output ~/bookshelf
```

Then share `--output` to the reader with Syncthing (send-only on this
side, receive-only on the device) or any file-sync tool. Run the builder
on a schedule (e.g. hourly cron) after the producers' scan+sync runs.

Key options: `--subdir` (project root inside the mirror repo, default
`shared/doc-index`), `--projects a,b,c` (subset), `--author`,
`--language`, `--timezone` (cover timestamps), `--state`
(incremental-build state file). `--help` for all.

Private mirror repo: put a token in `$DOC_INDEX_GIT_TOKEN` or
`~/.config/doc-index/git-token` (mode 0600). The remote URL itself must
stay clean — never embed a token in it.

## Behavior

- Incremental: a project is rebuilt only when its content hash changes.
- Cover page lists docs by last-update (from mirror git history) and
  flags projects not synced for >30 days.
- Images are embedded (per-image and per-book size caps); oversized or
  missing images become placeholders.
- Non-markdown attachments (PDF/Office/…) are copied verbatim to
  `files/<project>/` (hardlinked when possible), with a per-file cap.
- Defense in depth: files named like secrets (`secret`/`credential`/
  `token`/`password`, `doc-index.yaml`) are never copied to the output,
  whatever the mirror contains. This does not replace reviewing what
  you sync in the first place — see the warning in the main README.

## Limits

- One EPUB per project; no merged "daily" volume yet.
- Handwriting annotations live in the reader app's internal database,
  not in the EPUB; preservation across hourly rebuilds is still being
  field-tested. Export annotations you care about.
- Kindle is out of scope (not Android, no Syncthing, no filesystem).
