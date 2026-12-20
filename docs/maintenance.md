# Maintenance / 维护

`CLI → /v1 → SQLite queue → Thunder adapter`. Keep discovery, naming and post-processing in separate clients. Pass only torrent bytes, a dedicated directory and a stable key. The adapter owns app-version checks, session checks, temporary preferences and read-only task inspection. Never edit the vendor database.

检索、命名、整理放在独立客户端，不在核心增加业务分支。适配器负责版本、会话、临时偏好和只读对账。不要写入官方任务库。

## Safety / 安全

- Store state on a private local filesystem. Never attach it to reports. No automatic retention policy. Admission counts queued and unknown bytes on the same volume, but does not reserve space for confirmed downloads.
- If `adapter-recovery.json` remains, stop dispatch and review preferences manually. Restore only values still matching the recorded temporary settings. Never overwrite an external change or discard unresolved evidence. Concurrent manual task creation can make correlation unreliable.
- 状态含敏感信息，不自动清理，不附在工单中。入队计入同卷排队和未确认任务，不为已确认下载预留磁盘。发现恢复日志时停止派发，人工核对偏好，仅恢复仍匹配临时值的项目。不要覆盖外部修改或丢弃未核实记录。避免并行手工建单。

## Release checks / 发布前检查

Version source: `thunderctl/__init__.py`. Keep JSON schema v1 additive; use a new route version for breaking changes. Before a beta tag, review rights and license, inspect the complete history for leaks, run CI and test installation, delivery, restart and restoration on a separately authorized isolated Mac. Never publish state or compiled local artifacts.

版本号以包入口为准。v1 只做向后兼容的扩展，破坏性变更另开版本。打 Beta 标签前先确认权属及许可证，复核全部历史、通过 CI，并另行授权在隔离 Mac 上验收安装、投递、重启与偏好恢复。不得发布本机状态和构建产物。
