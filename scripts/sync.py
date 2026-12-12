#!/usr/bin/env python3
"""Doc Index Sync — mirror the generated index + source docs to a shared git repo.

Optional post-scan step. When `sync.enabled: true` in `doc-index.yaml`,
`scan.py` calls this script to publish the project's docs into a target
subfolder of a shared git repo.

Why this exists: doc-index runs on one device, but the docs it indexes may
need to be readable from other devices that don't have direct filesystem
access. Sync provides eventual consistency via git so any device can
`git pull` the shared repo and read the latest snapshot.

Behavior:
- Reads the `sync:` block from `doc-index.yaml`
- Clones (first run) or fetches + hard-resets (subsequent runs) the configured
  remote repo into `local_clone_dir`
- Recreates `<target_subdir>/` inside the clone and populates it with:
    - source docs matching `repo.file_types` / `repo.ignore`
    - generated `_index.html` (from `serve.root/index.html`)
    - generated `_manifest.json` (from `serve.root/manifest.json`) if present
- Commits + pushes if there are changes
- **Soft-fails** — sync errors do NOT break `scan.py`. Local PWA keeps working.

Hard exclusions (permanent, NOT configurable per
project): the following never enter the shared repo, regardless of
`repo.file_types` / `repo.ignore`:
    - `doc-index.yaml` / `doc-index.yml` (contains serve.auth password and
      possibly a sync token — this exact leak has happened in production)
    - `.env*` files
    - `*.htpasswd` files
    - any file or directory whose name contains `secret`, `credential`,
      or `token` (case-insensitive)

Credentials: `sync.remote_url` should be a clean URL with no embedded
token. The push token is resolved, in priority order, from:
    1. environment variable `DOC_INDEX_GIT_TOKEN`
    2. file `~/.config/doc-index/git-token` (should be mode 0600)
    3. legacy fallback: a token embedded in `remote_url` userinfo
       (still read for compatibility, but stripped before use)
The token is handed to git through a credential helper that reads it from
the child process environment, so it never lands in the clone's
`.git/config` and never appears in argv. An existing clone whose origin
URL still embeds a token is rewritten to the clean URL on each run.

Also:
- Target filenames are sanitized for NTFS/Windows before publishing:
  `< > : " / \\ | ? *`, control chars (incl. CR/LF embedded in mail
  attachment names — these break every Windows clone of the shared repo),
  trailing dots/spaces, and reserved device names (CON/PRN/AUX/NUL/
  COM1-9/LPT1-9) are replaced/escaped. Collisions after sanitizing get a
  deterministic `__2`, `__3`, ... suffix.
- Timestamp churn suppression: if the only staged changes are
  `_index.html` / `_manifest.json` and they differ from HEAD only in
  generated-timestamp lines (e.g. `Updated 2026-12-11 22:59`), the files
  are restored from HEAD and no commit is made. Any other difference
  (file list, titles, manifest fields) still commits as before.

Usage:
    python3 sync.py <config.yaml>             # invoked by scan.py
    python3 sync.py <config.yaml> --dry-run   # list files that would be
                                              # published + show diff stat,
                                              # do not commit or push
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path

import yaml

# --- Hard exclusions -------------------------------------------------------
# Permanent safety floor. Do not make these configurable per project: the
# whole point is that a misconfigured ignore list cannot leak credentials
# into the shared repo.
HARD_EXCLUDE_NAMES = {"doc-index.yaml", "doc-index.yml"}
HARD_EXCLUDE_SUBSTRINGS = ("secret", "credential", "token")


def hard_excluded(name):
    """True if a file/dir name must never be synced, whatever config says."""
    low = name.lower()
    if low in HARD_EXCLUDE_NAMES:
        return True
    if low.startswith(".env"):
        return True
    if low.endswith(".htpasswd"):
        return True
    return any(s in low for s in HARD_EXCLUDE_SUBSTRINGS)


# --- Credentials -----------------------------------------------------------
TOKEN_ENV_VAR = "DOC_INDEX_GIT_TOKEN"
TOKEN_FILE = Path.home() / ".config" / "doc-index" / "git-token"


def resolve_external_token():
    """Token from env var or 0600 file; (token, source) or (None, None)."""
    tok = (os.environ.get(TOKEN_ENV_VAR) or "").strip()
    if tok:
        return tok, f"env {TOKEN_ENV_VAR}"
    try:
        if TOKEN_FILE.exists():
            mode = stat.S_IMODE(TOKEN_FILE.stat().st_mode)
            if mode & 0o077:
                print(f"  ! {TOKEN_FILE} is mode {mode:o}, should be 600")
            tok = TOKEN_FILE.read_text(encoding="utf-8").strip()
            if tok:
                return tok, str(TOKEN_FILE)
    except OSError as e:
        print(f"  ! could not read token file {TOKEN_FILE}: {e}")
    return None, None


def split_remote_url(remote_url):
    """Return (clean_url, embedded_token_or_None).

    Handles https://<token>@host/path and https://user:<token>@host/path.
    SSH-style URLs (git@host:path) and clean URLs pass through untouched.
    """
    m = re.match(r"^(https?://)([^/@]+)@(.+)$", remote_url)
    if not m:
        return remote_url, None
    scheme, userinfo, rest = m.groups()
    token = userinfo.split(":", 1)[1] if ":" in userinfo else userinfo
    # URL-decode minimal escapes a token might carry
    token = token.replace("%40", "@")
    return f"{scheme}{rest}", token


def git_base(token):
    """git argv prefix + env that injects `token` via credential helper.

    The helper reads the token from the environment, so the secret is in
    neither argv (visible in `ps`) nor .git/config. The empty first
    credential.helper resets any helpers configured on the host so a stale
    stored credential cannot shadow ours. GIT_TERMINAL_PROMPT=0 prevents
    hanging on an interactive prompt when auth fails.
    """
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    if not token:
        return ["git"], env
    env[TOKEN_ENV_VAR] = token
    helper = (
        "!f() { echo username=x-access-token; "
        f"echo \"password=${TOKEN_ENV_VAR}\"; }}; f"
    )
    return [
        "git",
        "-c", "credential.helper=",
        "-c", f"credential.helper={helper}",
    ], env


def redact(text, token):
    if text and token:
        return text.replace(token, "<redacted>")
    return text


def _run(cmd, cwd=None, check=True, env=None):
    """Run subprocess, capture stdout/stderr, raise on nonzero if check."""
    return subprocess.run(
        cmd, cwd=cwd, check=check,
        capture_output=True, text=True, env=env,
    )


def load_config(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def normalize_paths(cfg):
    cfg["repo"]["path"] = str(Path(cfg["repo"]["path"]).expanduser())
    if "serve" in cfg and "root" in cfg["serve"]:
        cfg["serve"]["root"] = str(Path(cfg["serve"]["root"]).expanduser())
    return cfg


def should_ignore(name, patterns):
    return any(fnmatch(name, p) or p in name for p in patterns)


def collect_source_docs(repo_path, file_types, ignore_patterns):
    """Walk repo_path, return (docs, hard_excluded_names).

    docs: list of (relative_path, absolute_path) matching `file_types`,
    not matching `ignore_patterns`, and not hard-excluded.
    hard_excluded_names: relative paths dropped by the hard-exclusion
    floor (names only — safe to print).
    """
    repo = Path(repo_path)
    exts = tuple(f".{ft.lower().lstrip('.')}" for ft in file_types)
    docs = []
    excluded = []
    for root, dirs, files in os.walk(repo):
        kept_dirs = []
        for d in dirs:
            if hard_excluded(d):
                excluded.append(str((Path(root) / d).relative_to(repo)) + "/")
            elif not should_ignore(d, ignore_patterns):
                kept_dirs.append(d)
        dirs[:] = kept_dirs
        for f in files:
            if hard_excluded(f):
                # Only report files that would otherwise have been synced;
                # a stray .env with no matching extension is not news.
                if f.lower().endswith(exts):
                    excluded.append(str((Path(root) / f).relative_to(repo)))
                continue
            if should_ignore(f, ignore_patterns):
                continue
            if f.lower().endswith(exts):
                abs_p = Path(root) / f
                rel_p = abs_p.relative_to(repo)
                docs.append((rel_p, abs_p))
    return docs, excluded


# --- NTFS filename sanitization -------------------------------------------
# The shared repo must be clonable on Windows. A single illegal name
# (mail-attachment PDFs have carried literal CR/LF in their filenames)
# makes `git clone` / `git reset --hard` fail on NTFS for every project.
_NTFS_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_NTFS_RESERVED = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)


def sanitize_component(name):
    """Make one path component legal on NTFS/Windows."""
    clean = _NTFS_ILLEGAL.sub("_", name)
    clean = clean.rstrip(". ")
    if not clean:
        clean = "_"
    stem, dot, rest = clean.partition(".")
    if stem.upper() in _NTFS_RESERVED:
        clean = stem + "_" + (dot + rest if dot else "")
    return clean


def sanitize_rel_path(rel_p):
    """Sanitize every component of a relative path; returns Path."""
    return Path(*(sanitize_component(p) for p in Path(rel_p).parts))


def ensure_local_clone(remote_url, branch, local_dir, token=None,
                       author_name=None, author_email=None,
                       target_subdir=None):
    """Ensure local_dir contains a git clone of remote_url@branch.

    `remote_url` must already be clean (no embedded token); `token` is
    injected per-command via credential helper. Also configures a local
    git identity inside the clone (NOT globally) so sync commits work even
    when the host root user has no global git identity set. Defaults are a
    generic bot identity; override via sync.author_name /
    sync.author_email in config.yaml.
    """
    git, env = git_base(token)
    local_dir = Path(local_dir).expanduser()
    # Sparse + blobless:
    # each project's clone only materializes its own target_subdir and
    # fetches with --filter=blob:none, so a large sibling project does
    # not get downloaded into every project's clone on every fetch.
    # Existing full clones are converted in place on their next run.
    def _apply_sparse():
        if not target_subdir:
            return
        for k, v in (("extensions.partialclone", "origin"),
                     ("remote.origin.promisor", "true"),
                     ("remote.origin.partialclonefilter", "blob:none")):
            _run(["git", "-C", str(local_dir), "config", k, v],
                 check=False)
        _run(["git", "-C", str(local_dir), "sparse-checkout", "init",
              "--cone"], check=False)
        _run(["git", "-C", str(local_dir), "sparse-checkout", "set",
              target_subdir], check=False)
    if (local_dir / ".git").exists():
        # Scrub any legacy embedded token out of .git/config.
        _run(["git", "-C", str(local_dir), "remote", "set-url",
              "origin", remote_url], check=False)
        _apply_sparse()
        _run(git + ["-C", str(local_dir), "fetch", "--filter=blob:none",
                    "origin", branch], env=env)
        # Checkout target branch and hard-reset to remote head to avoid stale
        # local state from a previous interrupted sync.
        _run(["git", "-C", str(local_dir), "checkout", branch], check=False)
        _run(["git", "-C", str(local_dir), "reset", "--hard", f"origin/{branch}"])
    else:
        local_dir.parent.mkdir(parents=True, exist_ok=True)
        _run(git + ["clone", "--depth", "1", "--filter=blob:none",
                    "--sparse", "--branch", branch,
                    remote_url, str(local_dir)], env=env)
        _apply_sparse()

    # Set local identity inside the clone. Safe to call repeatedly — git just
    # overwrites. Local-only (not --global), scoped to this clone.
    _run(["git", "-C", str(local_dir), "config", "user.name",
          author_name or "doc-index-sync"])
    _run(["git", "-C", str(local_dir), "config", "user.email",
          author_email or "noreply@doc-index.local"])
    return local_dir


def populate_target(clone_dir, target_subdir, source_pairs, index_html=None, manifest_json=None):
    """Recreate <clone_dir>/<target_subdir>/ with a fresh doc tree."""
    target = clone_dir / target_subdir
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    # Source docs — destination names sanitized for NTFS (see above).
    # Deterministic order so collision suffixes are stable across runs.
    used = set()
    renamed = []
    for rel_p, abs_p in sorted(source_pairs, key=lambda p: str(p[0])):
        clean_rel = sanitize_rel_path(rel_p)
        dest = target / clean_rel
        if dest in used:
            stem, suffix = dest.stem, dest.suffix
            n = 2
            while dest in used:
                dest = dest.with_name(f"{stem}__{n}{suffix}")
                n += 1
            clean_rel = dest.relative_to(target)
        used.add(dest)
        if clean_rel != Path(rel_p):
            renamed.append((str(rel_p), str(clean_rel)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(abs_p, dest)
    if renamed:
        print(f"  Sanitized {len(renamed)} NTFS-illegal filename(s):")
        for old, new in renamed[:10]:
            print(f"    {old!r} -> {new!r}")
        if len(renamed) > 10:
            print(f"    ... and {len(renamed) - 10} more")

    # Generated artifacts — prefixed with `_` to keep them visually separate
    # from source docs when receivers browse the shared repo.
    if index_html and Path(index_html).exists():
        shutil.copy2(index_html, target / "_index.html")
    if manifest_json and Path(manifest_json).exists():
        shutil.copy2(manifest_json, target / "_manifest.json")

    return target


# --- Timestamp-churn suppression -------------------------------------------
# scan.py stamps `Updated YYYY-MM-DD HH:MM` into _index.html on every run,
# so an hourly scan+sync would commit even when no doc changed. _manifest.json currently carries no timestamp, but other
# generators may add generated_at-style fields; normalize those too.
# Deliberately narrow: only generated-timestamp lines are normalized, so a
# changed file list / title / manifest field still produces a real diff.
_TIMESTAMP_PATTERNS = [
    # "Updated YYYY-MM-DD HH:MM" (scan.py template), with optional seconds
    (re.compile(r"\bUpdated \d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?"),
     "Updated <timestamp>"),
    # JSON-ish generated_at / updated_at / last_updated / generated fields
    (re.compile(r'("(?:generated_at|updated_at|last_updated|generated|timestamp)"'
                r'\s*:\s*")[^"]*(")'),
     r"\1<timestamp>\2"),
]


def _normalize_timestamps(text):
    for pat, repl in _TIMESTAMP_PATTERNS:
        text = pat.sub(repl, text)
    return text


def _is_timestamp_only_change(clone_dir, staged_paths):
    """True if every staged path is a generated artifact whose content
    differs from HEAD only in normalized timestamp lines.

    New or deleted artifacts are real changes (return False).
    """
    for rel in staged_paths:
        if Path(rel).name not in ("_index.html", "_manifest.json"):
            return False
        head = _run(["git", "-C", str(clone_dir), "show", f"HEAD:{rel}"],
                    check=False)
        if head.returncode != 0:
            return False  # newly added artifact
        work = Path(clone_dir) / rel
        if not work.exists():
            return False  # deleted artifact
        new_text = work.read_text(encoding="utf-8", errors="replace")
        if _normalize_timestamps(head.stdout) != _normalize_timestamps(new_text):
            return False
    return bool(staged_paths)


def commit_and_push(clone_dir, branch, commit_msg, dry_run=False, token=None):
    """git add + commit (only if there are staged changes) + push.

    Returns True if a commit was actually pushed; False if nothing changed.
    Retries once on push rejection by pulling --rebase first.
    """
    git, env = git_base(token)
    _run(["git", "-C", str(clone_dir), "add", "-A"])
    r = _run(["git", "-C", str(clone_dir), "diff", "--cached", "--quiet"], check=False)
    if r.returncode == 0:
        print("  No changes to sync — already up to date")
        return False
    staged = [p for p in _run(
        ["git", "-C", str(clone_dir), "diff", "--cached",
         "--name-only", "-z"]).stdout.split("\0") if p]
    if _is_timestamp_only_change(clone_dir, staged):
        print(f"  Only generated-timestamp changes in "
              f"{', '.join(staged)} — skipping commit")
        if not dry_run:
            # Restore index + worktree from HEAD so the clone is clean
            # for the next run's fetch/reset.
            _run(["git", "-C", str(clone_dir), "checkout", "HEAD", "--"]
                 + staged)
        return False
    if dry_run:
        stat_out = _run(["git", "-C", str(clone_dir), "diff", "--cached", "--stat"]).stdout
        print(f"  [dry-run] would commit + push:\n{stat_out}")
        return False

    _run(["git", "-C", str(clone_dir), "commit", "-m", commit_msg])
    push_r = _run(git + ["-C", str(clone_dir), "push", "origin", branch],
                  check=False, env=env)
    if push_r.returncode != 0:
        msg = redact((push_r.stderr or push_r.stdout or "").strip()[:300], token)
        print(f"  Push rejected — retrying after pull --rebase. ({msg})")
        # fetch+rebase instead of pull so the blob:none filter applies
        _run(git + ["-C", str(clone_dir), "fetch", "--filter=blob:none",
                    "origin", branch], env=env)
        _run(["git", "-C", str(clone_dir), "rebase", f"origin/{branch}"])
        _run(git + ["-C", str(clone_dir), "push", "origin", branch], env=env)
    return True


def main(argv):
    dry_run = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    if len(args) < 1:
        print("Usage: sync.py <config.yaml> [--dry-run]", file=sys.stderr)
        return 2
    config_path = args[0]

    cfg = normalize_paths(load_config(config_path))
    sync_cfg = cfg.get("sync") or {}

    if not sync_cfg.get("enabled", False):
        print("  Sync disabled (set sync.enabled: true to enable)")
        return 0

    raw_remote_url = (sync_cfg.get("remote_url") or "").strip()
    if not raw_remote_url or raw_remote_url.startswith("<"):
        print(f"  ✗ sync.remote_url not configured (got {raw_remote_url!r}); skipping")
        return 0

    branch = sync_cfg.get("remote_branch", "main")
    target_subdir = (sync_cfg.get("target_subdir") or "").strip()
    if not target_subdir or target_subdir.startswith("<"):
        print(f"  ✗ sync.target_subdir not configured (got {target_subdir!r}); skipping")
        return 0

    short_name = cfg["project"].get("short_name", "doc-index")
    default_clone = Path.home() / ".cache" / "doc-index-sync" / short_name
    local_clone_dir = (sync_cfg.get("local_clone_dir") or "").strip() or str(default_clone)

    include_docs = sync_cfg.get("include_docs", True)
    include_html = sync_cfg.get("include_html", True)

    commit_template = sync_cfg.get(
        "commit_message_template",
        "doc-index sync: {project} @ {timestamp}",
    )
    commit_msg = commit_template.format(
        project=cfg["project"].get("name", short_name),
        timestamp=datetime.now().strftime("%Y-%m-%d %H:%M"),
    )

    # Resolve credentials: external token wins; embedded-in-URL is legacy
    # fallback only. Either way git only ever sees the clean URL.
    clean_remote, embedded_token = split_remote_url(raw_remote_url)
    token, token_source = resolve_external_token()
    if token:
        cred_desc = f"external ({token_source})"
    elif embedded_token:
        token = embedded_token
        cred_desc = "legacy embedded in remote_url (move to env/file)"
    elif re.match(r"^(ssh://|git@|[^/@]+@[^/:]+:)", clean_remote):
        cred_desc = "SSH remote (host SSH key/agent)"
    else:
        # No token from env/file/URL: git will fall back to whatever
        # credential helper / stored credential the host has configured
        # (a common setup on servers). Say so instead of the
        # old misleading "none (SSH or public remote)". The helper value
        # itself is not printed.
        helper = _run(["git", "config", "--get", "credential.helper"],
                      check=False)
        if helper.returncode == 0 and helper.stdout.strip():
            cred_desc = "host git credential helper (configured in git config)"
        else:
            cred_desc = ("unknown (no token from env/file/URL; relying on "
                         "host git credentials if any)")

    author_name = sync_cfg.get("author_name")
    author_email = sync_cfg.get("author_email")

    print("→ Sync to shared repo …")
    print(f"  Remote: {clean_remote}  (branch: {branch})")
    print(f"  Credentials: {cred_desc}")
    print(f"  Target subdir: {target_subdir}")
    print(f"  Local clone: {local_clone_dir}")

    # Collect first so --dry-run can list exactly what would be published
    # even before touching the clone.
    source_pairs, hard_excluded = [], []
    if include_docs:
        source_pairs, hard_excluded = collect_source_docs(
            cfg["repo"]["path"],
            cfg["repo"].get("file_types", []),
            cfg["repo"].get("ignore", []),
        )
        print(f"  Collected {len(source_pairs)} source docs to publish")
        if hard_excluded:
            print(f"  Hard-excluded {len(hard_excluded)} path(s) "
                  f"(never synced): {', '.join(sorted(hard_excluded))}")
        if dry_run:
            print("  [dry-run] files that would be published:")
            for rel_p, _ in sorted(source_pairs, key=lambda p: str(p[0])):
                print(f"    {target_subdir}/{rel_p}")

    try:
        clone_dir = ensure_local_clone(
            clean_remote, branch, local_clone_dir, token=token,
            author_name=author_name, author_email=author_email,
            target_subdir=target_subdir,
        )

        index_html = manifest_json = None
        if include_html and "serve" in cfg:
            serve_root = Path(cfg["serve"]["root"])
            if (serve_root / "index.html").exists():
                index_html = serve_root / "index.html"
            if (serve_root / "manifest.json").exists():
                manifest_json = serve_root / "manifest.json"

        populate_target(
            clone_dir, target_subdir, source_pairs,
            index_html=index_html, manifest_json=manifest_json,
        )

        pushed = commit_and_push(clone_dir, branch, commit_msg,
                                 dry_run=dry_run, token=token)
        if pushed:
            print(f"  ✓ Pushed to {clean_remote} {branch}")
        return 0

    except subprocess.CalledProcessError as e:
        print(f"  ✗ sync failed: {e.cmd!r} returned {e.returncode}", file=sys.stderr)
        if e.stderr:
            print(f"     stderr: {redact(e.stderr[:500], token)}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"  ✗ sync failed: {redact(str(e), token)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
