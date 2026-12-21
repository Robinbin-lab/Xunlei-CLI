# Maintenance / 维护

`CLI → /v1 → SQLite queue → Thunder adapter`. Keep discovery, naming and post-processing in separate clients. Pass only torrent bytes, a dedicated directory and a stable key. The adapter owns app-version checks, session checks, temporary preferences and read-only task inspection. Never edit the vendor database.

检索、命名、整理放在独立客户端，不在核心增加业务分支。适配器负责版本、会话、临时偏好和只读对账。不要写入官方任务库。

## Safety / 安全

- Keep state private. No automatic retention. Avoid manual task creation or preference edits during dispatch or recovery. 状态含敏感信息，不自动清理，不附在工单中。派发和恢复期间不要手工建单或更改偏好。
- Admission counts queued, unknown and confirmed bytes on the same volume. Dispatch rechecks earlier confirmed downloads. Release their budget only on matching ID, hash, directory, selection, finished parent and fully downloaded and checked bytes equal to the request size. With dispatch off or missing evidence, count the full size. This may overestimate usage; it is not a physical reservation or content verification.
- 入队计入同卷排队、未确认和已确认任务，派发前复查已确认任务。仅当任务 ID、哈希、目录、选集和完成证据一致且已下载、已校验字节都等于申请大小时解除预算。禁派发或缺证据时保守计全量，可能高估；不等于磁盘预留或内容校验。

## Stopped server / 停服维护

Default account state only. Stop `serve` first; never start dispatch to troubleshoot. 仅限默认状态目录，先停服，不要为排障开启派发。

1. `thunderctl recover` previews preference recovery without writing preferences. `clean` means no journal. `restore_needed` or `already_restored`: review the journal privately. Only after confirmation, `thunderctl recover --apply` restores matching temporary preferences and removes the journal after verification. On `conflict` or error, preserve evidence and stop. No delivery or queue change.
2. `thunderctl reconcile ID --standalone` checks one unknown receipt against the read-only vendor database without starting a worker. If still unknown, do not resend or change the key.

先用 `recover` 预览；没有日志时返回 `clean`。如需恢复或偏好已恢复但日志仍在，私下核实后才用 `recover --apply`，验证通过才清理日志。冲突或出错时停下保留证据。恢复偏好不会解除未确认状态；另用 `reconcile ID --standalone` 单次只读核对迅雷、更新本地回执，仍未确认不重投。

## Release checks / 发布前检查

Version source: `thunderctl/__init__.py`. Keep JSON schema v1 additive; use a new route version for breaking changes. Before a beta tag, review rights and license, inspect the complete history for leaks, run CI and test installation, delivery, restart and restoration on a separately authorized isolated Mac. Never publish state or compiled local artifacts.

版本号以包入口为准。v1 只做向后兼容的扩展，破坏性变更另开版本。打 Beta 标签前先确认权属及许可证，复核全部历史、通过 CI，并另行授权在隔离 Mac 上验收安装、投递、重启与偏好恢复。不得发布本机状态和构建产物。
