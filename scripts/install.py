#!/usr/bin/env python3
"""Install and uninstall thunderctl into a user prefix without side effects."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import sys
from pathlib import Path
from typing import Optional

MANIFEST_NAME = ".install-manifest.json"
MANIFEST_APP = "thunderctl"
MANIFEST_VERSION = 1
HELPERS = ("thunder-runtime-helper", "thunder-prefs-helper", "thunder-link-helper")
MANAGED_DIRS = (
    "bin",
    "libexec",
    "libexec/thunderctl",
    "libexec/thunderctl/thunderctl",
)
CLEANUP_DIRS = (
    "libexec/thunderctl/thunderctl",
    "libexec/thunderctl",
    "libexec",
    "bin",
)


class InstallError(RuntimeError):
    """Raised when installation or uninstallation refuses an unsafe state."""


def default_prefix() -> Path:
    return Path.home() / ".local"


def _normalize_path(path: Path) -> Path:
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_not_symlink(path: Path) -> None:
    if path.is_symlink():
        raise InstallError(f"refusing to operate on symlink: {path}")


def _check_dir_chain(prefix: Path, rel_dirs: tuple[str, ...]) -> None:
    _ensure_not_symlink(prefix)
    if prefix.exists() and not prefix.is_dir():
        raise InstallError(f"prefix is not a directory: {prefix}")
    for rel in rel_dirs:
        directory = prefix / rel
        _ensure_not_symlink(directory)
        if directory.exists() and not directory.is_dir():
            raise InstallError(f"expected directory, found non-directory: {directory}")


def _is_managed_relpath(rel_path: str) -> bool:
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        return False
    posix = rel.as_posix()
    return posix == "bin/thunderctl" or (
        rel.parent == Path("libexec/thunderctl") and rel.name in HELPERS
    ) or (
        rel.parent == Path("libexec/thunderctl/thunderctl") and rel.suffix == ".py"
    )


def _load_manifest(manifest_path: Path) -> Optional[dict[str, str]]:
    _ensure_not_symlink(manifest_path)
    if not manifest_path.exists():
        return None
    if not manifest_path.is_file():
        raise InstallError(f"manifest is not a regular file: {manifest_path}")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstallError(f"invalid install manifest {manifest_path}: {exc}") from exc

    if (
        not isinstance(raw, dict)
        or raw.get("app") != MANIFEST_APP
        or raw.get("version") != MANIFEST_VERSION
        or not isinstance(raw.get("files"), dict)
    ):
        raise InstallError(f"unrecognized install manifest format: {manifest_path}")

    files: dict[str, str] = {}
    for rel_path, digest in raw["files"].items():
        if (
            not isinstance(rel_path, str)
            or not isinstance(digest, str)
            or len(digest) != 64
            or not _is_managed_relpath(rel_path)
        ):
            raise InstallError(f"invalid manifest entry in {manifest_path}: {rel_path!r}")
        files[rel_path] = digest
    return files


def _render_launcher(libexec_dir: Path, python_exe: Optional[str] = None) -> bytes:
    py = shlex.quote(python_exe or sys.executable)
    libexec = shlex.quote(str(libexec_dir))
    code = (
        "import runpy, sys; "
        "sys.argv[0] = sys.argv.pop(1); "
        "sys.path.insert(0, sys.argv.pop(1)); "
        'runpy.run_module("thunderctl", run_name="__main__")'
    )
    script = (
        "#!/bin/sh\n"
        f'exec {py} -B -I -c {shlex.quote(code)} "$0" {libexec} "$@"\n'
    )
    return script.encode("utf-8")


def _collect_payload(
    repo: Path, libexec_dir: Path, python_exe: Optional[str] = None
) -> list[tuple[str, bytes, int]]:
    pkg_dir = repo / "thunderctl"
    _ensure_not_symlink(pkg_dir)
    if not pkg_dir.is_dir():
        raise InstallError(f"missing package directory: {pkg_dir}")
    if not (pkg_dir / "__init__.py").is_file() or not (pkg_dir / "__main__.py").is_file():
        raise InstallError(f"incomplete thunderctl package in {pkg_dir}")

    payload: list[tuple[str, bytes, int]] = []
    for entry in sorted(pkg_dir.iterdir(), key=lambda p: p.name):
        if entry.suffix != ".py":
            continue
        _ensure_not_symlink(entry)
        if not entry.is_file():
            raise InstallError(f"expected regular file in package: {entry}")
        rel = f"libexec/thunderctl/thunderctl/{entry.name}"
        payload.append((rel, entry.read_bytes(), 0o644))

    build_dir = repo / ".build"
    _ensure_not_symlink(build_dir)
    for helper_name in HELPERS:
        helper = build_dir / helper_name
        _ensure_not_symlink(helper)
        if not helper.is_file():
            raise InstallError(f"missing built helper (run make build first): {helper}")
        rel = f"libexec/thunderctl/{helper_name}"
        payload.append((rel, helper.read_bytes(), 0o755))

    launcher_bytes = _render_launcher(libexec_dir, python_exe=python_exe)
    payload.append(("bin/thunderctl", launcher_bytes, 0o755))
    return payload


def _write_atomic(target: Path, data: bytes, mode: int) -> None:
    tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    handle = tmp.open("xb")
    try:
        with handle:
            handle.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def install(
    repo: Path, prefix: Path, python_exe: Optional[str] = None
) -> dict[str, object]:
    repo = _normalize_path(repo)
    prefix = _normalize_path(prefix)
    libexec_dir = prefix / "libexec" / "thunderctl"
    manifest_path = libexec_dir / MANIFEST_NAME

    _check_dir_chain(prefix, MANAGED_DIRS)
    existing_manifest = _load_manifest(manifest_path)
    payload = _collect_payload(repo, libexec_dir, python_exe=python_exe)

    for rel_path, _, _ in payload:
        target = prefix / rel_path
        _ensure_not_symlink(target)
        if target.exists():
            if not target.is_file():
                raise InstallError(f"target exists and is not a regular file: {target}")
            if existing_manifest is None or rel_path not in existing_manifest:
                raise InstallError(f"refusing to overwrite non-project file: {target}")
            if _sha256_file(target) != existing_manifest[rel_path]:
                raise InstallError(f"refusing to overwrite modified file: {target}")

    for rel_dir in MANAGED_DIRS:
        (prefix / rel_dir).mkdir(parents=True, exist_ok=True)

    new_files = {rel: _sha256_bytes(data) for rel, data, _ in payload}
    obsolete = []

    if existing_manifest is not None:
        for old_rel, old_hash in existing_manifest.items():
            if old_rel in new_files:
                continue
            old_target = prefix / old_rel
            if (
                old_target.exists()
                and not old_target.is_symlink()
                and old_target.is_file()
                and _sha256_file(old_target) == old_hash
            ):
                obsolete.append(old_target)

    manifest_data = {
        "app": MANIFEST_APP,
        "version": MANIFEST_VERSION,
        "files": dict(sorted(new_files.items())),
    }
    manifest_bytes = (json.dumps(manifest_data, indent=2) + "\n").encode("utf-8")
    # Keep a small in-memory journal for ordinary write/rename failures. This
    # does not provide crash recovery. Never touch the user's state directory.
    changes = [(prefix / rel, data, mode) for rel, data, mode in payload]
    changes.extend((path, None, 0) for path in obsolete)
    changes.append((manifest_path, manifest_bytes, 0o644))
    journal = []
    try:
        for path, data, mode in changes:
            prior = (path.read_bytes(), path.stat().st_mode & 0o777) if path.exists() else None
            if data is None:
                path.unlink()
            else:
                _write_atomic(path, data, mode)
            journal.append((path, prior))
    except OSError as exc:
        failed = False
        for path, prior in reversed(journal):
            try:
                if prior is None:
                    path.unlink(missing_ok=True)
                else:
                    _write_atomic(path, *prior)
            except OSError:
                failed = True
        if failed:
            raise InstallError('rollback incomplete; inspect the prefix before use') from exc
        raise InstallError('install failed; reverted file changes') from exc

    return {
        "ok": True,
        "action": "install",
        "prefix": str(prefix),
        "installed": sorted(new_files.keys()),
    }


def uninstall(prefix: Path) -> dict[str, object]:
    prefix = _normalize_path(prefix)
    _ensure_not_symlink(prefix)
    for rel_dir in MANAGED_DIRS:
        _ensure_not_symlink(prefix / rel_dir)

    manifest_path = prefix / "libexec" / "thunderctl" / MANIFEST_NAME
    manifest = _load_manifest(manifest_path)
    if manifest is None:
        raise InstallError(f"install manifest not found: {manifest_path}")

    removed: list[str] = []
    kept_modified: list[str] = []
    skipped_symlink: list[str] = []
    missing: list[str] = []

    for rel_path, expected_hash in sorted(manifest.items()):
        target = prefix / rel_path
        if target.parent.is_symlink() or target.is_symlink():
            skipped_symlink.append(rel_path)
            continue
        if not target.exists():
            missing.append(rel_path)
            continue
        if not target.is_file():
            kept_modified.append(rel_path)
            continue
        if _sha256_file(target) == expected_hash:
            target.unlink()
            removed.append(rel_path)
        else:
            kept_modified.append(rel_path)

    if not kept_modified and not skipped_symlink:
        manifest_path.unlink(missing_ok=True)

    for rel_dir in CLEANUP_DIRS:
        directory = prefix / rel_dir
        if directory.exists() and not directory.is_symlink() and directory.is_dir():
            try:
                directory.rmdir()
            except OSError:
                pass

    return {
        "ok": True,
        "action": "uninstall",
        "prefix": str(prefix),
        "removed": removed,
        "kept_modified": kept_modified,
        "skipped_symlink": skipped_symlink,
        "missing": missing,
    }


def main(argv: Optional[list[str]] = None) -> int:
    default_repo = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description="Install or uninstall thunderctl.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    install_parser = subparsers.add_parser("install", help="Install into prefix")
    install_parser.add_argument("--prefix", type=Path, default=default_prefix())
    install_parser.add_argument("--repo", type=Path, default=default_repo)

    uninstall_parser = subparsers.add_parser("uninstall", help="Uninstall from prefix")
    uninstall_parser.add_argument("--prefix", type=Path, default=default_prefix())

    args = parser.parse_args(argv)
    try:
        if args.command == "install":
            result = install(args.repo, args.prefix)
        else:
            result = uninstall(args.prefix)
    except InstallError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
