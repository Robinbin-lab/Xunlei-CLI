# Deployment & configuration / 部署与配置

The examples run in one shell, as your normal user. Stop at the first error. No command block below enables real delivery. **Do not replace a working controller.**

以下命令用普通账户在同一终端分段执行，报错就停。示例代码块均不会开启真实派发。请在独立测试环境操作，保留现有控制器。

## 1. Install and verify / 安装与校验

Use macOS, Python 3.9+ and Xcode Command Line Tools. From the folder containing a trusted archive and checksum file, verify before extracting into a fresh directory. For a checkout, start at `prefix=` in the project root.

需要 macOS、Python 3.9+ 和 Xcode 命令行工具。归档与校验文件放在同一目录，先验摘要，再解压到全新目录；已有可信源码时从项目根目录的 `prefix=` 这行开始。校验和用于查损坏，不能证明来源。

```sh
shasum -a 256 -c SHA256SUMS
tar -xzf thunderctl-0.1.0b3.tar.gz
cd thunderctl-0.1.0b3
prefix="$HOME/.local"
ctl="$prefix/bin/thunderctl"
make install PREFIX="$prefix"
make verify-install PREFIX="$prefix"
"$ctl" --version
"$ctl" demo
```

Use an unused, trusted prefix if the command name is taken. Keep the Python interpreter and source directory for maintenance. The installer compiles three native helpers. It does not edit PATH, initialize state or start a service. `verify-install` checks local file hashes and modes, not publisher identity.

同名命令已被占用就换独立前缀。保留安装时的 Python 和源码。安装会编译三个原生助手，不改 PATH、不初始化、不启服务。`verify-install` 核对受管文件摘要与权限。

## 2. First run / 首次配置

Choose an **existing**, writable, dedicated directory on a mounted volume. Use an absolute path without symlinks; substitute your own path below. Do not create a missing mount. For interactive setup run `"$ctl" --zh init` instead of the first command.

将第一行换成已挂载磁盘上**已有、可写、专用**的绝对路径，不能含符号链接。不要新建缺失的挂载点。也可用 `"$ctl" --zh init` 代替第一条命令，按中文提示配置。

```sh
"$ctl" init --root "$HOME/Downloads/ThunderTest" --port 18767
"$ctl" config --check
"$ctl" service start
"$ctl" service status
"$ctl" health
"$ctl" service stop
```

Expect `roots_ready: true`, then `running: true` and `dispatch_enabled: false`; after stop, `running: false`. A queue-only server saves requests but never sends them to Thunder. For a synthetic trial with a separate state, follow the [tutorial](tutorial.md).

依次确认根目录就绪、服务运行、派发关闭，停止后 `running: false`。仅收单也会持久保存请求，但不交给迅雷。想试收单请用[独立合成示例](tutorial.md)，不要把演示任务放进真实队列。

Default state: `~/Library/Application Support/thunderctl-public`. `init` refuses to overwrite it. For an isolated, **non-dispatchable** instance, put `--state "$HOME/thunderctl-test-state"` before **every** command and choose a distinct port. Keep all states, snapshots and installation folders outside download roots.

默认状态目录如上，`init` 不覆盖已有内容。自定义状态时每条命令都要在子命令前带相同的 `--state`，并使用独立端口；自定义状态不能派发或注册登录项。状态目录、备份和程序都应置于下载根目录之外。

## 3. Change one setting at a time / 停服改配置

`config` shows private paths and volume IDs, never tokens. `config --check` checks mounts and access without showing paths or testing writes. Stop the server first. Pick only the change you need:

`config` 显示本机路径与卷标识，不显示令牌。`config --check` 不输出路径，不试写。先停服，按需选择下面一项：

| Command / 命令 | Effect / 效果 |
|---|---|
| `"$ctl" config --port 19767` | Change loopback port; choose a free one. 修改回环端口，不抢占已有服务。 |
| `"$ctl" config --add-root "$HOME/ThunderExtra"` | Pin a separate existing directory and its volume. 新增已有根目录，不能重叠。 |
| `"$ctl" config --remove-root "$HOME/ThunderExtra"` | Unpin only; never delete files. 仅解除登记；最后一个根目录或已有回执引用的目录不可移除。 |
| `"$ctl" config --rotate-token` | Invalidate the old bearer token. CLI reloads it; update trusted API clients privately. 旧令牌失效，CLI 自动读取新令牌，其他客户端需私下更新。 |

Recheck with `config --check`, then `service start` and `health`. The [API](api.md) binds only to `127.0.0.1`. Never paste private configuration into a ticket, terminal transcript or agent prompt.

改完重新检查、启动、探活。API 仅监听本机回环，不要把配置、令牌或回执粘贴到工单、终端记录或 Agent 对话中。

## 4. Manage the service / 服务管理

