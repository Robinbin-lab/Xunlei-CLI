# Private rehearsal / 私有预演

Not a release or a license grant. No public tap, bottle or tag. 暂不授权开源，不发布标签、二进制或公共 tap。

From a clean, reviewed checkout, create a local-only formula. 在审核过的干净克隆中生成本地配方：

```sh
set -eu
test -z "$(git status --porcelain)"
python3 -B scripts/check_public.py
python3 -B -m unittest discover -s tests
out="$(mktemp -d)"
python3 -B scripts/package.py "$out"
(cd "$out" && shasum -a 256 -c SHA256SUMS)
ruby -c "$out/thunderctl.rb"
```

The generated formula contains a local path; keep it off Git. Syntax is not a Homebrew installation test. On a disposable Mac with Python 3.13 from Homebrew, put the formula in a local test tap, then run `brew install --build-from-source <tap>/thunderctl`, `brew test <tap>/thunderctl` and `brew uninstall <tap>/thunderctl`. Never enable dispatch as part of installation.

配方含本机路径，不提交。语法通过不代表安装成功。仅在隔离机用本地 tap 执行上述安装、测试和卸载，安装时不得启用派发。

For an upgrade rehearsal, stop the test server, save the previous source archive and private state separately, then regenerate from a higher version into a new directory. Replace the local tap formula, run `brew upgrade --build-from-source <tap>/thunderctl`, repeat `brew test`, and verify `config` privately. Never mix manual and brew installs in a prefix. The formula includes the optional Skill under `share/thunderctl/skills`; no agent is configured automatically.

升级预演：停测试服务，分开保留旧归档和私有状态；提高版本后在新目录重新打包，替换测试 tap 配方，再升级、测试并私下核对配置。不要混用安装方式。手动安装遇普通写入错误会尝试回退，不保证断电恢复。回退时在独立前缀安装旧源码，仅在状态格式兼容时使用原状态；遇版本不兼容先停止，不覆盖或重建队列。卸载不清理状态。打包仅包含运行源码、安装脚本、文档和技能；测试和打包命令需在完整 Git 克隆执行。

Before public distribution: clear rights, approve a license, pass [real acceptance](acceptance.md) and CI, bump the version, obtain release approval and use a permanent release URL with a newly verified SHA-256. 公开前须核实权属、选定许可、完成实机验收与 CI、更新版本、获得发布授权，并改用永久发布地址及重新核验的摘要。
