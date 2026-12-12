#!/usr/bin/env python3
"""Tests for scripts/sync.py hardening (proposal #3, layer 1).

Self-contained, no network. Run: python3 tests/test_sync.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sync  # noqa: E402

PASS, FAIL = 0, 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"  XX  {name}")


# hard exclusion floor
for name in ["doc-index.yaml", "doc-index.yml", "DOC-INDEX.YAML",
             ".env", ".env.local", "site.htpasswd",
             "my-secret-notes.md", "credentials.json", "api-token.txt",
             "Secrets"]:
    check(f"hard-excluded {name}", sync.hard_excluded(name))
for name in ["DESIGN.md", "notes.yaml", "environment.md", "tokenizer.md"]:
    # tokenizer.md contains "token" -> excluded by design (floor is blunt)
    expect = name == "tokenizer.md"
    check(f"hard-excluded({name}) == {expect}",
          sync.hard_excluded(name) == expect)

# remote URL splitting
clean, tok = sync.split_remote_url("https://github.com/you/repo.git")
check("clean URL untouched", clean == "https://github.com/you/repo.git"
      and tok is None)
clean, tok = sync.split_remote_url("https://abc123@github.com/you/repo.git")
check("embedded token stripped", clean == "https://github.com/you/repo.git"
      and tok == "abc123")
clean, tok = sync.split_remote_url(
    "https://user:abc123@github.com/you/repo.git")
check("user:token stripped", clean == "https://github.com/you/repo.git"
      and tok == "abc123")
clean, tok = sync.split_remote_url("git@github.com:you/repo.git")
check("SSH URL untouched", clean == "git@github.com:you/repo.git"
      and tok is None)

# NTFS sanitization
check("CR/LF stripped", sync.sanitize_component("a\r\nb.pdf") == "a__b.pdf")
check("illegal chars", sync.sanitize_component('a<b>c:d"e|f?g*h') ==
      "a_b_c_d_e_f_g_h")
check("reserved name", sync.sanitize_component("CON.txt") == "CON_.txt")
check("trailing dot/space", sync.sanitize_component("name. ") == "name")
check("empty after clean", sync.sanitize_component("...") == "_")
check("path components", str(sync.sanitize_rel_path(Path("a:b/c?.md")))
      == "a_b/c_.md")

# timestamp normalization (churn suppression)
a = "<p>Updated 2026-12-11 22:59</p>hello"
b = "<p>Updated 2026-12-12 01:00</p>hello"
check("timestamp-only diff normalized equal",
      sync._normalize_timestamps(a) == sync._normalize_timestamps(b))
c = '{"generated_at": "2026-12-11T22:59:00", "n": 1}'
d = '{"generated_at": "2026-12-12T01:00:00", "n": 1}'
check("generated_at normalized equal",
      sync._normalize_timestamps(c) == sync._normalize_timestamps(d))
check("real diff survives normalization",
      sync._normalize_timestamps(a) !=
      sync._normalize_timestamps(b.replace("hello", "world")))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
