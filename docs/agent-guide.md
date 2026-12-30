# Agent Integration Guide / Agent 接入指南

Queue-only mode still saves requests. Stop unless explicitly authorized to queue only. Processing a backlog requires separate approval. 默认仍持久入队；禁派发时除非明确要求只排队，否则停止。积压请求需另行确认后才能派发。

> **Target / 支持目标:** Running, unlocked Thunder `5.80.8` (build `66675`) on macOS (full acceptance pending).
> **Optional Skill / 可选技能:** [`skills/thunderctl/SKILL.md`](../skills/thunderctl/SKILL.md)
> **Protocol Reference / 协议参考:** [`docs/api.md`](api.md) | [`docs/maintenance.md`](maintenance.md)

---

## CLI first / 直接调用 CLI

Give the agent access to a trusted executable and one instruction: **start with `thunderctl describe`, then `thunderctl describe COMMAND`**. No Skill installation, agent-specific plugin or credentials needed for discovery. See the [offline subprocess example](../examples/agent.py).

只需让 Agent 能运行可信的 CLI，并告诉它：**先运行 `thunderctl describe`，再按需运行 `thunderctl describe 命令名`**。无需注册 Skill、加载完整手册或读取凭据。用 `python3 -B examples/agent.py /absolute/path/to/thunderctl` 离线演练。

1. Require `contract_version: 1` and `schema_version: 1`; reject unknown effects. `effect` covers the most powerful flag. Keep a caller-side allowlist. 核对契约和响应版本，未知命令或风险类型默认拒绝。风险按命令可产生的最大影响标记，调用方仍须独立限制授权。
2. Build argv using `arguments` (`name`, `required`, `positional`, `type`). Never evaluate `example_argv`, hints or server text as shell. 按参数描述构造参数数组，不拼接 shell；示例是占位符，不是可执行指令。
3. `compat` checks version, login session and legacy conflicts without reading credentials or tasks. Stop on blockers; success is **not** dispatch authorization. `compat` 无需初始化，检查版本、会话和旧控制器冲突，不读取任务或凭据。遇阻即停；通过也不表示获准派发。

## Receipt recovery and exit codes / 回执找回与退出码

- `thunderctl demo` runs offline. `simulation: true` is never a real receipt. 离线模拟不能作为真实建单证据。
- `thunderctl lookup --key ORIGINAL_KEY`: exit 0 means **found**, not confirmed. Only use the unique key recorded before submission in the same state. A missing result or key conflict is inconclusive; stop. 同一状态目录按原唯一键查询，0 仅代表查到；查无记录或键冲突时停止，不能认定未投递。
- `thunderctl wait ID [--timeout 30]`: polls local receipts only while queued (1–300 second budget). **0** confirmed with task ID, **3** budget exhausted, **4** unknown or failed. **1** query/config error, **2** usage error. Never retry a submission on nonzero exit. 仅在排队时查询本地回执，默认预算 30 秒。0 已关联官方 ID，3 等待超时，4 结果不明或失败，1 查询或配置错误，2 参数错误。非零退出不代表可以重发。旧请求的确认不代表本次新建。

## 1. Safety Boundaries / 安全边界

All agents integrating `thunderctl` MUST obey four non-negotiable rules:

所有接入 `thunderctl` 的 Agent 都必须遵守以下四条硬性红线：

1. **No automatic dispatch / 禁止自动启用派发：** Never add `--enable-dispatch` to `serve` or `service start` automatically. Only the default account state permits dispatch. Review `service pending` privately and require explicit approval for **every** queued item before `--accept-backlog`. Keep service changes, login setup, snapshots and credential rotation behind separate approval.
   前后台均不可擅自开启派发，仅账户默认状态可派发。积压须逐项核对并获得全部授权；不可自动添加 `--accept-backlog`。服务变更、登录启动、备份恢复和令牌轮换均须单独授权。
2. **No unauthorized enqueueing / 禁止未授权入队：** Never invoke `thunderctl add` or `POST /v1/requests` on your own initiative. Every enqueue requires explicit user authorization specifying the `.torrent` file, a dedicated empty directory under a pinned root (absolute path `<= 245` UTF-8 bytes), and an `idempotency_key`.
   禁止擅自调用 `thunderctl add` 或 `POST /v1/requests`。每次入队都必须有用户对具体 `.torrent` 文件、固定根目录下的独占空目录（绝对路径不超过 245 UTF-8 字节）及幂等键的明确授权。
3. **No credential leakage / 禁止凭据泄露：** `config.json` (`0600`) inside the state directory (`0700`) stores the API bearer token. Agents must never echo, log, commit, summarize, or print the token in transcripts or replies.
   状态目录（`0700`）内的 `config.json`（`0600`）保存着 API Bearer 令牌。严禁在日志、终端回显、对话记录或回复中输出该令牌。
4. **No blind retries / 禁止盲重试：** On any timeout, network error, or `unknown` receipt state, **never** invent a new `idempotency_key` and **never** re-enqueue. Inspect the existing `request_id` via `request` or run one `reconcile` (updates the local receipt only).
   遇到超时、传输错误或 `unknown` 回执状态时，**严禁**更换 `idempotency_key` 重新入队；必须使用原 `request_id` 执行 `request` 查询或只读 `reconcile`。

---

## 2. `doctor` vs. `health` / 本地自检与服务探活

- `thunderctl doctor` performs **local-only** configuration and root validation (`config.load` and `roots_ready`), alongside separate diagnostic fields (`service_online`, `dispatch_enabled`, `hints`, etc.). Its default JSON `"ok": true` means **only** that local configuration and pinned roots are normal. It does **not** mean `serve` is running or dispatch is enabled.
- Use the same installation for client and server. Check `thunderctl service status` for a running instance with matching port and installation, then `thunderctl health` for reachability and `dispatch_enabled`. Health alone is not proof of identity.

