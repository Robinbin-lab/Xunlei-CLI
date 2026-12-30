#!/usr/bin/env python3
"""Install and uninstall thunderctl into a user prefix without side effects."""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import plistlib
import secrets
import shlex
import stat
import sys
from pathlib import Path
from typing import Optional

MANIFEST_NAME = ".install-manifest.json"
MANIFEST_APP = "thunderctl"
MANIFEST_VERSION = 1
HEX_CHARS = frozenset("0123456789abcdef")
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


def _is_sha256_hex(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in HEX_CHARS for ch in value)


def _ensure_not_symlink(path: Path) -> None:
    if path.is_symlink():
        raise InstallError(f"refusing to operate on symlink: {path}")


def _read_regular_file(path: Path) -> tuple[bytes, int]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if path.is_symlink():
            raise InstallError(f"refusing to operate on symlink: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InstallError(f"target exists and is not a regular file: {path}")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks), stat.S_IMODE(st.st_mode)
    finally:
        os.close(fd)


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
    if rel_path != posix:
        return False
    return posix == "bin/thunderctl" or (
        rel.parent == Path("libexec/thunderctl") and rel.name in HELPERS
    ) or (
        rel.parent == Path("libexec/thunderctl/thunderctl")
        and rel.suffix == ".py"
        and not rel.name.startswith(".")
    )


def _load_manifest_with_digest(
    manifest_path: Path,
) -> tuple[Optional[dict[str, str]], Optional[str]]:
    try:
        raw_bytes, _ = _read_regular_file(manifest_path)
    except FileNotFoundError:
        return None, None
    except InstallError as exc:
        if manifest_path.is_symlink():
            raise
        raise InstallError(f"manifest is not a regular file: {manifest_path}") from exc

    try:
        raw = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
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
            or not _is_sha256_hex(digest)
            or not _is_managed_relpath(rel_path)
        ):
            raise InstallError(f"invalid manifest entry in {manifest_path}: {rel_path!r}")
        files[rel_path] = digest
    return files, _sha256_bytes(raw_bytes)


def _load_manifest(manifest_path: Path) -> Optional[dict[str, str]]:
    files, _ = _load_manifest_with_digest(manifest_path)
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
        if entry.suffix != ".py" or entry.name.startswith("."):
            continue
        data, _ = _read_regular_file(entry)
        rel = f"libexec/thunderctl/thunderctl/{entry.name}"
        payload.append((rel, data, 0o644))

    build_dir = repo / ".build"
    _ensure_not_symlink(build_dir)
    for helper_name in HELPERS:
        helper = build_dir / helper_name
        try:
            data, _ = _read_regular_file(helper)
        except FileNotFoundError as exc:
            raise InstallError(
                f"missing built helper (run make build first): {helper}"
            ) from exc
        rel = f"libexec/thunderctl/{helper_name}"
        payload.append((rel, data, 0o755))

    launcher_bytes = _render_launcher(libexec_dir, python_exe=python_exe)
    payload.append(("bin/thunderctl", launcher_bytes, 0o755))
    return payload


def _write_atomic(target: Path, data: bytes, mode: int) -> None:
    tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), mode)
        if not hasattr(os, "fchmod"):
            os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def _maintenance(prefix: Path):
    """Match the shared installation lock held by all servers, even custom states."""
    _check_dir_chain(prefix, MANAGED_DIRS)
    base = prefix / 'libexec/thunderctl'
    if not base.exists():
        yield
        return
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise InstallError('installation busy; stop all servers using this prefix first') from exc
        yield
    finally:
        os.close(fd)


def verify(prefix: Path) -> dict[str, object]:
    """Check the installed files against their local inventory, not publisher identity."""
    prefix = _normalize_path(prefix)
    _check_dir_chain(prefix, MANAGED_DIRS)
    base = prefix / 'libexec/thunderctl'
    files = _load_manifest(base / MANIFEST_NAME)
    required = {'bin/thunderctl', *(f'libexec/thunderctl/{name}' for name in HELPERS),
                *(f'libexec/thunderctl/thunderctl/{mod}.py' for mod in ('__init__', '__main__', 'cli'))}
    if not files or not required.issubset(files):
        raise InstallError('missing or incomplete installation')
    for rel, expected in files.items():
        try:
            data, mode = _read_regular_file(prefix / rel)
        except OSError as exc:
            raise InstallError('missing installed file') from exc
        if _sha256_bytes(data) != expected or mode != (0o644 if rel.endswith('.py') else 0o755):
            raise InstallError('installed file content or permissions differ')
    return {'ok': True, 'action': 'verify', 'checked': len(files)}


def install(repo: Path, prefix: Path, python_exe: Optional[str] = None) -> dict[str, object]:
    with _maintenance(_normalize_path(prefix)):
        return _install(repo, prefix, python_exe)


