---
name: doc-index
description: |
  Generate a human-friendly documentation index PWA for any project — and make every AI optimization and upgrade a logged proposal (Proposal → Approved → Landed → Implemented), so development stays human-in-the-loop. Scans the repo filesystem (including untracked files); Markdown / Office / PDF open inline in the page. Served via nginx with basic auth (on by default) or locally. Config-driven — drop into any project on any server.

  **AUTO-INVOKE this skill (do NOT run scan.py directly via Bash) when the user says any of**:
  - 中文触发：更新索引 / 更新文档索引 / 刷新文档站 / 扫一下文档 / 重新扫文档 / 把 X 加到索引 / X 怎么没显示在网页上 / 把这个文档放到索引 / 索引文档更新 / 同步索引 / 文档站再扫一遍 / 索引怎么没看到
  - English triggers: refresh doc index, rebuild doc site, scan project docs, update doc index, regenerate documentation site, why is X missing from the doc site, sync the doc PWA, rescan docs
  - Setup triggers: set up doc index for X project / new project needs a doc PWA

  Also use when adding a NEW project's doc-index config from scratch, or troubleshooting why a file isn't showing up on the existing PWA.
---

# Doc Index — Project Document Index Generator

Generate a human-friendly PWA document index for any project repo — where every AI optimization and upgrade is recorded as a proposal (Proposal → Approved → Landed → Implemented), keeping development human-in-the-loop. Markdown / Office / PDF open inline.

[English README](./README.md) · [简体中文](./README_CN.md) · MIT licensed

> **This is a Claude Code skill.** Drop the repo into `~/.claude/skills/doc-index/` and Claude Code will auto-invoke it whenever you say "更新索引", "refresh doc index", or "set up doc index for X project". Or use the underlying scripts as a plain Python CLI — no Claude Code required.

> **Warning — sync mirrors documents to a git host.** If you enable
> `sync`, first run `python3 scripts/sync.py <config.yaml> --dry-run` and
> review the full file list before the first push; sensitive projects
> need an explicit `repo.ignore` review. The hard exclusion
> (`doc-index.yaml`, `.env*`, `*.htpasswd`, names containing
> `secret`/`credential`/`token`) is permanent and cannot be turned off.
> Keep `sync.remote_url` clean — tokens belong in
> `$DOC_INDEX_GIT_TOKEN`, `~/.config/doc-index/git-token` (0600), or a
> credential helper, never embedded in the yaml.
>
> **E-ink bookshelf (experimental):** `reader/build_epubs.py` turns a
> sync mirror into one EPUB per project for offline reading on an
> Android e-ink reader. See [`reader/README.md`](./reader/README.md)
> and the runbook [`docs/eink-reader.md`](./docs/eink-reader.md).

## Install as a Claude Code skill

```bash
# One-time install
git clone https://github.com/qingxuantang/doc-index.git ~/.claude/skills/doc-index

# Then in Claude Code (or any agent that loads Claude Code-style skills):
#   "set up doc index for my project at ~/projects/foo"
#   "更新索引"           # refresh the most recently active project
#   "把这个加到索引"      # add a doc, then re-scan
```

The skill's [SKILL.md](./SKILL.md) declares auto-invoke triggers so the agent picks it up without you having to remember the script paths.

## Install as a standalone CLI (no Claude Code)

```bash
git clone https://github.com/qingxuantang/doc-index.git
cd doc-index
cp config.example.yaml /path/to/your-project/doc-index.yaml
# edit the yaml
python3 scripts/serve.py init /path/to/your-project/doc-index.yaml
```

Works identically — the Claude Code wrapping is just an auto-invoke convenience, not a functional dependency.

## Project Registry (local)

When you set up a new project's doc-index on this server, add it to the table below. This is your local routing hint — when a user just says "更新索引" without naming a project, resolve via this table.

| Project | Config YAML | Scan command | Public URL | Cron |
|---|---|---|---|---|
| _(none yet — add your first project here after running `serve.py init`)_ | | | | |

