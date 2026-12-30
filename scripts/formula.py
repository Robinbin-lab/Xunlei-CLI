"""Emit a local Homebrew formula for a checksum-pinned source archive."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path
from typing import Optional

VERSION_PATTERN = re.compile(r"""__version__\s*=\s*["']([0-9a-z.]+)["']""")
SAFE_VERSION_PATTERN = re.compile(r"^[0-9a-z.]+$")


class FormulaError(RuntimeError):
    """Raised when a local formula cannot be safely emitted."""


def source_version(repo: Optional[Path] = None) -> str:
    root = Path(__file__).resolve().parents[1] if repo is None else Path(repo)
    source = root / "thunderctl" / "__init__.py"
    match = VERSION_PATTERN.search(source.read_text(encoding="utf-8"))
    if match is None:
        raise FormulaError("could not find __version__ in thunderctl/__init__.py")
    return match.group(1)


def _is_private_path(path: Path) -> bool:
    try:
        home = Path.home().resolve()
    except RuntimeError:
        home = None
    if home is not None and home != Path("/") and (path == home or path.is_relative_to(home)):
        return True
    parts = path.parts
    return len(parts) >= 2 and parts[0] == "/" and parts[1] in ("Users", "home")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def render_formula(archive: Path, version: Optional[str] = None) -> str:
    try:
        resolved = archive.resolve(strict=True)
    except FileNotFoundError as exc:
        raise FormulaError(f"archive not found: {archive.name}") from exc
    except OSError as exc:
        raise FormulaError(f"cannot access archive: {archive.name}") from exc
    if _is_private_path(resolved):
        raise FormulaError(
            "refusing to emit a local formula URL under a user home directory; "
            "stage the archive outside home (for example, under /tmp)"
        )
    if not resolved.is_file():
        raise FormulaError(f"archive is not a regular file: {resolved.name}")

    resolved_version = source_version() if version is None else version
    if not SAFE_VERSION_PATTERN.fullmatch(resolved_version):
        raise FormulaError(f"invalid version string: {resolved_version!r}")

    try:
        digest = _sha256_file(resolved)
    except OSError as exc:
        raise FormulaError(f"cannot read archive: {resolved.name}") from exc
    # Homebrew sorts 0.1.0.dev0 above 0.1.0b1. Keep the new epoch for later releases.
    scheme = '' if resolved_version == '0.1.0.dev0' else '\n  version_scheme 1'
    return f'''class Thunderctl < Formula
  desc "Unofficial local CLI and HTTP controller for Thunder on macOS"
  homepage "https://github.com/Robinbin-lab/Xunlei-CLI"
  url "{resolved.as_uri()}"
  version "{resolved_version}"{scheme}
  sha256 "{digest}"

  depends_on :macos
  depends_on :xcode => :build if !MacOS::CLT.installed?

  def install
    python = "/usr/bin/python3"
    system python, "-c", "import sys; sys.exit(sys.version_info < (3, 9))"
    system "make", "install", "PREFIX=#{{prefix}}", "PYTHON=#{{python}}"
    (pkgshare/"skills").install "skills/thunderctl"
  end

  test do
    assert_equal "thunderctl {resolved_version}", shell_output("#{{bin}}/thunderctl --version").strip
    assert_match "doctor", shell_output("#{{bin}}/thunderctl --help")
    demo = shell_output("#{{bin}}/thunderctl --text demo")
    assert_match "simulation: yes", demo
    assert_match "queued", demo
    assert_match "confirmed", demo
    assert_path_exists pkgshare/"skills/thunderctl/SKILL.md"
  end
end'''


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args(argv)
    try:
        print(render_formula(args.archive))
    except FormulaError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
