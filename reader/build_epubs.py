#!/usr/bin/env python3
"""EPUB bookshelf builder for doc-index sync mirrors (experimental contrib).

Consumes a shared git repo populated by doc-index sync
(`<subdir>/<project>/...`, default subdir `shared/doc-index`), rebuilds
only changed projects into one EPUB per project, and copies non-markdown
attachments alongside:

    <output>/<project>.epub
    <output>/files/<project>/...   pdf/pptx/xlsx/... copied verbatim
    <output>/manifest.json

Point a file-sync tool (e.g. Syncthing, send-only on this side) at the
output directory to deliver the bookshelf to an Android e-ink reader.
See docs/eink-reader.md in the doc-index repo for the full runbook.

Auth: if the mirror repo is private, the token is read from
$DOC_INDEX_GIT_TOKEN or ~/.config/doc-index/git-token (0600) and handed
to git via a credential helper reading the child env; never in argv or
.git/config. A clean remote URL is required (no embedded token).

Dependencies: markdown, EbookLib (see requirements.txt).

Examples:
    # clone/pull the mirror repo, build into ./bookshelf
    python3 build_epubs.py --repo-url https://github.com/you/shared.git \
        --workdir ~/.cache/doc-index-reader --output ./bookshelf

    # build from an existing checkout / plain directory, no git pull
    python3 build_epubs.py --source-dir /path/to/shared/doc-index \
        --output ./bookshelf
"""
import argparse, hashlib, html, json, os, re, shutil, subprocess, sys, time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# Runtime configuration, set from CLI args in main().
BASE = REPO = SRC = OUT = STATE_F = None
REMOTE = BRANCH = SUBDIR = None
AUTHOR = "doc-index"
LANGUAGE = "en"
TZ = timezone.utc
TOKEN_FILE = Path.home() / ".config" / "doc-index" / "git-token"

MAX_IMG_BYTES = 1_500_000        # single embedded image cap
MAX_IMG_TOTAL = 30_000_000       # per-book embedded image budget
MAX_FILE_BYTES = 60_000_000      # single copied attachment cap
DOC_EXTS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
            ".csv", ".txt", ".mmd", ".epub", ".zip"}
IMG_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
            ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp"}
# Never copy these into the output folder, whatever sync put in the repo.
NEVER_COPY_SUBSTR = ("secret", "credential", "token", "password")
NEVER_COPY_NAMES = {"doc-index.yaml", "doc-index.yml", "_index.html",
                    "_manifest.json"}

try:
    import markdown
    from ebooklib import epub
except ImportError as e:
    sys.exit(f"missing dependency ({e.name}); pip install -r requirements.txt")


CSS = """
body{font-family:serif;line-height:1.65;font-size:1.05em;color:#000}
h1{font-size:1.5em;line-height:1.3;border-bottom:2px solid #000;padding-bottom:.3em}
h2{font-size:1.25em} h3{font-size:1.1em}
pre{white-space:pre-wrap;word-wrap:break-word;font-size:.78em;line-height:1.4;
    border:1px solid #888;padding:.6em}
code{font-size:.85em}
table{border-collapse:collapse;font-size:.8em;line-height:1.4}
th,td{border:1px solid #666;padding:.3em .45em;text-align:left;vertical-align:top}
img{max-width:100%}
blockquote{border-left:3px solid #888;margin-left:0;padding-left:1em;color:#222}
.meta{color:#444;font-size:.85em}
.warn{border:2px solid #000;padding:.5em;font-weight:bold}
"""


def log(msg):
    print(f"[{datetime.now(TZ):%Y-%m-%d %H:%M:%S %Z}] {msg}", flush=True)


# ---------------------------------------------------------------- git ----
def git_env():
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    token = ""
    try:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if token:
        env["DOC_INDEX_GIT_TOKEN"] = token
    return env, bool(token)


def git(*args, check=True, timeout=600):
    env, has_token = git_env()
    cmd = ["git"]
    if has_token:
        helper = ("!f() { echo username=x-access-token; "
                  "echo \"password=$DOC_INDEX_GIT_TOKEN\"; }; f")
        cmd += ["-c", "credential.helper=", "-c", f"credential.helper={helper}"]
    cmd += list(args)
    r = subprocess.run(cmd, capture_output=True, text=True, env=env,
                       timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])}... rc={r.returncode}: "
                           f"{(r.stderr or r.stdout).strip()[:400]}")
    return r