If the user names a project that isn't here, ask whether to set up a new doc-index config for it (see Setup section).

## Architecture

- **Config**: `config.yaml` in the project or skill directory — all project-specific settings
- **Scripts**: `scripts/scan.py` (generate index), `scripts/serve.py` (deploy + auth), `scripts/icon.py` (PWA icons)
- **Templates**: HTML/JS/CSS templates in `templates/` (pure `{{PLACEHOLDER}}` style)
- **Output**: Static files served by nginx behind basic auth (on by default), installable as PWA

## Setup (First Time)

### Step 1: Create config.yaml

Copy `config.example.yaml` and customize for the project. **Set `serve.domain` to the public hostname** (required for the full nginx server block):

```bash
cp config.example.yaml /path/to/project/doc-index.yaml
# Edit: project.name, repo.path, serve.root, serve.url_base, serve.domain
```

### Step 2: Initialize deployment

```bash
python3 scripts/serve.py init /path/to/project/doc-index.yaml
```

This will:
1. Check nginx is running
2. Verify the repo exists
3. Create the serve directory
4. Symlink serve dir → repo
5. Generate PWA icons (from `project.color` + `project.short_name`)
6. Copy viewer templates (PDF.js, Markdown viewer, YAML viewer)
7. **Generate basic-auth htpasswd** + persist password back into config.yaml
8. Set up cron if `triggers.cron` configured
9. Run initial scan to generate `index.html`
10. Print the **complete nginx server block** (server + ssl placeholder + auth + location + http→https redirect + certbot hint)

The credentials are printed once — copy them somewhere safe.

### Step 3: Wire up nginx

Save the printed server block to `/etc/nginx/conf.d/<project>.conf`, then:

```bash
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d docs.example.com     # SSL
```

### Step 4: Verify + register

Open the configured URL on your phone/tablet (login with auth credentials), install as PWA.
Add a row to the **Project Registry** above so this skill can route `更新索引` to it later.

## Two deployment modes: local vs nginx

`serve.mode` picks the deployment target (default `nginx`):

- **`nginx`** (default) — the public flow above: nginx location + basic auth + a
  domain, with `serve.root/docs` a symlink that auto-follows the repo.
- **`local`** — run an HTTP server right on this box (or the LAN), no nginx, no
  domain, no auth. The repo is materialized as a **real copy** under
  `serve.root/docs` (portable across filesystems — e.g. a container-generated
  site served from WSL — and re-synced automatically on every scan).

Local quickstart:

```yaml
# doc-index.yaml
serve:
  mode: local
  root: /path/to/site        # keep OUTSIDE the repo (avoids indexing itself)
  url_base: "/"              # root serve — no prefix
  bind_host: 127.0.0.1       # 0.0.0.0 to share on the LAN (read the note below)
  bind_port: 8099
```

```bash
python3 scripts/serve.py init  /path/to/doc-index.yaml   # build (skips nginx/auth)
python3 scripts/serve.py serve /path/to/doc-index.yaml   # start the server
# → http://127.0.0.1:8099/   (override with --host 0.0.0.0 --port 8099)
```

> **Security:** local mode has **no auth** and `http.server` is dev-grade
> (single-threaded, no TLS). Binding `0.0.0.0` exposes `serve.root` to the whole
> LAN — keep sensitive content on `127.0.0.1`, or serve it through nginx + basic
> auth instead. The copy excludes `repo.ignore` (`.git`, `.env`, …) so those are
> never materialized into `serve.root`.
>
> Chinese filenames render correctly through the viewers (UTF-8 `fetch`); they
> only misrender if you hand-edit the URL to open a raw `.md` outside the viewer.

## Daily Usage

### Manual update
```bash
python3 scripts/scan.py /path/to/project/doc-index.yaml
```

### Check what changed
The scan script prints a summary of new/updated/removed files.

