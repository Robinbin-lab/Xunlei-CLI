# Private rehearsal / 私有预演

Not a release or a license grant. No public tap, bottle or tag. 暂不授权开源，不发布标签、二进制或公共 tap。

Run `python3 -B scripts/verify_release.py` in a clean checkout for offline checks, two builds, formula syntax, temporary install, CLI discovery, an isolated queue-only worker, backup, restore and uninstall. This does **not** run Homebrew, register a login item or dispatch. 在干净仓库执行此命令自动预验收，含临时目录中真实回环服务的启停、收单及备份恢复；不安装 Homebrew 软件、不注册登录项、不发真实任务。参见[部署指南](deployment.md)。

Version source: `thunderctl/__init__.py`. Use `X.Y.Z.devN` for development, `X.Y.ZbN` for beta, `X.Y.ZrcN` for candidates and `X.Y.Z` for stable. Keep both READMEs and release notes aligned. CLI contract and HTTP schema are independent; incompatible changes require a new contract or API major version. 版本号以该模块为准，更新时同步双语首页和版本说明。CLI 与 HTTP 契约独立演进，破坏性变更须升对应契约主版本。

From a clean, reviewed checkout, create a local-only formula outside your home. 在审核过的干净克隆中生成本地配方（输出目录必须在用户主目录之外）：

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

The generated formula contains a local path; keep it off Git. The local rehearsal uses `/usr/bin/python3` (3.9+ from Apple developer tools) and Clang. In an isolated Homebrew prefix, put the formula in a local test tap, then run `brew install --build-from-source <tap>/thunderctl`, `brew test <tap>/thunderctl` and `brew uninstall <tap>/thunderctl`. Never enable dispatch as part of installation.

配方含本机路径，不提交。使用 Apple 开发工具的 `/usr/bin/python3`（3.9+）和 Clang。在隔离前缀用本地 tap 执行上述安装、测试和卸载，安装时不得启用派发。

Keep `version_scheme 1` from `0.1.0b1` onward: Homebrew otherwise considers the original `0.1.0.dev0` already current. 从首个 Beta 候选版起保留此升级序号，避免旧开发版无法升级。

For an upgrade rehearsal, stop the test server, save the previous source archive and private state separately, then regenerate from a higher version into a new directory. Replace the local tap formula, run `brew upgrade --build-from-source <tap>/thunderctl`, repeat `brew test`, and verify `config` privately. Never mix manual and brew installs in a prefix. The formula includes the optional Skill under `share/thunderctl/skills`; no agent is configured automatically.

升级预演：停测试服务，分开保留旧归档和私有状态；提高版本后在新目录重新打包，替换测试 tap 配方，再升级、测试并私下核对配置。不要混用安装方式。手动安装遇普通写入错误会尝试回退，不保证断电恢复。回退时在独立前缀安装旧源码，仅在状态格式兼容时使用原状态；遇版本不兼容先停止，不覆盖或重建队列。卸载不清理状态。打包仅包含运行源码、安装脚本、文档和技能；测试和打包命令需在完整 Git 克隆执行。

[Authority to license is confirmed](../NOTICE.md), but no license has been granted. Before public distribution: approve a license, pass [isolated acceptance](acceptance.md) and release checks, bump the version, obtain release approval and use a permanent release URL with a newly verified SHA-256. 已确认有权授权，暂不授予许可。公开前须批准许可、完成隔离验收与发布检查、更新版本、获得发布授权，并改用永久发布地址及重新核验的摘要。
