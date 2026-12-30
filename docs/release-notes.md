# Release Notes / 版本说明

## `0.1.0b1` — Private candidate for `v0.1.0-beta.1` / 内部候选版

One controlled BT submission produced a matching task. A magnet attempt remained unconfirmed, and the test stopped before ED2K. This candidate adds guarded recovery for the recent directory; only offline tests cover the fix. No claim of file completion or full acceptance.

受控 BT 建单匹配成功。磁力未确认，测试停止，未发 ED2K。候选版增加最近目录保护和恢复，仅通过离线回归，不代表文件下载完成或实机验收通过。

> **Preview only / 仅限开发预览：** This document records current development preview capabilities and is **not** an official beta release announcement, public distribution, or license grant. Real-environment acceptance against live Thunder is still pending.
> 本文仅记录当前开发预览状态，**并非**正式 Beta 发布材料、公开发行或开源授权；真实迅雷实机验收仍待完成。

### Implemented in Preview / 当前已实现

- **Discoverable CLI contract / 可发现 CLI 契约：** Added `describe [COMMAND]` for discovering CLI command contracts; CLI output defaults to JSON (`--text` for human diagnostics). 新增 `describe [COMMAND]` 提供可发现的 CLI 契约；CLI 默认输出 JSON（`--text` 用于人工阅读）。
- **Workflow & receipt commands / 演示与回执命令：** Implemented `demo` (offline temporary queue simulation), `lookup` (query a receipt once by original key), and `wait` (wait for task confirmation, not download completion). 已实现 `demo`（离线临时队列模拟）、`lookup`（按原键单次查回执）与 `wait`（等待建单确认，不等下载完成）。
- **Core safeguards / 核心安全边界：** Foreground `serve` on `127.0.0.1` with dispatch off by default, bearer-token `/v1` API (except health), SQLite queue, stopped-server `recover` and `reconcile --standalone`, and offline unit tests. 前台 `127.0.0.1` 服务默认关闭派发，`/v1` 接口除健康检查外均需 Bearer 令牌，提供 SQLite 队列、停服 `recover`/`reconcile --standalone` 与离线单测。
- **Optional Agent Skill / 可选 Agent Skill：** Includes an optional Skill (`skills/thunderctl/SKILL.md`, packaged under `share/thunderctl/skills` in local rehearsal) with no automatic agent configuration. 附带可选 Skill（本地预演位于 `share/thunderctl/skills`），不会自动配置任何 Agent。

### Pending Before Any Beta Release / 正式 Beta 前待完成项

- **Real-environment acceptance / 真实验收仍待完成：** Isolated Mac verification against live Thunder `5.80.8` (`66675`)—covering install, dispatch, screen-lock session guard, restart, and preference recovery—has **not** been executed; see [acceptance.md](acceptance.md). 隔离 Mac 实机验收（含安装、派发、锁屏会话守卫、重启与偏好恢复）**尚未**执行，详见 [acceptance.md](acceptance.md)。
- **Release & legal gates / 发布与权属门槛：** Rights clearance, license approval, full-history leak review, CI, version bump, and formal release approval remain open; see [beta.md](beta.md) and [maintenance.md](maintenance.md). Do not replace a working controller with `0.1.0b1`. 权属核实、许可批准、历史泄露复核、CI、版本升级与发布授权仍未完成，详见 [beta.md](beta.md) 与 [maintenance.md](maintenance.md)；请勿替换日用控制器。
