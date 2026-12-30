# Release Notes / 版本说明

## `0.1.0b3` — Deployment & configuration / 部署与配置

- [Install and verify](deployment.md) a user-local CLI, configure multiple pinned roots, change the port or rotate the bearer token while stopped. 安装后可校验清单；支持多下载根、改端口和轮换令牌，设置变更均需停服。
- Manage a background worker and optionally request queue-only startup at next login. `restart` never inherits delivery flags. **Behavior change:** both `serve` and `service start` refuse to dispatch an existing queue without `--accept-backlog`. Review `service pending` first. 后台服务与登录启动默认仅收单；派发积压须另行确认，遇到未确认投递或恢复日志会拒绝开启派发。
- Back up stopped state, verify checksums and restore to a new isolated state. Active servers on this version block in-place manual upgrades and uninstall. 停服备份、校验和隔离恢复；本版服务运行中阻止手动覆盖安装与卸载。
- The CLI checks for a matching server before sending a token or request data. Upgrade both together; the HTTP v1 format is unchanged. CLI 发送凭据前会核对本地服务实例，服务端和命令行需一并升级，HTTP v1 格式不变。
- Local rehearsals use temporary directories and synthetic inputs, not live downloads. Actual login startup, session transitions and live delivery on this version still need isolated acceptance. 本版仅做临时目录与合成数据演练；真实登录启动、锁屏切换和实机派发仍待隔离验收。

## `0.1.0b2` — Private candidate / 内部候选版

Controlled trials with the previous code confirmed one ED2K download (plain file link) and one magnet download. Both matched the requested directories, their contents passed independent hash checks and both directory preferences matched the originals. The magnet required one read-only reconciliation after a follow-up window. The restored journal was then cleared under lock. An earlier magnet without a verified task remains `unknown`; it was not resent. The separate BT file trial verified task creation only.

修复前的受控实测中，普通 ED2K 文件链接和磁力各完成一次下载。目录匹配，文件通过独立哈希校验，固定目录与最近保存目录均与原值一致。磁力出现后续窗口，单次只读对账确认建单，持锁复核后清理了已恢复的日志。早期另一条磁力仍为 `unknown`，未重发。单独的 BT 种子测试仅验证了建单。

This revision checks official task records after a verified press even when another window appears. It keeps recovery evidence on uncertain outcomes. A single optional ED2K AICH field is accepted without rewriting the link. The recorded tasks were replayed offline with a simulated helper, not dispatched again.

本版在已确认按下下载按钮后，即使出现后续窗口，也会检查官方建单证据。结果不明时保留恢复日志。ED2K 新增单个可选 AICH 字段支持，原文不改写。已用模拟助手离线回放两条实测任务记录，未再次实机派发。

**Previous candidate / 上一候选版 `0.1.0b1`:** Added guarded recovery of the recent directory. The original archive is unchanged. 新增最近保存目录的条件恢复，原始归档未更改。

> **Preview only / 仅限开发预览：** This document records current development preview capabilities and is **not** an official beta release announcement, public distribution, or license grant. The controlled trials do not replace full acceptance on an isolated Mac.
> 本文仅记录当前开发预览状态，**并非**正式 Beta 发布材料、公开发行或开源授权；受控实测不能替代隔离 Mac 上的完整验收。

### Implemented in Preview / 当前已实现

- **Discoverable CLI contract / 可发现 CLI 契约：** Added `describe [COMMAND]` for discovering CLI command contracts; CLI output defaults to JSON (`--text` for human diagnostics). 新增 `describe [COMMAND]` 提供可发现的 CLI 契约；CLI 默认输出 JSON（`--text` 用于人工阅读）。
- **Workflow & receipt commands / 演示与回执命令：** Implemented `demo` (offline temporary queue simulation), `lookup` (query a receipt once by original key), and `wait` (wait for task confirmation, not download completion). 已实现 `demo`（离线临时队列模拟）、`lookup`（按原键单次查回执）与 `wait`（等待建单确认，不等下载完成）。
- **Core safeguards / 核心安全边界：** Foreground `serve` on `127.0.0.1` with dispatch off by default, bearer-token `/v1` API (except health), SQLite queue, stopped-server `recover` and `reconcile --standalone`, and offline unit tests. 前台 `127.0.0.1` 服务默认关闭派发，`/v1` 接口除健康检查外均需 Bearer 令牌，提供 SQLite 队列、停服 `recover`/`reconcile --standalone` 与离线单测。
- **Optional Agent Skill / 可选 Agent Skill：** Includes an optional Skill (`skills/thunderctl/SKILL.md`, packaged under `share/thunderctl/skills` in local rehearsal) with no automatic agent configuration. 附带可选 Skill（本地预演位于 `share/thunderctl/skills`），不会自动配置任何 Agent。

### Pending Before Any Beta Release / 正式 Beta 前待完成项

- **Real-environment acceptance / 真实验收仍待完成：** Isolated Mac verification against live Thunder `5.80.8` (`66675`)—covering install, dispatch, screen-lock session guard, restart, and preference recovery—has **not** been executed; see [acceptance.md](acceptance.md). 隔离 Mac 实机验收（含安装、派发、锁屏会话守卫、重启与偏好恢复）**尚未**执行，详见 [acceptance.md](acceptance.md)。
- **Release & legal gates / 发布与权属门槛：** Authority to license is confirmed; [no license is granted](../NOTICE.md). Public distribution still requires a license decision, a final history review, release checks and separate approval. 已确认有权授权，暂不授予许可。公开前仍需批准许可、复核历史、完成发布检查并另行授权。请勿替换日用控制器。See [beta.md](beta.md) and [maintenance.md](maintenance.md).
