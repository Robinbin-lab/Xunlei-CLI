#!/usr/bin/env python3
"""Verify tracked files in the public repository contain no secrets, binaries, or local artifacts."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path

FORBIDDEN_DIR_PARTS = {
    ".build",
    "build",
    "dist",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "node_modules",
}

FORBIDDEN_EXTENSIONS = {
    ".o",
    ".a",
    ".so",
    ".dylib",
    ".dll",
    ".exe",
    ".pyc",
    ".pyo",
    ".pyd",
    ".whl",
    ".egg",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".sqlite-wal",
    ".sqlite-shm",
    ".db-wal",
    ".db-shm",
    ".torrent",
    ".mp4",
    ".mkv",
    ".avi",
    ".mov",
    ".wmv",
    ".flv",
    ".ts",
    ".m4v",
    ".webm",
    ".iso",
    ".zip",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".7z",
    ".rar",
    ".dmg",
    ".pkg",
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
}

FORBIDDEN_FILENAMES = {
    ".DS_Store",
    ".env",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "config.json",
}

# Patterns are split across adjacent literals so this script does not match itself.
CONTENT_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN " + r"(?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_" + r"[A-Za-z0-9]{20,}\b")),
    ("token", re.compile(r"\bgithub_pat_" + r"[A-Za-z0-9_]{20,}\b")),
    ("token", re.compile(r"\bAKIA" + r"[0-9A-Z]{16}\b")),
    ("token", re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?" + r"[A-Za-z0-9_-]{24,}\b")),
    ("token", re.compile(r"\bxox[baprs]-" + r"[A-Za-z0-9-]{10,}\b")),
    ("token", re.compile(r"\bAIza" + r"[0-9A-Za-z_-]{35}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\." + r"eyJ[A-Za-z0-9_-]{10,}\." + r"[A-Za-z0-9_-]{10,}\b")),
    ("magnet link", re.compile(r"magnet:\?" + r"xt=urn:", re.IGNORECASE)),
    ("ed2k link", re.compile(r"ed2k://" + r"\|file\|", re.IGNORECASE)),
    ("thunder link", re.compile(r"thunder://" + r"[A-Za-z0-9+/=]{8,}", re.IGNORECASE)),
    ("ftp link", re.compile(r"ftp://" + r"[^\s\"'<>]+", re.IGNORECASE)),
    ("download link", re.compile(r"https?://[^\s\"'<>]+\." + r"(?:torrent|mp4|mkv|avi|mov|wmv|zip|rar|7z|iso)\b", re.IGNORECASE)),
    ("machine user or volume path", re.compile(r"(?<![A-Za-z0-9_])/" + r"(?:Users|Volumes|home)/[A-Za-z0-9._-]+")),
    ("windows user path", re.compile(r"[A-Za-z]:\\" + r"Users\\", re.IGNORECASE)),
)


def list_tracked_files(repo_root: Path) -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=repo_root,
        capture_output=True,
        check=True,
    )
    return [Path(p.decode("utf-8")) for p in result.stdout.split(b"\x00") if p]


def check_path(rel_path: Path) -> list[str]:
    issues: list[str] = []
    posix = rel_path.as_posix()
    parts = rel_path.parts[:-1]
    name = rel_path.name

    if any(part in FORBIDDEN_DIR_PARTS or part.endswith((".egg-info", ".dSYM")) for part in parts):
        issues.append(f"{posix}: forbidden build or artifact directory in path")
    if name in FORBIDDEN_FILENAMES or name.startswith("._") or (name.startswith(".env.") and name != ".env.example"):
        issues.append(f"{posix}: forbidden filename")
    if rel_path.suffix.lower() in FORBIDDEN_EXTENSIONS:
        issues.append(f"{posix}: forbidden file extension")

    for label, pattern in CONTENT_RULES:
        if pattern.search(posix):
            issues.append(f"{posix}: forbidden {label} in path")

    return issues


def check_file(repo_root: Path, rel_path: Path) -> list[str]:
    issues = check_path(rel_path)
    full_path = repo_root / rel_path
    posix = rel_path.as_posix()

    try:
        st = os.lstat(full_path)
    except OSError as exc:
        issues.append(f"{posix}: cannot stat tracked path ({exc.strerror or exc})")
        return issues

    if stat.S_ISLNK(st.st_mode):
        issues.append(f"{posix}: symbolic link is not allowed")
        return issues
    if not stat.S_ISREG(st.st_mode):
        issues.append(f"{posix}: non-regular file is not allowed")
        return issues

    raw = full_path.read_bytes()
    if b"\x00" in raw:
        issues.append(f"{posix}: binary content (NUL byte) is not allowed")
        return issues

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        issues.append(f"{posix}: non-UTF-8 or binary content is not allowed")
        return issues

    for line_no, line in enumerate(text.splitlines(), start=1):
        for label, pattern in CONTENT_RULES:
            if pattern.search(line):
                issues.append(f"{posix}:{line_no}: forbidden {label}")

    return issues


def main() -> int:
    repo_root = Path.cwd()
    try:
        tracked = list_tracked_files(repo_root)
    except (subprocess.CalledProcessError, UnicodeDecodeError) as exc:
        print(f"check_public: failed to list tracked files ({exc})", file=sys.stderr)
        return 1

    violations: list[str] = []
    for rel_path in tracked:
        violations.extend(check_file(repo_root, rel_path))

    if violations:
        for item in violations:
            print(item, file=sys.stderr)
        print(f"check_public: FAILED ({len(violations)} issue(s))", file=sys.stderr)
        return 1

    print(f"check_public: OK ({len(tracked)} tracked file(s))")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