### Rotate auth password
```bash
python3 scripts/serve.py reset-auth /path/to/project/doc-index.yaml
```
Regenerates htpasswd + writes new password to config. Reload nginx after.

### Print just the nginx block
```bash
python3 scripts/serve.py nginx /path/to/project/doc-index.yaml
```

### Status check
```bash
python3 scripts/serve.py status /path/to/project/doc-index.yaml
```

### Cron (automatic)
If `triggers.cron` is set, `serve.py init` adds it to crontab. Logs go to `<serve.root>/scan.log`.

### Git hook (optional)
```bash
#!/bin/bash
# .git/hooks/post-merge
python3 /path/to/doc-index/scripts/scan.py /path/to/project/doc-index.yaml
```

## Status-board layout (`sections.promote`)

By default doc-index groups files by direct child folders of the repo root. If you want a "at-a-glance current state" view — what's actively in flight vs what's next vs what's archived — you can organize your docs into status subfolders and use `sections.promote` to lift them to top-level sections.

📋 **Full guide with lifecycle / what-goes-where / migration tips: [RECOMMENDED_LAYOUT.md](./RECOMMENDED_LAYOUT.md)**

Convention: prefix status folder names with a 2-digit sort code so they sort naturally.

```
docs/
├── 00-now/         current sprint (usually 1-3 files)
├── 10-next/        designed, awaiting sprint
├── 20-design/      architecture / long-term reference
├── 30-guide/       API / deployment / how-to
├── 40-business/    pitch / mockups / one-off context
└── 90-archive/     completed / superseded
```

Then in `doc-index.yaml`:

```yaml
sections:
  auto: true
  promote:
    - "docs/00-now"
    - "docs/10-next"
    - "docs/20-design"
    - "docs/30-guide"
    - "docs/40-business"
    - "docs/90-archive"
  overrides:
    "docs/00-now":
      title: "🟢 NOW — currently in flight"
      color: "#27ae60"
    "docs/10-next":
      title: "🟡 NEXT — designed, awaiting sprint"
      color: "#e67e22"
    "docs/20-design":
      title: "📐 DESIGN — architecture + reference"
      color: "#2d5f8a"
      collapsed: true
    "docs/30-guide":
      title: "📖 GUIDE — API / how-to"
      color: "#8e44ad"
      collapsed: true
    "docs/40-business":
      title: "💼 BUSINESS"
      color: "#95a5a6"
      collapsed: true
    "docs/90-archive":
      title: "📦 ARCHIVE"
      color: "#7f8c8d"
      collapsed: true
```

Promoted sections render **before** all other sections, in the order listed in `promote`. Backward compatible — without `promote` the layout is unchanged.

## What gets indexed (doc-only)

Doc-index is **deliberately a documentation browser, not a code browser**. Its job: help someone glance at a project and understand the plan / spec / diagrams / notes — without ever opening source code.

The indexer is a positive whitelist driven by `repo.file_types` in config:

| Category | Default-included extensions |
|---|---|
| Text docs | `pdf`, `md`, `txt`, `html`, `ipynb`, `yaml`, `yml` |
| Office | `xlsx`, `xls`, `csv`, `docx`, `doc`, `pptx`, `ppt` |
| Images / diagrams | `png`, `jpg`, `jpeg`, `gif`, `webp`, **`svg`** |

Anything outside this list — `.py`, `.js`, `.ts`, `.go`, `.rs`, `.toml`, `.lock`, dotfiles, etc. — is silently skipped during scan. If you need a project-specific carve-out, edit `repo.file_types` in that project's `doc-index.yaml`.

The viewers handle each type appropriately:
- PDF / images / SVG → inline preview
- MD → built-in markdown viewer
- YAML → built-in YAML viewer (browsable, filterable)
- IPYNB → opened in new tab (browser renders)
- Office (doc/docx/xls/xlsx/ppt/pptx) → local `office-viewer.html` shows a
  PDF.js preview of a pre-converted PDF; falls back to in-browser SheetJS /
  mammoth.js rendering when the PDF cache misses. See **Office preview**
  below.

