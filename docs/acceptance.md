# Isolated Mac Real-Environment Acceptance Checklist / 隔离 Mac 真实验收清单

> [!WARNING]
> **Candidate Status / 候选状态声明**
> [Controlled sample trials](release-notes.md) do not replace isolated acceptance. Do not mark any step complete until executed on a separately authorized, isolated test Mac.
> [受控样本实测](release-notes.md)不能替代隔离验收。本清单仅为模板，在单独授权的隔离测试机实际跑通前，不勾选任何项目。

---

## 1. Environment & Isolation Boundaries / 环境与隔离边界

- **Dedicated Test Mac / 专用测试机:** Separately authorized, isolated macOS host with Xcode Command Line Tools and Python 3.9+. Not a production or personal daily-use machine.
- **Target Thunder / 目标迅雷:** Running, unlocked GUI console session with **Thunder `5.80.8` (build `66675`)** at `/Applications/Thunder.app`.
- **No Production Access / 无生产访问:**
  - Do **not** point `--root` or `--state` at personal/production volumes, existing media libraries, or default Thunder download folders.
  - Do **not** install or use any legacy `LaunchAgent` (`local.xunleicli.agent` / `local.xunleicli.agent.plist` must be absent from `~/Library/LaunchAgents`).
  - Do **not** access external networks, trackers, credentials, or personal accounts.
- **Lawful Offline Samples / 合法自建离线样本:**
  - Prepare a self-created, lawful BitTorrent v1 `.torrent` file (`<= 1 MiB`, no `meta version` / v2/hybrid fields) generated from dummy offline data.
  - Verify locally before submission with `thunderctl inspect <SAMPLE.torrent>`.

---

## 2. Stop Conditions / 停机条件

Stop testing immediately (`Ctrl+C` on `serve`) and **do not** re-enable dispatch if any of the following occurs:
发生以下任一情况时，立即停止测试（对 `serve` 发送 `Ctrl+C`）并**禁止**继续开启派发：

1. **Version or Session Mismatch / 版本或会话不符:** `Info.plist` is unreadable or not `5.80.8` (`66675`); session is off-console, screen-locked (`CGSSessionScreenIsLocked`), or Thunder is not running.
2. **Legacy Agent Present / 存在旧版驻留代理:** `local.xunleicli.agent` or `local.xunleicli.agent.plist` exists in `~/Library/LaunchAgents`.
3. **Pending Recovery Log / 存在未清理恢复日志:** `adapter-recovery.json` exists in `<STATE>` at startup or remains after `serve` exits.
4. **Queue Blocked in `unknown` / 队列进入 `unknown` 阻塞:** Any receipt enters `unknown` or `serve` exits with `"worker stopped; inspect the last receipt"`.
5. **Preference Restoration Failure / 偏好恢复失败:** `silentCreatingBTTask` or `LastSavePath` fails to return to its original pre-delivery state.
6. **Storage Boundary Error / 存储边界异常:** Pin mismatch, changed volume UUID/mount, read-only volume, symlink rejection, or capacity check error.
7. **Concurrent Activity / 并行冲突:** Another controller process or manual task creation occurs in Thunder during the test window.

---

## 3. Manual Acceptance Steps / 手动验收步骤

> Use a fresh test account. `<STATE>` must be its default `~/Library/Application Support/thunderctl-public` (quote the expanded absolute path); custom states cannot dispatch. 仅用全新测试账户的默认状态目录。
> Replace `<PREFIX>`, `<STATE>`, `<ROOT>`, `<SUBDIR>`, `<SAMPLE.torrent>`, and `<KEY>` with synthetic test paths/keys on the isolated Mac. Never run two controllers concurrently against the same `<STATE>` or Thunder instance.

- [ ] **Step 1 — Offline Tests, Build & Install / 离线测试、编译与安装**
  1. Run offline suite: `python3 -B -m unittest discover -s tests` (all offline tests must pass without Thunder).
  2. Build and install: `make build && make install PREFIX=<PREFIX>`.
  3. Run `make verify-install PREFIX=<PREFIX>` and confirm `<PREFIX>/bin/thunderctl --version` matches the [release notes](release-notes.md).

- [ ] **Step 2 — Pre-Check Preferences & Initialize Isolated State / 记录基线偏好并初始化隔离状态**
  1. Record baseline Thunder preferences (for recovery check later) using `.build/thunder-prefs-helper read` (or `<PREFIX>/libexec/thunderctl/thunder-prefs-helper read`).
  2. Initialize isolated state: `thunderctl init --state <STATE> --root <ROOT> --port 18767`.
  3. Verify `<STATE>` mode is `0700` and `<STATE>/config.json` mode is `0600`. **Never display or log the token inside `config.json`.**

