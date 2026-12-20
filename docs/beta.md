# Private rehearsal / 私有预演

Not a release or a license grant. No public tap, bottle or tag. 暂不授权开源，不发布标签、二进制或公共 tap。

From a clean, reviewed checkout, create a local-only formula. 在审核过的干净克隆中生成本地配方：

```sh
set -eu
test -z "$(git status --porcelain)"
python3 -B scripts/check_public.py
python3 -B -m unittest discover -s tests
out="$(mktemp -d)"
git archive --format=tar.gz --prefix=thunderctl/ HEAD > "$out/thunderctl.tar.gz"
python3 -B scripts/formula.py "$out/thunderctl.tar.gz" > "$out/thunderctl.rb"
ruby -c "$out/thunderctl.rb"
```

The generated formula contains a local path; keep it off Git. Syntax is not a Homebrew installation test. On a disposable Mac with Python 3.13 from Homebrew, put the formula in a local test tap, then run `brew install --build-from-source <tap>/thunderctl`, `brew test <tap>/thunderctl` and `brew uninstall <tap>/thunderctl`. Never enable dispatch as part of installation.

配方含本机路径，不提交。语法通过不代表安装成功。仅在隔离机用本地 tap 执行上述安装、测试和卸载，安装时不得启用派发。

Before public distribution: clear rights, approve a license, pass [real acceptance](acceptance.md) and CI, bump the version, obtain release approval and use a permanent release URL with a newly verified SHA-256. 公开前须核实权属、选定许可、完成实机验收与 CI、更新版本、获得发布授权，并改用永久发布地址及重新核验的摘要。