def ensure_repo():
    """Clone (blobless+sparse, full history for git-log dates) or pull."""
    if not (REPO / ".git").exists():
        log(f"cloning mirror repo (blobless, sparse: {SUBDIR})")
        git("clone", "--filter=blob:none", "--sparse", "--no-checkout",
            "--branch", BRANCH, REMOTE, str(REPO), timeout=900)
        git("-C", str(REPO), "sparse-checkout", "set", SUBDIR)
        git("-C", str(REPO), "checkout", BRANCH, timeout=900)
        return
    try:
        git("-C", str(REPO), "fetch", "--prune", "origin", BRANCH,
            timeout=600)
        git("-C", str(REPO), "reset", "--hard", f"origin/{BRANCH}", timeout=600)
    except Exception as e:
        log(f"WARN pull failed, building from existing checkout: {e}")


def head_info():
    if REPO is None:
        return ""
    r = git("-C", str(REPO), "log", "-1", "--format=%h %cI", check=False)
    return r.stdout.strip()


def git_dates(proj_name):
    """(last_sync_iso, {relpath: YYYY-MM-DD}) from full-history log."""
    if REPO is None:
        return "", {}
    prefix = f"{SUBDIR}/{proj_name}"
    r = git("-C", str(REPO), "log", "-1", "--format=%cI", "--", prefix,
            check=False, timeout=120)
    last = r.stdout.strip()
    dates = {}
    r = git("-C", str(REPO), "log", "--format=@%cs", "--name-only",
            "-n", "3000", "--", prefix, check=False, timeout=300)
    cur = None
    for line in r.stdout.splitlines():
        if line.startswith("@"):
            cur = line[1:]
        elif line.strip() and cur:
            rel = line.strip()
            if rel.startswith(prefix + "/"):
                dates.setdefault(rel[len(prefix) + 1:], cur)
    return last, dates


# -------------------------------------------------------------- build ----
def project_files(proj: Path):
    return sorted(p for p in proj.rglob("*") if p.is_file())


def content_hash(proj: Path, files):
    h = hashlib.sha256()
    for p in files:
        h.update(str(p.relative_to(proj)).encode())
        h.update(str(p.stat().st_size).encode())
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


def title_of(text, fallback):
    m = re.search(r"^#\s+(.+)$", text, re.M)
    return re.sub(r"[*_`\[\]]", "", m.group(1)).strip()[:90] if m else fallback


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024


def copy_attachments(proj: Path, files):
    """Copy non-md docs to OUT/files/<proj>/; returns (list, bytes, skipped)."""
    dest_root = OUT / "files" / proj.name
    if dest_root.exists():
        shutil.rmtree(dest_root)
    copied, total, skipped = [], 0, []
    for p in files:
        rel = p.relative_to(proj)
        low = p.name.lower()
        if p.suffix.lower() not in DOC_EXTS:
            continue
        if low in NEVER_COPY_NAMES or any(s in low for s in NEVER_COPY_SUBSTR):
            skipped.append(f"{rel} (excluded name)")
            continue
        size = p.stat().st_size
        if size > MAX_FILE_BYTES:
            skipped.append(f"{rel} ({human(size)} > cap)")
            continue
        dest = dest_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(p, dest)  # hardlink: attachments can total ~1GiB
        except OSError:
            shutil.copy2(p, dest)
        copied.append((str(rel), size))
        total += size
    if dest_root.exists() and not copied:
        shutil.rmtree(dest_root)
    return copied, total, skipped



def verify_epub(path, expected_toc_entries):
    """Post-write gate (proposal #7): never publish a partial book.

    ebooklib can silently drop nav.xhtml (HTML-comment crash in its
    page-list scan) while the OPF still declares it. Check the zip
    actually contains nav + ncx, every manifest href resolves, and
    the nav link count matches the TOC we built. Raises RuntimeError
    on any mismatch; caller keeps the previous book.
    """
    import zipfile
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        opf = next((n for n in names if n.endswith(".opf")), None)
        if not opf:
            raise RuntimeError("verify: no .opf in epub")
        base = opf.rsplit("/", 1)[0] + "/" if "/" in opf else ""
        root = ET.fromstring(z.read(opf))
        hrefs = [el.get("href") for el in root.iter()
                 if el.tag.endswith("}item") and el.get("href")]
        missing = [h for h in hrefs
                   if base + urllib.parse.unquote(h) not in names]
        if missing:
            raise RuntimeError(f"verify: manifest hrefs missing: {missing[:5]}")
        nav = base + "nav.xhtml"
        ncx = base + "toc.ncx"
        for req in (nav, ncx):
            if req not in names:
                raise RuntimeError(f"verify: {req} missing from epub")
        nav_root = ET.fromstring(z.read(nav))
        links = [el for el in nav_root.iter() if el.tag.endswith("}a")
                 and (el.get("href") or "").split("#")[0].endswith(".xhtml")]
        if len(links) != expected_toc_entries:
            raise RuntimeError(
                f"verify: nav links {len(links)} != toc {expected_toc_entries}")
        ET.fromstring(z.read(ncx))  # ncx must parse

