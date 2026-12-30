"""Tests for scripts/install.py and scripts/formula.py using synthetic temp dirs only."""

from __future__ import annotations

import hashlib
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
FORMULA_SCRIPT = REPO_ROOT / "scripts" / "formula.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = _load_module("thunderctl_installer", INSTALL_SCRIPT)
formula = _load_module("thunderctl_formula", FORMULA_SCRIPT)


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
                stat.S_IMODE((libexec / "thunder-link-helper").stat().st_mode), 0o755
            )
            self.assertEqual(
                stat.S_IMODE((prefix / "bin" / "thunderctl").stat().st_mode), 0o755
            )

            manifest = json.loads(
                (libexec / installer.MANIFEST_NAME).read_text(encoding="utf-8")
            )
            self.assertEqual(sorted(manifest["files"].keys()), result["installed"])
            for rel_path, expected_digest in manifest["files"].items():
                actual_digest = hashlib.sha256((prefix / rel_path).read_bytes()).hexdigest()
                self.assertEqual(actual_digest, expected_digest)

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

    def test_installed_cli_usability_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            (repo / "thunderctl" / "cli.py").write_text(
                "import sys\n"
                "from thunderctl import __version__\n\n"
                "def main() -> int:\n"
                "    args = sys.argv[1:]\n"
                '    if args == ["--version"]:\n'
                '        print(f"thunderctl {__version__}")\n'
                "        return 0\n"
                '    if args == ["--help"]:\n'
                '        print("usage: thunderctl [doctor|demo]")\n'
                "        return 0\n"
                '    if args == ["--text", "demo"]:\n'
                '        print("simulation: yes\\nqueued -> confirmed")\n'
                "        return 0\n"
                '    if args == ["--argv0"]:\n'
                "        print(sys.argv[0])\n"
                "        return 0\n"
                "    return 2\n",
                encoding="utf-8",
            )
            prefix = base / "prefix"
            installer.install(repo, prefix, python_exe=sys.executable)
            launcher = prefix / "bin" / "thunderctl"
            workdir = base / "outside"
            workdir.mkdir()

            ver = subprocess.run(
                [str(launcher), "--version"],
                cwd=workdir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ver.returncode, 0, msg=ver.stderr)
            self.assertEqual(ver.stdout.strip(), "thunderctl 0.1.0.dev0")

            demo = subprocess.run(
                [str(launcher), "--text", "demo"],
                cwd=workdir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(demo.returncode, 0, msg=demo.stderr)
            self.assertIn("simulation: yes", demo.stdout)
            self.assertIn("queued", demo.stdout)
            self.assertIn("confirmed", demo.stdout)

            argv0 = subprocess.run(
                [str(launcher), "--argv0"],
                cwd=workdir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(argv0.returncode, 0, msg=argv0.stderr)
            self.assertEqual(argv0.stdout.strip(), str(launcher))

            bad = subprocess.run(
                [str(launcher), "--unknown"],
                cwd=workdir,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad.returncode, 2)

    def test_upgrade_updates_verified_and_handles_obsolete_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            (repo / "thunderctl" / "obsolete_clean.py").write_text("# v1 clean\n", encoding="utf-8")
            (repo / "thunderctl" / "obsolete_dirty.py").write_text("# v1 dirty\n", encoding="utf-8")
            (repo / "thunderctl" / "obsolete_link.py").write_text("# v1 link\n", encoding="utf-8")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            pkg_dst = prefix / "libexec" / "thunderctl" / "thunderctl"
            (pkg_dst / "obsolete_dirty.py").write_text("# local change\n", encoding="utf-8")
            outside = base / "outside.txt"
            outside.write_text("keep outside\n", encoding="utf-8")
            (pkg_dst / "obsolete_link.py").unlink()
            (pkg_dst / "obsolete_link.py").symlink_to(outside)

            (repo / "thunderctl" / "obsolete_clean.py").unlink()
            (repo / "thunderctl" / "obsolete_dirty.py").unlink()
            (repo / "thunderctl" / "obsolete_link.py").unlink()
            (repo / "thunderctl" / "added.py").write_text("VALUE = 2\n", encoding="utf-8")
            (repo / "thunderctl" / "cli.py").write_text(
                "from thunderctl.added import VALUE\n"
                'def main() -> int:\n    print(f"V{VALUE}")\n    return 0\n',
                encoding="utf-8",
            )

            result = installer.install(repo, prefix)
            self.assertTrue(result["ok"])
            self.assertEqual(
                result["removed"],
                ["libexec/thunderctl/thunderctl/obsolete_clean.py"],
            )
            self.assertEqual(
                result["kept_modified"],
                ["libexec/thunderctl/thunderctl/obsolete_dirty.py"],
            )
            self.assertEqual(
                result["skipped_symlink"],
                ["libexec/thunderctl/thunderctl/obsolete_link.py"],
            )
            self.assertFalse((pkg_dst / "obsolete_clean.py").exists())
            self.assertEqual(
                (pkg_dst / "obsolete_dirty.py").read_text(encoding="utf-8"),
                "# local change\n",
            )
            self.assertTrue((pkg_dst / "obsolete_link.py").is_symlink())
            self.assertEqual(outside.read_text(encoding="utf-8"), "keep outside\n")
            self.assertTrue((pkg_dst / "added.py").is_file())

            proc = subprocess.run(
                [str(prefix / "bin" / "thunderctl")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(proc.stdout.strip(), "V2")

    def test_upgrade_refuses_modified_launcher_or_helper_without_partial_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            def snapshot() -> dict[Path, tuple[bytes, int]]:
                return {
                    p: (p.read_bytes(), p.stat().st_mode)
                    for p in prefix.rglob("*")
                    if p.is_file()
                }

            (repo / "thunderctl" / "cli.py").write_text("# v2\n", encoding="utf-8")
            launcher = prefix / "bin" / "thunderctl"
            orig_launcher = launcher.read_bytes()
            launcher.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
            before = snapshot()
            with self.assertRaisesRegex(installer.InstallError, "modified file"):
                installer.install(repo, prefix)
            self.assertEqual(snapshot(), before)

            launcher.write_bytes(orig_launcher)
            helper = prefix / "libexec" / "thunderctl" / "thunder-link-helper"
            helper.write_text("#!/bin/sh\necho custom helper\n", encoding="utf-8")
            before_helper = snapshot()
            with self.assertRaisesRegex(installer.InstallError, "modified file"):
                installer.install(repo, prefix)
            self.assertEqual(snapshot(), before_helper)

    def test_upgrade_refuses_tampered_manifest_entries(self) -> None:
        bad_manifests = [
            {"app": "thunderctl", "version": 1, "files": {"bin/thunderctl": "g" * 64}},
            {"app": "thunderctl", "version": 1, "files": {"bin/./thunderctl": "0" * 64}},
            {"app": "thunderctl", "version": 1, "files": {"bin/other": "0" * 64}},
            {"app": "thunderctl", "version": 1, "files": {"../escape.py": "0" * 64}},
        ]
        for payload in bad_manifests:
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                repo = _make_synthetic_repo(base / "repo")
                prefix = base / "prefix"
                installer.install(repo, prefix)
                manifest_path = prefix / "libexec" / "thunderctl" / installer.MANIFEST_NAME
                manifest_path.write_text(json.dumps(payload), encoding="utf-8")
                with self.assertRaises(installer.InstallError):
                    installer.install(repo, prefix)

    def test_upgrade_mid_apply_tamper_reverts_and_preserves_modified_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            installed_init = prefix / "libexec" / "thunderctl" / "thunderctl" / "__init__.py"
            original_init = installed_init.read_bytes()
            launcher = prefix / "bin" / "thunderctl"
            (repo / "thunderctl" / "__init__.py").write_text(
                '__version__ = "0.2.0"\n', encoding="utf-8"
            )
            (repo / "thunderctl" / "cli.py").write_text("# v2\n", encoding="utf-8")

            real_write = installer._write_atomic
            tampered = False

            def tamper_during_apply(path: Path, data: bytes, mode: int) -> None:
                nonlocal tampered
                real_write(path, data, mode)
                if path == installed_init and not tampered:
                    tampered = True
                    launcher.write_text("#!/bin/sh\necho tampered\n", encoding="utf-8")

            with mock.patch.object(installer, "_write_atomic", tamper_during_apply):
                with self.assertRaisesRegex(installer.InstallError, "reverted"):
                    installer.install(repo, prefix)

            self.assertEqual(installed_init.read_bytes(), original_init)
            self.assertEqual(
                launcher.read_text(encoding="utf-8"), "#!/bin/sh\necho tampered\n"
            )

    def test_upgrade_rollback_restores_obsolete_and_fresh_install_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            fresh_prefix = base / "fresh-prefix"
            real_write = installer._write_atomic

            def fail_manifest(path: Path, data: bytes, mode: int) -> None:
                if path.name == installer.MANIFEST_NAME:
                    raise OSError("simulated failure")
                real_write(path, data, mode)

            with mock.patch.object(installer, "_write_atomic", fail_manifest):
                with self.assertRaisesRegex(installer.InstallError, "reverted"):
                    installer.install(repo, fresh_prefix)
            self.assertFalse((fresh_prefix / "bin").exists())
            self.assertFalse((fresh_prefix / "libexec").exists())

            (repo / "thunderctl" / "obsolete.py").write_text("# old\n", encoding="utf-8")
            prefix = base / "prefix"
            installer.install(repo, prefix)

            def snapshot() -> dict[Path, tuple[bytes, int]]:
                return {
                    p: (p.read_bytes(), p.stat().st_mode)
                    for p in prefix.rglob("*")
                    if p.is_file()
                }

            before = snapshot()
            (repo / "thunderctl" / "obsolete.py").unlink()
            (repo / "thunderctl" / "cli.py").write_text("# updated\n", encoding="utf-8")

            with mock.patch.object(installer, "_write_atomic", fail_manifest):
                with self.assertRaisesRegex(installer.InstallError, "reverted"):
                    installer.install(repo, prefix)
            self.assertEqual(snapshot(), before)

    def test_install_upgrade_uninstall_lifecycle_and_partial_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            repo = _make_synthetic_repo(base / "repo")
            prefix = base / "prefix"
            state_dir = base / "state"
            state_dir.mkdir()
            state_file = state_dir / "receipts.json"
            state_file.write_text('{"id": "keep"}\n', encoding="utf-8")

            installer.install(repo, prefix)
            (repo / "thunderctl" / "cli.py").write_text(
                'def main() -> int:\n    print("UPGRADED")\n    return 0\n',
                encoding="utf-8",
            )
            installer.install(repo, prefix)

            proc = subprocess.run(
                [str(prefix / "bin" / "thunderctl")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            self.assertEqual(proc.stdout.strip(), "UPGRADED")

            installed_cli = prefix / "libexec" / "thunderctl" / "thunderctl" / "cli.py"
            installed_cli.write_text("# user patch\n", encoding="utf-8")
            partial = installer.uninstall(prefix)
            self.assertEqual(
                partial["kept_modified"], ["libexec/thunderctl/thunderctl/cli.py"]
            )
            self.assertTrue((prefix / "libexec" / "thunderctl" / installer.MANIFEST_NAME).is_file())

            with self.assertRaisesRegex(installer.InstallError, "modified file"):
                installer.install(repo, prefix)

            repeat = installer.uninstall(prefix)
            self.assertIn("bin/thunderctl", repeat["missing"])
            self.assertEqual(
                repeat["kept_modified"], ["libexec/thunderctl/thunderctl/cli.py"]
            )
            self.assertEqual(state_file.read_text(encoding="utf-8"), '{"id": "keep"}\n')


class FormulaTests(unittest.TestCase):
    def test_formula_emits_pinned_url_checksum_and_demo_test(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_home = base / "fake-home"
            fake_home.mkdir()
            archive = base / "thunderctl-source.tar.gz"
            archive_bytes = b"synthetic-source-archive-payload"
            archive.write_bytes(archive_bytes)
            expected_sha = hashlib.sha256(archive_bytes).hexdigest()
            expected_version = formula.source_version()

            env = dict(os.environ, HOME=str(fake_home))
            proc = subprocess.run(
                [sys.executable, "-B", str(FORMULA_SCRIPT), str(archive)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            output = proc.stdout
            self.assertTrue(output.startswith("class Thunderctl < Formula\n"))
            self.assertIn(f'url "{archive.resolve().as_uri()}"', output)
            self.assertIn(f'version "{expected_version}"', output)
            self.assertIn('version_scheme 1', output)
            self.assertNotIn('version_scheme', formula.render_formula(archive, '0.1.0.dev0'))
            self.assertIn(f'sha256 "{expected_sha}"', output)
            self.assertIn("depends_on :macos", output)
            self.assertIn('python = "/usr/bin/python3"', output)
            self.assertIn('sys.version_info < (3, 9)', output)
            self.assertIn('system "make", "install", "PREFIX=#{prefix}", "PYTHON=#{python}"', output)
            self.assertIn('#{bin}/thunderctl --version', output)
            self.assertIn('#{bin}/thunderctl --help', output)
            self.assertIn('shell_output("#{bin}/thunderctl --text demo")', output)
            self.assertIn('assert_match "simulation: yes", demo', output)
            self.assertIn('assert_match "queued", demo', output)
            self.assertIn('assert_match "confirmed", demo', output)
            self.assertIn('assert_path_exists pkgshare/"skills/thunderctl/SKILL.md"', output)
            self.assertNotIn(str(fake_home), output)

    def test_formula_refuses_home_directory_and_symlink_into_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_home = base / "private-home"
            fake_home.mkdir()
            home_archive = fake_home / "thunderctl.tar.gz"
            home_archive.write_bytes(b"private-archive")
            env = dict(os.environ, HOME=str(fake_home))

            proc = subprocess.run(
                [sys.executable, "-B", str(FORMULA_SCRIPT), str(home_archive)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stdout, "")
            self.assertIn("home directory", proc.stderr)
            self.assertNotIn(str(fake_home), proc.stderr)

            link = base / "public-link.tar.gz"
            link.symlink_to(home_archive)
            proc_link = subprocess.run(
                [sys.executable, "-B", str(FORMULA_SCRIPT), str(link)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_link.returncode, 0)
            self.assertEqual(proc_link.stdout, "")
            self.assertNotIn(str(fake_home), proc_link.stderr)

    def test_formula_private_path_detection_and_invalid_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_home = base / "home"
            fake_home.mkdir()
            with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
                for parent in ('Users', 'home'):
                    self.assertTrue(formula._is_private_path(Path('/') / parent / 'example' / 'pkg.tar.gz'))
                self.assertTrue(formula._is_private_path(fake_home.resolve() / "pkg.tar.gz"))
                self.assertFalse(formula._is_private_path(Path("/tmp/pkg.tar.gz")))

            env = dict(os.environ, HOME=str(fake_home))
            missing = fake_home / "missing.tar.gz"
            proc_missing = subprocess.run(
                [sys.executable, "-B", str(FORMULA_SCRIPT), str(missing)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_missing.returncode, 0)
            self.assertEqual(proc_missing.stdout, "")
            self.assertNotIn(str(fake_home), proc_missing.stderr)

            subdir = base / "archive-dir"
            subdir.mkdir()
            proc_dir = subprocess.run(
                [sys.executable, "-B", str(FORMULA_SCRIPT), str(subdir)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_dir.returncode, 0)
            self.assertEqual(proc_dir.stdout, "")
            self.assertIn("regular file", proc_dir.stderr)


if __name__ == "__main__":
    unittest.main()
