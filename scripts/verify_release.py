#!/usr/bin/env python3
"""Run local release verification checks in an isolated environment."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from formula import source_version

ROOT = Path(__file__).resolve().parents[1]
KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "DEVELOPER_DIR", "SDKROOT")
CHECKS = ("git_clean", "public_scan", "unit_tests", "reproducible_package", "formula_syntax",
          "install", "version", "demo", "describe", "agent", "uninstall")

def _version() -> str:
    version = source_version()
    if not re.fullmatch(r'\d+\.\d+\.\d+(?:\.dev\d+|b\d+|rc\d+)?', version):
        raise ValueError('bad_version')
    for name in ('README.md', 'README.zh-CN.md', 'docs/release-notes.md'):
        if f'`{version}`' not in (ROOT / name).read_text(encoding='utf-8'):
            raise ValueError('stale_version')
    return version

def _clean_env(home: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in KEEP_ENV if k in os.environ}
    xdg = {f"XDG_{k}_HOME": str(home / k.lower()) for k in ("CONFIG", "DATA", "STATE", "CACHE")}
    return {**env, **xdg, "HOME": str(home), "TMPDIR": str(home.parent), "NO_COLOR": "1", "PYTHONDONTWRITEBYTECODE": "1"}

def _run(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, timeout=120)

def _json_dict(text: str) -> dict[str, object] | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None

def _check_json_cmd(bin_path: Path, name: str, cwd: Path, env: dict[str, str]) -> dict[str, object]:
    proc = _run([str(bin_path), name], cwd, env)
    data = _json_dict(proc.stdout) or {}
    valid = (proc.returncode == 0 and data.get('ok') is True and type(data.get('schema_version')) is int
             and data['schema_version'] == 1)
    if name == 'demo':
        valid &= data.get('simulation') is True and data.get('dispatch_enabled') is False
    else:
        valid &= data.get('contract_version') == 1 and data.get('version') == _version()
    return {'ok': valid}

def _check_package(tmp: Path, version: str, env: dict[str, str]) -> tuple[dict[str, object], Path | None]:
    dirs, arc = (tmp / "pkg1", tmp / "pkg2"), f"thunderctl-{version}.tar.gz"
    rcs = [_run([sys.executable, "-B", "scripts/package.py", str(d)], ROOT, env).returncode for d in dirs]
    shas = [hashlib.sha256((d / arc).read_bytes()).hexdigest() if (d / arc).is_file() else "" for d in dirs]
    expected = f"{shas[0]}  {arc}"
    files_ok = all(
        (d / "SHA256SUMS").is_file() and (d / "SHA256SUMS").read_text("utf-8").strip() == expected
        and (d / "thunderctl.rb").is_file() and shas[0] in (d / "thunderctl.rb").read_text("utf-8")
        for d in dirs
    )
    if rcs == [0, 0] and shas[0] and shas[0] == shas[1] and files_ok:
        return {"ok": True, "sha256": shas[0]}, dirs[0] / arc
    return {"ok": False, "reason": "package_or_sha_mismatch"}, None

def _check_installed(archive: Path, tmp: Path, home: Path, version: str, env: dict[str, str], checks: dict[str, dict[str, object]]) -> None:
    src_root, prefix = tmp / "src", tmp / "prefix"
    with tarfile.open(archive, "r:gz") as tf:
        for item in tf:
            if (not (item.isfile() or item.isdir()) or Path(item.name).is_absolute()
                    or '..' in Path(item.name).parts):
                raise ValueError('unexpected archive member')
        tf.extractall(src_root, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    src, bin_path = src_root / f"thunderctl-{version}", prefix / "bin" / "thunderctl"
    mk, mv = ["make", "-s", "-C", str(src)], [f"PREFIX={prefix}", f"PYTHON={sys.executable}"]
    inst = _run([*mk, "install", *mv], src, env)
    idata = _json_dict(inst.stdout)
    installed = idata.get("installed") if idata else None
    inst_ok = (
        inst.returncode == 0 and idata is not None and idata.get("ok") is True and idata.get("action") == "install"
        and isinstance(installed, list) and "bin/thunderctl" in installed and bin_path.is_file()
    )
    checks["install"] = {"ok": True, "installed": len(installed)} if inst_ok else {"ok": False, "reason": "install_failed"}
    if not inst_ok:
        return
    ver, expected = _run([str(bin_path), "--version"], home, env), f"thunderctl {version}"
    checks["version"] = {"ok": True, "output": expected} if ver.returncode == 0 and ver.stdout.strip() == expected else {"ok": False, "reason": "version_mismatch"}
    checks["demo"] = _check_json_cmd(bin_path, "demo", home, env)
    checks["describe"] = _check_json_cmd(bin_path, "describe", home, env)
    agent = _run([sys.executable, '-B', str(src/'examples/agent.py'), str(bin_path)], home, env)
    checks['agent'] = {'ok': agent.returncode == 0 and (_json_dict(agent.stdout) or {}).get('simulation') is True}
    uninst = _run([*mk, "uninstall", *mv], src, env)
    udata = _json_dict(uninst.stdout)
    removed = udata.get("removed") if udata else None
    uninst_ok = (
        uninst.returncode == 0 and udata is not None and udata.get("ok") is True and udata.get("action") == "uninstall"
        and isinstance(removed, list) and len(removed) == len(installed)
        and not any(udata.get(k) for k in ("kept_modified", "skipped_symlink", "missing"))
        and not bin_path.exists() and not (prefix / "libexec/thunderctl").exists()
    )
    checks["uninstall"] = {"ok": True, "removed": len(removed)} if uninst_ok else {"ok": False, "reason": "uninstall_failed"}

def verify() -> dict[str, object]:
    version, checks = _version(), {}
    with tempfile.TemporaryDirectory(prefix="thunderctl-verify-") as raw_tmp:
        tmp = Path(raw_tmp).resolve()
        home = tmp / "home"
        home.mkdir()
        env = _clean_env(home)
        top = _run(["git", "rev-parse", "--show-toplevel"], ROOT, env)
        st = _run(["git", "status", "--porcelain", "--untracked-files=all"], ROOT, env)
        git_ok = top.returncode == 0 and bool(top.stdout.strip()) and Path(top.stdout.strip()).resolve() == ROOT and st.returncode == 0 and not st.stdout.strip()
        checks["git_clean"] = {"ok": True} if git_ok else {"ok": False, "reason": "dirty_or_invalid_git"}
        if not git_ok:
            return {'ok': False, 'checks': checks}
        for key, args in (("public_scan", ["scripts/check_public.py"]), ("unit_tests", ["-m", "unittest", "discover", "-s", "tests"])):
            res = _run([sys.executable, "-B", *args], ROOT, env)
            checks[key] = {"ok": True} if res.returncode == 0 else {"ok": False, "returncode": res.returncode}
            if res.returncode:
                return {'ok': False, 'checks': checks}
        checks["reproducible_package"], archive = _check_package(tmp, version, env)
        if archive is not None:
            ruby = _run(['ruby', '-c', str(archive.parent/'thunderctl.rb')], home, env)
            checks['formula_syntax'] = {'ok': ruby.returncode == 0}
            _check_installed(archive, tmp, home, version, env, checks)
    for name in CHECKS:
        checks.setdefault(name, {"ok": False, "reason": "skipped"})
    return {"ok": all(checks[name]["ok"] is True for name in CHECKS), "version": version, "checks": checks}

def main() -> int:
    try:
        summary = verify()
    except (OSError, ValueError, RuntimeError, tarfile.TarError, subprocess.SubprocessError) as exc:
        summary = {"ok": False, "error": type(exc).__name__}
    print(json.dumps(summary, indent=2))
    return 0 if summary.get("ok") is True else 1

if __name__ == "__main__":
    raise SystemExit(main())
