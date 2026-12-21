"""Emit a local Homebrew formula for a checksum-pinned source archive."""
import argparse
import hashlib
from pathlib import Path
import re


def source_version():
    source = Path(__file__).resolve().parents[1] / 'thunderctl/__init__.py'
    return re.search(r'''__version__\s*=\s*["']([0-9a-z.]+)["']''', source.read_text()).group(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    version = source_version()
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    print(f'''class Thunderctl < Formula
  desc "Unofficial local CLI and HTTP controller for Thunder on macOS"
  homepage "https://github.com/Robinbin-lab/Xunlei-CLI"
  url "{archive.as_uri()}"
  version "{version}"
  sha256 "{digest}"

  depends_on :macos
  depends_on "python@3.13"

  def install
    python = Formula["python@3.13"].opt_bin/"python3.13"
    system "make", "install", "PREFIX=#{{prefix}}", "PYTHON=#{{python}}"
    (pkgshare/"skills").install "skills/thunderctl"
  end

  test do
    assert_equal "thunderctl {version}", shell_output("#{{bin}}/thunderctl --version").strip
    assert_match "doctor", shell_output("#{{bin}}/thunderctl --help")
    assert_path_exists pkgshare/"skills/thunderctl/SKILL.md"
  end
end''')


if __name__ == '__main__':
    main()