def build_epub(proj: Path, mds, attachments, last_sync, dates):
    name = proj.name
    mf = proj / "_manifest.json"
    if mf.exists():
        try:
            name = json.loads(mf.read_text(encoding="utf-8")).get("name") or name
        except Exception:
            pass
    book = epub.EpubBook()
    book.set_identifier(f"docindex-{proj.name}")
    book.set_title(name)
    book.set_language(LANGUAGE)
    book.add_author(AUTHOR)
    style = epub.EpubItem(uid="style", file_name="style.css",
                          media_type="text/css", content=CSS)
    book.add_item(style)

    rel_of = {p: str(p.relative_to(proj)) for p in mds}
    chapter_of = {rel_of[p]: f"ch{i:03d}.xhtml" for i, p in enumerate(mds)}
    img_budget = [MAX_IMG_TOTAL]
    img_seq = [0]
    skipped_imgs = []

    def embed_images(body, md_path):
        def repl(m):
            tag = m.group(0)
            src_m = re.search(r'src="([^"]*)"', tag)
            alt_m = re.search(r'alt="([^"]*)"', tag)
            src = src_m.group(1) if src_m else ""
            alt = html.unescape(alt_m.group(1)) if alt_m else ""
            placeholder = f"[image: {html.escape(alt)}]" if alt else "[image]"
            if re.match(r"^(https?:)?//|^data:", src):
                return placeholder
            target = (md_path.parent / urllib.parse.unquote(src)).resolve()
            try:
                target.relative_to(proj.resolve())
            except ValueError:
                return placeholder
            ext = target.suffix.lower()
            if ext not in IMG_MIME or not target.is_file():
                skipped_imgs.append(f"{rel_of[md_path]} -> {src} (missing/unsupported)")
                return placeholder
            size = target.stat().st_size
            if size > MAX_IMG_BYTES or size > img_budget[0]:
                skipped_imgs.append(
                    f"{rel_of[md_path]} -> {src} ({human(size)}, over cap/budget)")
                return f"[image too large to embed ({human(size)}): {html.escape(alt)}]"
            img_budget[0] -= size
            img_seq[0] += 1
            fname = f"img{img_seq[0]:04d}{ext}"
            book.add_item(epub.EpubItem(
                uid=f"img{img_seq[0]}", file_name=fname,
                media_type=IMG_MIME[ext], content=target.read_bytes()))
            return f'<img src="{fname}" alt="{html.escape(alt)}"/>'
        return re.sub(r"<img[^>]*>", repl, body)

    def rewrite_links(body, md_path):
        def repl(m):
            href = m.group(1)
            if re.match(r"^(https?:|mailto:|#)", href):
                return m.group(0)
            path_part = urllib.parse.unquote(href.split("#")[0])
            if not path_part:
                return m.group(0)
            target = (md_path.parent / path_part).resolve()
            try:
                rel = str(target.relative_to(proj.resolve()))
            except ValueError:
                return m.group(0)
            if rel in chapter_of:
                return f'href="{chapter_of[rel]}"'
            return m.group(0)
        return re.sub(r'href="([^"]*)"', repl, body)

    now_local = datetime.now(TZ)
    last_disp, stale_days = "unknown", None
    if last_sync:
        try:
            dt = datetime.fromisoformat(last_sync).astimezone(TZ)
            last_disp = dt.strftime("%Y-%m-%d %H:%M")
            stale_days = (now_local - dt).days
        except ValueError:
            last_disp = last_sync
    entries = sorted(((dates.get(rel_of[p], ""), rel_of[p]) for p in mds),
                     reverse=True)
    cover_rows = "".join(f"<p>{html.escape(d or '—')}　{html.escape(r)}</p>"
                         for d, r in entries)
    attach_rows = "".join(
        f"<p>attachment: files/{html.escape(proj.name)}/{html.escape(r)}"
        f" ({human(s)})</p>" for r, s in attachments)
    warn = (f"<p class='warn'>Warning: not synced for {stale_days} days; "
            f"this project may be stale (last sync {last_disp})</p>"
            if stale_days is not None and stale_days > 30 else "")
    cover = epub.EpubHtml(title="Contents (by last update)",
                          file_name="cover.xhtml", lang=LANGUAGE)
    cover.content = (
        f"<h1>{html.escape(name)}</h1>"
        f"<p class='meta'>{len(mds)} docs · last sync {last_disp} · "
        f"built {now_local:%Y-%m-%d %H:%M} · from doc-index sync mirror</p>"
        f"{warn}{cover_rows}"
        + (f"<h2>Attachments (in the files folder)</h2>{attach_rows}"
           if attachments else ""))
    cover.add_item(style)
    book.add_item(cover)
    chapters, toc = [cover], [epub.Link("cover.xhtml", "Contents (by last update)", "cover")]

    for i, p in enumerate(mds):
        rel = rel_of[p]
        text = p.read_text(encoding="utf-8", errors="replace")
        t = title_of(text, p.stem)
        body = markdown.markdown(
            text, extensions=["tables", "fenced_code", "toc", "sane_lists"])
        body = embed_images(body, p)
        body = rewrite_links(body, p)
        ch = epub.EpubHtml(title=t, file_name=f"ch{i:03d}.xhtml", lang=LANGUAGE)
        ch.content = (f"<p class='meta'>{html.escape(rel)}"
                      f"{' · ' + dates[rel] if rel in dates else ''}</p>" + body)
        ch.add_item(style)
        book.add_item(ch)
        chapters.append(ch)
        toc.append(epub.Link(f"ch{i:03d}.xhtml", t, f"ch{i}"))

    book.toc = toc
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav"] + chapters
    tmp = OUT / f".tmp-{proj.name}.epub"
    try:
        # epub3_pages=False: we emit no pagebreak markers, and ebooklib's
        # page-list scan crashes on HTML comments, silently dropping
        # nav.xhtml (proposal #7). raise + verify so a partial book is
        # never published over the previous good one.
        epub.write_epub(str(tmp), book,
                        options={"epub3_pages": False,
                                 "raise_exceptions": True})
        verify_epub(tmp, len(toc))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    out = OUT / f"{proj.name}.epub"
    os.replace(tmp, out)
    return name, out.stat().st_size, skipped_imgs


