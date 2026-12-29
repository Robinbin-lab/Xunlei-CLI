# Contributing / 贡献说明

> Status: `0.1.0.dev0` unofficial development preview. Rights and license are not yet cleared.
> 状态：`0.1.0.dev0` 非官方开发预览，权属与开源许可尚未明确。

## No Code Contributions Yet / 暂不接受代码贡献

- Do not submit code contributions, patches, or pull requests until ownership is cleared, a license is formally approved, and contribution intake is explicitly authorized.
- This repository grants no license and defines no public contribution channel or named maintainers.
- 在权属厘清、正式批准许可证并明确开放授权之前，暂不接受任何代码贡献、补丁或拉取请求。
- 本仓库当前不授予任何许可，也不预设公开贡献渠道或署名维护者。

## Offline Scope & Redaction / 离线范围与脱敏

- Local verification uses offline tests only (`python3 -B -m unittest discover -s tests`). Do not run live Thunder tests on personal or production machines; see [docs/acceptance.md](docs/acceptance.md) and [docs/maintenance.md](docs/maintenance.md).
- Any authorized private feedback must exclude tokens, `config.json`, `queue.db`, `adapter-recovery.json`, `.torrent` files or hashes, usernames, hostnames, volume UUIDs, and real local paths.
- 本地验证仅限离线测试（`python3 -B -m unittest discover -s tests`），严禁在个人或生产环境直连真实迅雷测试；详见 [docs/acceptance.md](docs/acceptance.md) 与 [docs/maintenance.md](docs/maintenance.md)。
- 经授权的私下反馈须彻底脱敏，严禁包含令牌、`config.json`、`queue.db`、`adapter-recovery.json`、种子或哈希、用户名、主机名、卷 UUID 及真实本机路径。