- `service start | status | stop | restart` — use **one** action with the installed CLI. Stop waits for the current operation; `stop_pending` means check again later, not force-kill. `restart` always starts queue-only. 后台启停使用同一安装前缀；停止不取消已交给迅雷的任务。重启不继承派发权限。
- `serve` — foreground alternative. Stop with Ctrl+C in that terminal. Never run it alongside the same state’s worker. 前台调试与同一状态的后台服务二选一。
- `service install` / `service uninstall` — optional, stopped default state only. Manage the current user's `local.thunderctl.public` LaunchAgent for **next login**, queue-only, no automatic respawn. No immediate load or unload. `login: installed` indicates a matching file, not a running process. 仅显式配置下一次图形登录，未做真实登录验收；不立即启停，登录后用 `service status` 与 `health` 确认。移除登录项不是卸载程序。
- `service status` reports the held lock, installation identity, queue counts and recovery flag. `health` only checks an unauthenticated endpoint. `doctor` separates local setup from app readiness. 健康接口不证明服务身份。若端口冲突、挂载不符、登录项冲突或启动结果不明，停止操作，核对 `service status` 和 `config --check`，不要杀其他进程或重复启动。
- `service_mismatch` — the CLI could not pair with the running server and withheld credentials. Use the **same installed command, version and state** for both. 遇到实例不匹配时，确认 `running`、`same_installation`、`same_port` 均为真，且服务版本与 `--version` 一致。不要绕过检查直接发请求。

### Real delivery is opt-in / 真实派发须单独授权

On an [isolated Mac](acceptance.md) only, inspect `compat`, `doctor` and `service pending` privately. Require running Thunder 5.80.8 (66675), an unlocked session and no competing controller. Stop the queue-only server before switching. With explicit approval, `service start --enable-dispatch` or `serve --enable-dispatch` enables this run only. It may temporarily change Thunder preferences. Existing queued requests additionally require `--accept-backlog` after **all** are reviewed. [Links](links.md) require separate `--enable-links` approval. Unresolved deliveries or a recovery journal block dispatch; see [maintenance](maintenance.md).

仅在隔离 Mac、账户默认状态下操作。先检查 `compat`、`doctor`，停服后用 `service pending` 私下核对每条积压的请求、目录和大小。要求指定版本的迅雷已运行、会话已解锁、无其他控制器。真实派发只对本次启动生效，可能临时改动迅雷偏好。只有整批已核准才可加 `--accept-backlog`；直链还须单独批准。遇到未确认投递或恢复日志先[停服维护](maintenance.md)，切勿重投。

## 5. Back up and rehearse recovery / 备份与恢复演练

Stop first. Use new absolute paths under an existing private parent. Snapshots include the bearer token, receipts, payloads and any recovery journal, **not** downloaded files or Thunder's database. These are private, not encrypted or signed. Trust only your own copies.

先停服。快照和恢复目标须为全新绝对路径，父目录已存在。备份有敏感信息，含令牌、回执、请求内容及已有恢复日志，不含下载文件和迅雷数据库。未加密、未签名，仅使用自己保管的可信副本。

```sh
snap="$HOME/thunderctl-snapshot-01"
copy="$HOME/thunderctl-restored-01"
"$ctl" backup "$snap"
"$ctl" backup --verify "$snap"
"$ctl" restore "$snap" --to "$copy" --port 28767
"$ctl" --state "$copy" service status
```

Verification checks the file list, sizes, SHA-256 and SQLite integrity. Restore creates a **new isolated state**, with a different port and fresh token. It never starts a service, replaces live receipts or restores Thunder preferences. Never swap a snapshot into the live queue: it could replay old work.

校验检查文件清单、大小、摘要和 SQLite 完整性。恢复只创建另一份禁派发的状态，使用不同端口和新令牌；不启服务、不覆盖当前队列、不恢复迅雷偏好。不要用旧快照替换当前队列，以免重放历史任务。

## 6. Upgrade, roll back or uninstall / 升级、回退与卸载

1. Stop **all** servers using the prefix. If installed, remove the login item with the original executable. Keep the previous archive and verify a stopped backup. For Beta 2, stop the foreground server and preserve a private offline copy first. 停止使用该前缀的所有实例，若配置过登录项先移除，留存旧包及已校验的备份。Beta 2 先停前台服务并单独冷备。
2. From the new source, repeat `make install` and `make verify-install` with the same prefix. Check `--version`, `config --check` and `service pending`; start queue-only first. Re-enable login separately if desired. 用新源码同前缀安装并复核；先只收单。遇已改动的文件或忙锁先停止排查，不强制替换。
3. To roll back, install the prior archive in a different prefix. Check compatibility before reusing any state; never run both versions together. 回退时另选前缀，先检查状态兼容性；不兼容就停，不覆盖或重建队列。
4. To remove only the program, run `make uninstall PREFIX="$prefix"` from the matching source after step 1. Private state, snapshots and downloads remain. 卸载仅移除受管且未改动的程序文件，保留状态、快照和下载内容。不要混用手动安装与 [Homebrew 预演](beta.md)。