- [ ] **Step 3 — Default Safe Mode (`serve` without `--enable-dispatch`) / 默认安全模式验收**
  1. Start foreground server without dispatch: `thunderctl --state <STATE> serve`.
  2. In a second terminal, verify `thunderctl --state <STATE> health` returns `"ok": true, "dispatch_enabled": false`.
  3. Inspect and enqueue offline sample into an empty subdirectory (`<= 245` UTF-8 bytes, under `<ROOT>`):
     - `thunderctl inspect <SAMPLE.torrent>`
     - `thunderctl --state <STATE> add <SAMPLE.torrent> --dir <ROOT>/<SUBDIR> --key <KEY>`
  4. Verify receipt is `"state": "queued"`, `"reused": false`, `"task_id": null`.
  5. Repeat the exact `add` command with the same file, `--dir`, and `--key`: verify `"reused": true`.
  6. Confirm `thunderctl --state <STATE> status 1` and `thunderctl --state <STATE> reconcile <REQ_ID>` fail with `503` / disabled while dispatch is off.

- [ ] **Step 4 — Explicit Dispatch & Correlation / 显式派发与任务关联**
  1. Stop `serve` with `Ctrl+C`. Inspect `thunderctl --state <STATE> service pending` privately. Only if the one expected queued sample is explicitly authorized, run `thunderctl --state <STATE> serve --enable-dispatch --accept-backlog`.
  2. Verify `health` reports `"dispatch_enabled": true`.
  3. After the delivery window, check `thunderctl --state <STATE> request <REQ_ID>` once. Expect `"confirmed"` with an integer `task_id`.
  4. Verify `thunderctl --state <STATE> status <TASK_ID>` returns `"ok": true` and integer `raw_state`.
  5. Verify Thunder created only the single expected BT task pointing to `<ROOT>/<SUBDIR>` with no duplicate tasks.

- [ ] **Step 5 — No Auto-Resend & Reconciliation Rule / 禁止自动重投与对账规则**
  1. **Rule check:** On any timeout, HTTP/CLI error, or `"state": "unknown"`, **never** auto-resend or change `--key`.
   2. For `unknown`, stop and retain evidence. Use `thunderctl reconcile <REQ_ID> --standalone` once after shutdown. 未确认时停服保留证据，单次对账，不为对账重启派发。

- [ ] **Step 6 — Screen Lock / Session Guard Check / 锁屏与会话守卫核查**
  1. Verify `.build/thunder-runtime-helper session` reports `available: true`, `on_console: true`, `login_done: true`, `thunder_running: true`, `locked: false` when unlocked.
  2. After stopping the server, use only a timed read-only session probe during screen lock to check `locked: true`. Do not start another worker. (Record exact observed behavior; lock transition on physical macOS has not yet been accepted.)

- [ ] **Step 7 — Recovery Verification & Clean Uninstall / 恢复核查与干净卸载**
  1. Stop `serve` cleanly (`Ctrl+C`) and verify `<STATE>/adapter-recovery.json` does **not** exist.
  2. Re-run `thunder-prefs-helper read` and verify `silentCreatingBTTask` and `LastSavePath` match the Step 2 baseline.
  3. **If `adapter-recovery.json` ever remains:** Keep dispatch stopped, inspect its `original` and `expected` fields manually, restore **only** keys whose current value still matches `expected`, and never overwrite external changes or discard unresolved evidence.
  4. Separately verify `service start`, `service restart` (both queue-only), `service status`, `health` and `service stop`. Back up and verify the stopped state. Restore into a new non-default state on another port and compare receipts without starting delivery.
  5. Only with explicit login-test permission, run `service install`, log in again and verify `dispatch_enabled: false`. Stop it, run `service uninstall` and confirm no startup at the next login. Do not record this as passed if skipped.
  6. Run `make uninstall PREFIX=<PREFIX>` and confirm managed binaries/modules are removed while `<STATE>` remains intact.

---

## 4. Anonymous Evidence Requirements / 匿名验收证据要求

Attach only anonymized verification records to any acceptance report:
验收报告仅可附带以下匿名化证据：

- **Include / 应包含:**
  - macOS version + architecture (e.g., `macOS <VER> arm64`), Thunder version/build confirmed (`5.80.8 / 66675`), and `thunderctl --version`.
  - Pass/fail status per checklist step and observed `thunder-runtime-helper session` lock-transition behavior.
  - Redacted CLI JSON outputs using placeholders (`<PREFIX>`, `<STATE>`, `<ROOT>`, `<SUBDIR>`, `<REQ_ID>`, `<TASK_ID>`).
- **Exclude / 严禁包含:**
  - Bearer tokens, `config.json`, `queue.db`, `adapter-recovery.json`, `.torrent` files or info-hashes (`btih`), usernames, hostnames, volume UUIDs, or real local filesystem paths.