def main(argv=None):
    global BASE, REPO, SRC, OUT, STATE_F, REMOTE, BRANCH, SUBDIR
    global AUTHOR, LANGUAGE, TZ
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-url", help="mirror git repo URL (clean, no "
                    "embedded token); cloned/pulled into --workdir/repo")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--subdir", default="shared/doc-index",
                    help="project root inside the mirror repo")
    ap.add_argument("--source-dir", help="existing directory of "
                    "<project>/ folders; skips git clone/pull")
    ap.add_argument("--repo-dir", help="existing mirror checkout to read "
                    "git dates from (with --source-dir)")
    ap.add_argument("--workdir", default=str(
        Path.home() / ".cache" / "doc-index-reader"))
    ap.add_argument("--output", required=True,
                    help="bookshelf output directory (share this via "
                    "Syncthing or similar)")
    ap.add_argument("--state", help="incremental-build state file "
                    "(default: <workdir>/state.json)")
    ap.add_argument("--projects", help="comma-separated project names "
                    "to build (default: all)")
    ap.add_argument("--author", default="doc-index")
    ap.add_argument("--language", default="en")
    ap.add_argument("--timezone", default="UTC",
                    help="IANA timezone for cover timestamps")
    args = ap.parse_args(argv)
    if not args.repo_url and not args.source_dir:
        ap.error("one of --repo-url or --source-dir is required")

    BASE = Path(args.workdir).expanduser()
    OUT = Path(args.output).expanduser()
    STATE_F = (Path(args.state).expanduser() if args.state
               else BASE / "state.json")
    REMOTE, BRANCH, SUBDIR = args.repo_url, args.branch, args.subdir
    AUTHOR, LANGUAGE = args.author, args.language
    TZ = ZoneInfo(args.timezone)
    BASE.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    STATE_F.parent.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    if args.source_dir:
        SRC = Path(args.source_dir).expanduser()
        REPO = Path(args.repo_dir).expanduser() if args.repo_dir else None
    else:
        REPO = BASE / "repo"
        SRC = REPO / SUBDIR
        ensure_repo()
    if not SRC.is_dir():
        log(f"FATAL {SRC} missing after pull")
        return 1
    log(f"repo HEAD {head_info()}")
    state = {}
    if STATE_F.exists():
        try:
            state = json.loads(STATE_F.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    projects = sorted(p for p in SRC.iterdir() if p.is_dir())
    if args.projects:
        wanted = {x.strip() for x in args.projects.split(",") if x.strip()}
        projects = [p for p in projects if p.name in wanted]
    loose = sorted(p for p in SRC.iterdir()
                   if p.is_file() and p.suffix.lower() == ".md")
    if loose:
        log(f"note: {len(loose)} loose top-level md not in any project: "
            f"{[p.name for p in loose]}")
    seen, results = set(), []
    for proj in projects:
        seen.add(proj.name)
        try:
            files = project_files(proj)
            mds = [p for p in files if p.suffix.lower() == ".md"
                   and "_index" not in p.name]
            h = content_hash(proj, files)
            prev = state.get(proj.name, {})
            epub_f = OUT / f"{proj.name}.epub"
            changed = prev.get("hash") != h or not epub_f.exists()
            last_sync, dates = git_dates(proj.name)
            if not mds and not any(p.suffix.lower() in DOC_EXTS for p in files):
                results.append({"project": proj.name, "skipped": "no docs",
                                "last_sync": last_sync})
                state[proj.name] = {"hash": h}
                continue
            if changed:
                attachments, att_bytes, att_skipped = copy_attachments(proj, files)
                name, epub_bytes, skipped_imgs = build_epub(
                    proj, mds, attachments, last_sync, dates)
                for s in att_skipped:
                    log(f"  {proj.name}: attachment skipped {s}")
                for s in skipped_imgs[:20]:
                    log(f"  {proj.name}: image skipped {s}")
                if len(skipped_imgs) > 20:
                    log(f"  {proj.name}: ... {len(skipped_imgs) - 20} more images skipped")
                state[proj.name] = {
                    "hash": h, "name": name, "docs": len(mds),
                    "epub_bytes": epub_bytes, "files_count": len(attachments),
                    "files_bytes": att_bytes,
                    "built_at": datetime.now(timezone.utc).isoformat(),
                    "skipped_images": len(skipped_imgs)}
                log(f"BUILT {proj.name}: {len(mds)} docs, epub {human(epub_bytes)}, "
                    f"attachments {len(attachments)} ({human(att_bytes)}), "
                    f"last_sync {last_sync or '?'}")
            else:
                log(f"skip (unchanged) {proj.name}")
            entry = dict(state[proj.name])
            entry.update({"project": proj.name, "last_sync": last_sync,
                          "changed_this_run": changed})
            entry.pop("hash", None)
            results.append(entry)
        except Exception as e:
            log(f"ERROR {proj.name}: {type(e).__name__}: {e}")
            results.append({"project": proj.name, "error": str(e)[:300]})
    # remove outputs for projects gone from shared
    for old in list(state):
        if old not in seen and not args.projects:
            log(f"removing stale output for vanished project {old}")
            (OUT / f"{old}.epub").unlink(missing_ok=True)
            shutil.rmtree(OUT / "files" / old, ignore_errors=True)
            del state[old]
    STATE_F.write_text(json.dumps(state, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    built = [r for r in results if r.get("changed_this_run")]
    manifest = {
        "generated_at": datetime.now(TZ).isoformat(),
        "repo_head": head_info(),
        "projects": results,
        "totals": {
            "projects": len([r for r in results if "docs" in r]),
            "docs": sum(r.get("docs", 0) for r in results),
            "epub_bytes": sum(r.get("epub_bytes", 0) for r in results),
            "files_bytes": sum(r.get("files_bytes", 0) for r in results),
            "built_this_run": len(built),
            "errors": len([r for r in results if "error" in r]),
        },
    }
    tmp = OUT / ".tmp-manifest.json"
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, OUT / "manifest.json")
    free = shutil.disk_usage(OUT).free
    if free < 1_500_000_000:
        log(f"WARN disk free only {human(free)}")
    log(f"DONE {manifest['totals']} in {time.time() - t0:.1f}s, "
        f"disk free {human(free)}")
    return 0 if manifest["totals"]["errors"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