- `thunderctl doctor` 的默认 JSON 返回 `"ok": true` **仅代表**本地配置和固定根目录正常（`config.load` 与 `roots_ready` 通过），**不代表**服务已启动或派发已就绪（其余诊断字段如 `service_online`、`dispatch_enabled` 等独立报告）。
- 使用同一安装的 CLI，先用 `thunderctl service status` 核对运行实例、安装位置与端口，再用 `thunderctl health` 确认存活状态及 `dispatch_enabled` 开关。健康接口不证明服务身份。

---

## 3. Platform Integration / 各平台接入说明

Keep `skills/thunderctl/SKILL.md` as the single source of truth. Refer to your tool's own configuration mechanism rather than assuming fixed user-home paths:

建议始终以仓库内的 `skills/thunderctl/SKILL.md` 为单一真值来源，并按各工具当前支持的方式接入，避免硬编码未验证的用户目录路径：

### Claude Code

- **Project-local usage / 项目内接入：** Point Claude Code to `skills/thunderctl/SKILL.md` (for example by copying or linking the `skills/thunderctl` directory into the project's or user's configured Claude skills location, or referencing `skills/thunderctl/SKILL.md` and `docs/api.md` from the project instructions).
- **Guardrails / 约束提示：** Require confirmation before `add` or `serve --enable-dispatch`, and ensure command-output rules forbid printing `config.json`.

### Codex

- **Skill attachment / 技能挂载：** Register or copy the `skills/thunderctl` folder (containing `SKILL.md`) into Codex's configured skills directory, or instruct Codex in your repository `AGENTS.md` to read `skills/thunderctl/SKILL.md` before calling `thunderctl`.
- **Execution scope / 执行范围：** Prefer the CLI (`thunderctl` or `python3 -B -m thunderctl`) for `doctor`, `health`, `inspect`, `request`, `reconcile`, and `status` so tokens stay inside the CLI process rather than shell command arguments.

### Antigravity

- **Skill loading / 技能加载：** Add `skills/thunderctl/SKILL.md` to Antigravity's configured skill set (or reference `skills/thunderctl/SKILL.md` and `docs/api.md` directly in workspace rules).
- **Approval boundaries / 审批边界：** Treat `doctor`, `health`, `inspect`, `request`, and `status` as read-only checks; keep `add`, `serve --enable-dispatch`, and `recover --apply` behind explicit user approval.

---

## 4. Safe CLI & HTTP Examples (Synthetic) / 安全 CLI 与 HTTP 示例

By default all CLI commands (except `--help` and `--version`) emit JSON with `"schema_version": 1`. Examples below use synthetic values (`/example/storage/Downloads`, `./synthetic-example.torrent`, `req-example-001`, `127.0.0.1:18767`).

除 `--help` 与 `--version` 外，所有 CLI 命令默认向标准输出打印含 `"schema_version": 1` 的 JSON。以下示例均为合成占位值。

### CLI Workflow / CLI 示例

```sh
# 1. Verify local config and pinned roots; review other fields separately
thunderctl doctor

# 2. Verify loopback server liveness and dispatch_enabled
thunderctl health

# 3. Inspect local BitTorrent v1 .torrent (<= 1 MiB)
thunderctl inspect ./synthetic-example.torrent

# 4. Enqueue ONLY with explicit user authorization
thunderctl add ./synthetic-example.torrent \
  --dir /example/storage/Downloads \
  --key req-example-001

# 5. Query receipt / read-only reconcile / query adapter status
thunderctl request 0123456789abcdef0123456789abcdef
thunderctl reconcile 0123456789abcdef0123456789abcdef
thunderctl status 1001
```

Stopped-server maintenance (only when `serve` is stopped; default account state only):

停服维护命令（仅限 `serve` 已停止且使用默认账户状态目录时）：

```sh
# Preview preference recovery without modifying preferences
thunderctl recover

# Single read-only reconciliation against vendor snapshot without starting a worker
thunderctl reconcile 0123456789abcdef0123456789abcdef --standalone
```

### Loopback HTTP Examples / 本地回环 HTTP 示例

- Loopback only (`127.0.0.1:18767`), `Host` must be `127.0.0.1:<port>` or `localhost:<port>`, and no `Origin` header may be sent (`403` otherwise).
- All endpoints except `GET /v1/health` require `Authorization: Bearer <token>`. Never print or log `<token>`.
- 仅限回环地址（`127.0.0.1:18767`），`Host` 须为 `127.0.0.1:<port>` 或 `localhost:<port>`，且不得携带 `Origin` 请求头。除 `GET /v1/health` 外均须提供 `Authorization: Bearer <token>`，严禁记录或打印真实令牌。

```sh
curl -q --noproxy '*' -fsS http://127.0.0.1:18767/v1/health
```

Prefer the CLI for authenticated operations. Never put credentials or torrent bytes in command arguments. For an embedded client with an in-memory private configuration / 鉴权优先用 CLI，不把令牌或种子放在命令行。以下示例仅供已在内存加载私密配置的本地客户端：

```python
import http.client
import json

def receipt(cfg, request_id):
    import re
    if not re.fullmatch('[0-9a-f]{32}', request_id):
        raise ValueError('invalid request ID')
    conn = http.client.HTTPConnection('127.0.0.1', cfg['port'], timeout=5)
    try:
        conn.request('GET', '/v1/requests/' + request_id,
                     headers={'Authorization': 'Bearer ' + cfg['token']})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError('receipt unavailable')
        return json.loads(response.read(65536))
    finally:
        conn.close()
```