### Office preview (PDF pre-conversion)

Microsoft's Office Online viewer (`view.officeapps.live.com`) is unusable
when your doc index is behind basic auth — Microsoft's servers can't fetch
the file. Doc-index instead converts Office files to PDF locally and serves
them through the bundled PDF.js viewer. Layout under `serve.root`:

```
pdf-cache/
  index.json            # repo-relative-path → {key, mtime, size, sha256}
  <key>.pdf             # converted PDF (key = sha256[:16] of source)
```

Conversion runs automatically after each `scan.py` (it shells out to
`scripts/convert-office.py` with the same config). The script:

- walks `repo.path`, following symlinks, picking up Office extensions
- skips files whose mtime+size+sha256 already match the cache
- uses **LibreOffice headless** (`libreoffice --headless --convert-to pdf`)
- for occasional .pptx / .docx files LibreOffice refuses to open, re-saves
  them via `python-pptx` / `python-docx` and retries
- cleans up orphan PDFs whose source no longer exists

The client-side fallback (`sheetjs.min.js`, `mammoth.min.js`) is bundled in
the served root — no CDN dependency, no SRI concern, works under strict
`script-src 'self'` CSP. The fallback only fires on cache miss; once a file
has been converted once, all subsequent views serve the PDF.

## Config Reference

See `config.example.yaml` for all fields. Key fields:

- `project.*` — name, color, language, subtitle
- `repo.path` — path to the project repo
- `repo.file_types` / `repo.ignore` — what to index, what to skip
- `serve.root` / `serve.url_base` — where the static site lives + URL prefix
- `serve.domain` — public hostname (required for full server block)
- `serve.auth.*` — basic-auth on by default; user `admin`, auto-generated password
- `quick_links` — top-of-page shortcuts
- `sections.*` — auto-generate from folders + optional per-folder overrides
- `tags.*` — auto-tag new/updated files based on git timestamps
- `triggers.cron` — cron schedule (5-field expression)
- `external_sources` — adapter configs for pulling from APIs

## Adapters (External Sources)

Pull documents from external APIs by adding an adapter in `adapters/`:

```yaml
external_sources:
  - name: "GitHub Releases"
    adapter: "github_releases"
    config:
      repo: "owner/repo"
      token_env: "GITHUB_TOKEN"
      download_to: "releases/"
```

Reference implementation: `adapters/github_releases.py`.

## Critical Rules

- **Doc-only filter is core to the product** — adding source-code extensions to `repo.file_types` is almost always a misuse. Use a separate tool for code search.
- Config drives everything — never hardcode project-specific values in templates or scripts
- scan.py is idempotent — safe to run repeatedly
- serve.py init is non-destructive — checks before overwriting
- All paths in HTML are URL-encoded for non-ASCII filenames
- Basic auth is ON by default; disable with `serve.auth.enabled: false` only if you have another protection layer

## Dependencies

**Required**

- Python 3.8+
- PyYAML (`pip install pyyaml`)
- nginx (running, with permission to read serve root)
- Either `htpasswd` (apache2-utils) OR `openssl` — needed for auth setup

**Optional**

- Pillow — `icon.py` PWA icon generation
- **LibreOffice** (writer + impress + calc) — Office → PDF preview
  - Debian/Ubuntu: `apt install libreoffice-writer libreoffice-impress libreoffice-calc`
  - RHEL/Fedora/OpenCloudOS: `dnf install libreoffice-writer libreoffice-impress libreoffice-calc`
- **python-pptx / python-docx / openpyxl** — repair files LibreOffice can't
  open directly (soft fallback; install only if you see "failed" rows in
  `convert-office.py` output): `pip install python-pptx python-docx openpyxl`

Without LibreOffice, Office files degrade to client-side rendering for
`.docx` / `.xlsx` and a download prompt for `.doc` / `.xls` / `.ppt` /
`.pptx`. The PWA still works, you just get less fidelity on legacy formats.
