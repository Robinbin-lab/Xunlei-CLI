"""Tests for scripts/install.py using temporary synthetic directories only."""

from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install.py"


def _load_installer():
    spec = importlib.util.spec_from_file_location("thunderctl_installer", INSTALL_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = _load_installer()


def _make_synthetic_repo(root: Path) -> Path:
    pkg = root / "thunderctl"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('__version__ = "0.1.0.dev0"\n', encoding="utf-8")
    (pkg / "cli.py").write_text(
        "import sys\n"
        "from pathlib import Path\n\n"
        "def main() -> int:\n"
        '    print(f"OK:{Path(__file__).resolve()}:{sys.argv!r}")\n'
        "    return 0\n",
        encoding="utf-8",
    )
    (pkg / "__main__.py").write_text(
        "from thunderctl.cli import main\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )
    (pkg / "ignored.txt").write_text("do not install\n", encoding="utf-8")
    pycache = pkg / "__pycache__"
    pycache.mkdir()
    (pycache / "cli.cpython-39.pyc").write_bytes(b"pyc")

    build = root / ".build"
    build.mkdir()
    for name in ("thunder-runtime-helper", "thunder-prefs-helper", "thunder-link-helper"):
        helper = build / name
        helper.write_text(f"#!/bin/sh\necho {name}\n", encoding="utf-8")
        os.chmod(helper, 0o755)

    native = root / "native"
    native.mkdir()
    (native / "runtime-helper.m").write_text("// native source\n", encoding="utf-8")
    (root / "README.md").write_text("repo readme\n", encoding="utf-8")
    return root


class InstallTests(unittest.TestCase):
    def test_default_prefix_uses_home_local(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "fake-home"
            with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
                self.assertEqual(installer.default_prefix(), fake_home / ".local")

    def test_install_whitelist_and_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"

            result = installer.install(repo, prefix)
            self.assertTrue(result["ok"])

            libexec = prefix / "libexec" / "thunderctl"
            pkg_dst = libexec / "thunderctl"
            self.assertEqual(
                sorted(p.name for p in pkg_dst.iterdir()),
                ["__init__.py", "__main__.py", "cli.py"],
            )
            self.assertEqual(
                sorted(p.name for p in libexec.iterdir()),
                [
                    ".install-manifest.json",
                    "thunder-link-helper",
                    "thunder-prefs-helper",
                    "thunder-runtime-helper",
                    "thunderctl",
                ],
            )
            self.assertFalse((libexec / "README.md").exists())
            self.assertFalse((libexec / "native").exists())
            self.assertFalse((pkg_dst / "ignored.txt").exists())
            self.assertFalse((pkg_dst / "__pycache__").exists())

            self.assertEqual(stat.S_IMODE((pkg_dst / "cli.py").stat().st_mode), 0o644)
            self.assertEqual(
                stat.S_IMODE((libexec / "thunder-runtime-helper").stat().st_mode), 0o755
            )
            self.assertEqual(
                stat.S_IMODE((libexec / "thunder-prefs-helper").stat().st_mode), 0o755
            )
            self.assertEqual(
                stat.S_IMODE((prefix / "bin" / "thunderctl").stat().st_mode), 0o755
            )

    def test_launcher_isolated_from_any_cwd_and_blocks_hijack(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            launcher = prefix / "bin" / "thunderctl"
            self.assertIn(" -I ", launcher.read_text(encoding="utf-8"))

            evil_cwd = base / "evil_cwd"
            evil_cwd.mkdir()
            (evil_cwd / "thunderctl.py").write_text(
                'raise RuntimeError("HIJACKED_FILE")\n', encoding="utf-8"
            )
            (evil_cwd / "thunderctl").mkdir()
            (evil_cwd / "thunderctl" / "__init__.py").write_text(
                'raise RuntimeError("HIJACKED_PKG")\n', encoding="utf-8"
            )

            env = dict(os.environ)
            env["PYTHONPATH"] = str(evil_cwd)

            proc = subprocess.run(
                [str(launcher), "--flag", "arg with spaces"],
                cwd=evil_cwd,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            expected_cli = (
                prefix / "libexec" / "thunderctl" / "thunderctl" / "cli.py"
            ).resolve()
            self.assertIn(f"OK:{expected_cli}:", proc.stdout)
            self.assertIn("'--flag', 'arg with spaces'", proc.stdout)

            proc_no_args = subprocess.run(
                [str(launcher)],
                cwd=evil_cwd,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_no_args.returncode, 0, msg=proc_no_args.stderr)
            self.assertFalse(
                (prefix / "libexec" / "thunderctl" / "thunderctl" / "__pycache__").exists()
            )

    def test_refuses_to_overwrite_non_project_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            (prefix / "bin").mkdir(parents=True)
            foreign = prefix / "bin" / "thunderctl"
            foreign.write_text("foreign binary\n", encoding="utf-8")

            with self.assertRaises(installer.InstallError):
                installer.install(repo, prefix)

            self.assertEqual(foreign.read_text(encoding="utf-8"), "foreign binary\n")
            self.assertFalse((prefix / "libexec").exists())

    def test_refuses_to_overwrite_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            (prefix / "bin").mkdir(parents=True)
            outside = base / "outside.txt"
            outside.write_text("untouched\n", encoding="utf-8")
            link = prefix / "bin" / "thunderctl"
            link.symlink_to(outside)

            with self.assertRaises(installer.InstallError):
                installer.install(repo, prefix)

            self.assertTrue(link.is_symlink())
            self.assertEqual(outside.read_text(encoding="utf-8"), "untouched\n")

            link.unlink()
            (prefix / "libexec").mkdir(parents=True)
            outside_dir = base / "outside_dir"
            outside_dir.mkdir()
            (prefix / "libexec" / "thunderctl").symlink_to(outside_dir)

            with self.assertRaises(installer.InstallError):
                installer.install(repo, prefix)
            self.assertEqual(list(outside_dir.iterdir()), [])

    def test_reinstall_updates_unmodified_and_refuses_modified(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            (repo / "thunderctl" / "cli.py").write_text(
                'def main() -> int:\n    print("UPDATED")\n    return 0\n',
                encoding="utf-8",
            )
            installer.install(repo, prefix)
            installed_cli = prefix / "libexec" / "thunderctl" / "thunderctl" / "cli.py"
            self.assertIn("UPDATED", installed_cli.read_text(encoding="utf-8"))

            installed_cli.write_text("# user customized\n", encoding="utf-8")
            with self.assertRaises(installer.InstallError):
                installer.install(repo, prefix)
            self.assertEqual(
                installed_cli.read_text(encoding="utf-8"), "# user customized\n"
            )

    def test_upgrade_io_error_restores_previous_install(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / 'repo')
            prefix = base / 'prefix'
            installer.install(repo, prefix)
            def snapshot():
                return {p: (p.read_bytes(), p.stat().st_mode) for p in prefix.rglob('*') if p.is_file()}
            before = snapshot()
            (repo / 'thunderctl/cli.py').write_text('# replacement')
            (repo / 'thunderctl/new.py').write_text('# new')
            write = installer._write_atomic
            def fail_manifest(path, data, mode):
                if path.name == installer.MANIFEST_NAME:
                    raise OSError('simulated failure')
                write(path, data, mode)
            with patch.object(installer, '_write_atomic', fail_manifest):
                with self.assertRaisesRegex(installer.InstallError, 'reverted'):
                    installer.install(repo, prefix)
            self.assertEqual(snapshot(), before)

    def test_uninstall_removes_verified_and_preserves_other_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            other_bin = prefix / "bin" / "other-tool"
            other_bin.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            user_cfg = prefix / "etc" / "user.json"
            user_cfg.parent.mkdir(parents=True)
            user_cfg.write_text('{"keep": true}\n', encoding="utf-8")
            extra_libexec = prefix / "libexec" / "thunderctl" / "user-note.txt"
            extra_libexec.write_text("keep me\n", encoding="utf-8")

            result = installer.uninstall(prefix)
            self.assertTrue(result["ok"])
            self.assertEqual(result["kept_modified"], [])
            self.assertFalse((prefix / "bin" / "thunderctl").exists())
            self.assertFalse(
                (prefix / "libexec" / "thunderctl" / "thunder-runtime-helper").exists()
            )
            self.assertFalse(
                (prefix / "libexec" / "thunderctl" / "thunder-prefs-helper").exists()
            )
            self.assertFalse(
                (prefix / "libexec" / "thunderctl" / "thunderctl").exists()
            )
            self.assertFalse(
                (prefix / "libexec" / "thunderctl" / ".install-manifest.json").exists()
            )

            self.assertEqual(other_bin.read_text(encoding="utf-8"), "#!/bin/sh\necho ok\n")
            self.assertEqual(user_cfg.read_text(encoding="utf-8"), '{"keep": true}\n')
            self.assertEqual(extra_libexec.read_text(encoding="utf-8"), "keep me\n")

    def test_uninstall_preserves_modified_installed_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            installed_cli = prefix / "libexec" / "thunderctl" / "thunderctl" / "cli.py"
            installed_cli.write_text("# local edit\n", encoding="utf-8")

            result = installer.uninstall(prefix)
            self.assertEqual(
                result["kept_modified"], ["libexec/thunderctl/thunderctl/cli.py"]
            )
            self.assertTrue(installed_cli.exists())
            self.assertEqual(installed_cli.read_text(encoding="utf-8"), "# local edit\n")
            self.assertFalse((prefix / "bin" / "thunderctl").exists())
            self.assertFalse(
                (prefix / "libexec" / "thunderctl" / "thunder-runtime-helper").exists()
            )

    def test_uninstall_refuses_without_manifest_and_skips_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            prefix = base / "prefix"
            (prefix / "bin").mkdir(parents=True)
            foreign = prefix / "bin" / "thunderctl"
            foreign.write_text("keep\n", encoding="utf-8")

            with self.assertRaises(installer.InstallError):
                installer.uninstall(prefix)
            self.assertEqual(foreign.read_text(encoding="utf-8"), "keep\n")

            foreign.unlink()
            repo = _make_synthetic_repo(base / "repo")
            installer.install(repo, prefix)
            outside = base / "outside.txt"
            outside.write_text("stay\n", encoding="utf-8")
            launcher = prefix / "bin" / "thunderctl"
            launcher.unlink()
            launcher.symlink_to(outside)

            result = installer.uninstall(prefix)
            self.assertEqual(result["skipped_symlink"], ["bin/thunderctl"])
            self.assertTrue(launcher.is_symlink())
            self.assertEqual(outside.read_text(encoding="utf-8"), "stay\n")

    def test_cli_entrypoint_install_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"

            proc_install = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(INSTALL_SCRIPT),
                    "install",
                    "--repo",
                    str(repo),
                    "--prefix",
                    str(prefix),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_install.returncode, 0, msg=proc_install.stderr)
            self.assertTrue(json.loads(proc_install.stdout)["ok"])

            proc_uninstall = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(INSTALL_SCRIPT),
                    "uninstall",
                    "--prefix",
                    str(prefix),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_uninstall.returncode, 0, msg=proc_uninstall.stderr)
            self.assertTrue(json.loads(proc_uninstall.stdout)["ok"])
            self.assertFalse((prefix / "bin").exists())
            self.assertFalse((prefix / "libexec").exists())


if __name__ == "__main__":
    unittest.main()