def _install(
    repo: Path, prefix: Path, python_exe: Optional[str] = None
) -> dict[str, object]:
    repo = _normalize_path(repo)
    prefix = _normalize_path(prefix)
    libexec_dir = prefix / "libexec" / "thunderctl"
    manifest_path = libexec_dir / MANIFEST_NAME

    _check_dir_chain(prefix, MANAGED_DIRS)
    existing_manifest, prior_manifest_hash = _load_manifest_with_digest(manifest_path)
    payload = _collect_payload(repo, libexec_dir, python_exe=python_exe)

    for rel_path, _, _ in payload:
        target = prefix / rel_path
        try:
            existing_bytes, _ = _read_regular_file(target)
        except FileNotFoundError:
            continue
        if existing_manifest is None or rel_path not in existing_manifest:
            raise InstallError(f"refusing to overwrite non-project file: {target}")
        if _sha256_bytes(existing_bytes) != existing_manifest[rel_path]:
            raise InstallError(f"refusing to overwrite modified file: {target}")

    new_files = {rel: _sha256_bytes(data) for rel, data, _ in payload}
    obsolete: list[tuple[str, Path, str]] = []
    kept_modified: list[str] = []
    skipped_symlink: list[str] = []

    if existing_manifest is not None:
        for old_rel, old_hash in sorted(existing_manifest.items()):
            if old_rel in new_files:
                continue
            old_target = prefix / old_rel
            if old_target.parent.is_symlink() or old_target.is_symlink():
                skipped_symlink.append(old_rel)
                continue
            try:
                old_bytes, _ = _read_regular_file(old_target)
            except FileNotFoundError:
                continue
            except InstallError:
                if old_target.is_symlink():
                    skipped_symlink.append(old_rel)
                else:
                    kept_modified.append(old_rel)
                continue
            if _sha256_bytes(old_bytes) == old_hash:
                obsolete.append((old_rel, old_target, old_hash))
            else:
                kept_modified.append(old_rel)

    created_dirs: list[Path] = []
    for rel_dir in MANAGED_DIRS:
        directory = prefix / rel_dir
        if not directory.exists():
            created_dirs.append(directory)
        directory.mkdir(parents=True, exist_ok=True)

    manifest_data = {
        "app": MANIFEST_APP,
        "version": MANIFEST_VERSION,
        "files": dict(sorted(new_files.items())),
    }
    manifest_bytes = (json.dumps(manifest_data, indent=2) + "\n").encode("utf-8")
    # Keep a small in-memory journal for ordinary write/rename failures. This
    # does not provide crash recovery. Never touch the user's state directory.
    changes: list[tuple[Path, Optional[bytes], int, Optional[str]]] = [
        (
            prefix / rel,
            data,
            mode,
            existing_manifest.get(rel) if existing_manifest is not None else None,
        )
        for rel, data, mode in payload
    ]
    changes.extend((path, None, 0, old_hash) for _, path, old_hash in obsolete)
    changes.append((manifest_path, manifest_bytes, 0o644, prior_manifest_hash))
    journal: list[tuple[Path, Optional[tuple[bytes, int]]]] = []
    removed_obsolete: list[str] = []
    try:
        for path, data, mode, expected_hash in changes:
            try:
                prior_bytes, prior_mode = _read_regular_file(path)
            except FileNotFoundError:
                prior = None
                if data is None:
                    continue
            else:
                if expected_hash is None:
                    raise InstallError(f"refusing to overwrite non-project file: {path}")
                if _sha256_bytes(prior_bytes) != expected_hash:
                    raise InstallError(f"refusing to overwrite modified file: {path}")
                prior = (prior_bytes, prior_mode)

            if data is None:
                path.unlink()
                removed_obsolete.append(path.relative_to(prefix).as_posix())
            else:
                _write_atomic(path, data, mode)
            journal.append((path, prior))
    except (OSError, InstallError) as exc:
        failed = False
        for path, prior in reversed(journal):
            try:
                if prior is None:
                    path.unlink(missing_ok=True)
                else:
                    _write_atomic(path, *prior)
            except OSError:
                failed = True
        for directory in reversed(created_dirs):
            try:
                directory.rmdir()
            except OSError:
                pass
        if failed:
            raise InstallError("rollback incomplete; inspect the prefix before use") from exc
        if isinstance(exc, InstallError):
            raise InstallError(f"{exc}; reverted file changes") from exc
        raise InstallError("install failed; reverted file changes") from exc

    return {
        "ok": True,
        "action": "install",
        "prefix": str(prefix),
        "installed": sorted(new_files.keys()),
        "removed": sorted(removed_obsolete),
        "kept_modified": sorted(kept_modified),
        "skipped_symlink": sorted(skipped_symlink),
    }


def uninstall(prefix: Path) -> dict[str, object]:
    prefix = _normalize_path(prefix)
    with _maintenance(prefix):
        login = Path.home() / 'Library/LaunchAgents/local.thunderctl.public.plist'
        if os.path.lexists(login):
            try:
                payload = plistlib.loads(_read_regular_file(login)[0])
                launcher = payload['ProgramArguments'][0]
                if not isinstance(launcher, str):
                    raise ValueError
            except (KeyError, IndexError, OSError, TypeError, ValueError, plistlib.InvalidFileException) as exc:
                raise InstallError('review conflicting login item before uninstall') from exc
            if Path(launcher).resolve() == (prefix / 'bin/thunderctl').resolve():
                raise InstallError('run thunderctl service uninstall before removing this installation')
        return _uninstall(prefix)


def _uninstall(prefix: Path) -> dict[str, object]:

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
        try:
            data, _ = _read_regular_file(target)
        except FileNotFoundError:
            missing.append(rel_path)
            continue
        except InstallError:
            if target.is_symlink():
                skipped_symlink.append(rel_path)
            else:
                kept_modified.append(rel_path)
            continue
        if _sha256_bytes(data) == expected_hash:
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
    verify_parser = subparsers.add_parser('verify', help='Verify the installed manifest and file modes')
    verify_parser.add_argument('--prefix', type=Path, default=default_prefix())

    args = parser.parse_args(argv)
    try:
        if args.command == "install":
            result = install(args.repo, args.prefix)
        elif args.command == 'verify':
            result = verify(args.prefix)
        else:
            result = uninstall(args.prefix)
    except (InstallError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc) if isinstance(exc, InstallError) else 'prefix access failed'}), file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
