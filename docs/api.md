# `thunderctl` HTTP API & Agent Protocol / 接口与 Agent 协议

> **Target / 支持目标:** Running, unlocked Thunder `5.80.8` (build `66675`) on macOS (full acceptance pending).
> **Scope / 适用范围:** Unofficial local tool. Use your own lawful BitTorrent v1 `.torrent` files (`<= 1 MiB`); [magnet and ED2K](links.md) are experimental. Examples below are synthetic.

---

## 1. Transport, Auth & Security / 传输、鉴权与安全

- **Loopback only / 仅限回环：** Listens on `127.0.0.1:<port>` (default `18767`), with no proxy or redirects.
- **Service mode / 服务模式：** `serve` runs in the foreground, `service start` in the background. Both default to queue-only. Startup at login is optional and never enables delivery. See [deployment](deployment.md). 前后台均默认禁派发；登录启动仅收单，须另行配置。
- **Bearer authentication / 令牌鉴权：** All endpoints **except** `GET /v1/health` require `Authorization: Bearer <token>`.
- **CLI pairing / CLI 实例核对：** Before sending credentials, the Beta 3 CLI checks the held state lock, port, installation, version and run ID across connection setup. Use the same installation for client and server. Direct HTTP clients must verify the endpoint independently. CLI 在连接前后核对同一运行实例，不能用旧版服务或另一安装前缀；直接接入 HTTP 的客户端需自行确认服务身份。
- **Do not log tokens / 严禁记录令牌：** The token is stored in `config.json` (`0600`) inside the state directory (`0700`, default `~/Library/Application Support/thunderctl-public`). Never log, echo, or persist the bearer token in agent transcripts or external outputs.
- **Single controller / 单控制器约束：** Never run multiple controllers in parallel against the same state directory or Thunder instance.
- **Temporary preference restoration / 临时偏好恢复：** Explicit delivery temporarily sets and restores saved Thunder preferences.

---

## 2. Response Envelope / 统一响应格式

`POST /v1/lookup` (authenticated, read-only): send `{"idempotency_key":"tutorial-001"}` as JSON, not in the URL. Returns 200 with the original receipt or 404 if not found. No enqueue, adapter call or reconciliation. A match identifies the recorded key, not a new submission or proof of payload equality. `wait` uses existing `GET /v1/requests/{id}` calls only.

`POST /v1/lookup` 需鉴权，键仅放在 JSON 正文中。200 返回原键对应回执，404 未查到。只查本地队列，不入队、不调用迅雷、不同步对账。命中不能证明新建或载荷相同，未命中不能证明未投递。`wait` 只查询已有请求接口。

- **Success / 成功：** Top-level JSON object contains `"ok": true` and `"schema_version": 1` alongside receipt, health, or status fields.
- **Error / 错误：** `{"ok": false, "schema_version": 1, "error": "<message>"}` (filesystem paths are omitted from error responses).

---

## 3. Endpoints (Synthetic Examples) / 接口列表（合成示例）

### `POST /v1/requests/{request_id}/redownload`

Experimental. Requires a live adapter. Send `{"idempotency_key":"unique-operation-key","preview":true}` first. No enqueue on preview (default, 200); **only explicit `preview:false` submits** (202). Only a settled `confirmed` or `failed` request may have one explicit successor in the original empty directory. A new torrent may be supplied as `torrent_base64` for a torrent parent only. Links require link dispatch support. Recheck the current snapshot at admission and before dispatch; never retry an ambiguous delivery. Old reservations can conservatively reduce available capacity.

实验接口：仅限用户明确要求重下。默认预检不入队，显式传 `preview:false` 才提交。只允许同一空目录，已确认或已失败的原请求最多一个后继。BT 可提供新种子，直链不允许替换。预检不保证派发，仍须核实新任务回执。

### `GET /v1/health`

No authentication required. Reports liveness and whether dispatch is enabled.
无需鉴权。返回服务存活状态与派发开关状态。

```json
{
  "ok": true,
  "schema_version": 1,
  "dispatch_enabled": false
}
```

### `POST /v1/links`

Experimental / 实验性：[input, consent and safety limits / 输入与派发限制](links.md).
Send `link`, `directory`, `idempotency_key` as strings. Include a positive integer `reserve_bytes` only and always for a magnet without `xl`. 无大小磁力必须额外声明预留字节数，其他输入禁止该字段。 Same 202 receipt, lookup and reconciliation endpoints as torrents. A dispatching server without link permission returns 503.

### `POST /v1/links/{request_id}/retry`

Only for an unsent `failed` link. Body: `idempotency_key` (new string) only. Same 202 semantics. One successor per original; replay the same key only to retrieve that successor. No change of destination, budget or link. No retries for unknown outcomes.

仅明确未投递的失败直链可用。只传新键，原请求最多一个后继，同键复用；不改目录、预算或链接。结果不明禁止重试。

### `POST /v1/requests`

Requires `Authorization: Bearer <token>`. Accepts **exact** JSON fields:
需要 Bearer 鉴权。请求体必须仅包含以下精确字段：

```json
{
  "torrent_base64": "ZDEwOmNyZWF0ZWQgYnk...",
  "directory": "/example/storage/Downloads",
  "idempotency_key": "req-example-001"
}
```

- `torrent_base64`: Base64-encoded BitTorrent v1 `.torrent` (`<= 1 MiB`).
- `directory`: Absolute target path validated against pinned roots and available space.
- `idempotency_key`: Caller-supplied idempotency key.

Response (`202 Accepted`):

```json
{
  "ok": true,
  "schema_version": 1,
  "request_id": "0123456789abcdef0123456789abcdef",
  "state": "queued",
  "task_id": null,
  "reused": false
}
```

Receipts omit hashes, filenames and host paths. Same key + same bytes + same directory returns `reused: true`; conflicting reuse returns HTTP 400. POST requires `Content-Type: application/json` and a body of at most 2 MiB. Base64 above is abbreviated. Use an empty, dedicated subdirectory (absolute path up to 245 UTF-8 bytes).

同键、同内容、同落点才复用，冲突返回 400。POST 需 JSON，最大 2 MiB；示例省略了部分 Base64。每项独占一个空子目录，绝对路径最多 245 个 UTF-8 字节。

Queue-only mode persists requests but disables live task status and reconciliation (503). Dispatching existing work requires `--accept-backlog` after review. `unknown` blocks the queue. `confirmed` means correlated, not downloaded.

默认模式仍会持久收单，迅雷任务状态查询和对账返回 503，本地回执仍可查。派发积压须复核并显式加 `--accept-backlog`。`unknown` 阻塞后续派发，`confirmed` 不代表下载完成。

### `GET /v1/requests/{id}`

Requires `Authorization: Bearer <token>`. Returns the current persisted receipt for `request_id`.
需要 Bearer 鉴权。返回指定 `request_id` 的当前持久化回执。

```json
{
  "ok": true,
  "schema_version": 1,
  "request_id": "0123456789abcdef0123456789abcdef",
  "state": "confirmed",
  "task_id": 1001
}
```

### `POST /v1/requests/{id}/reconcile`

Requires `Authorization: Bearer <token>`. Accepts `{}`.
需要 Bearer 鉴权。请求体为 `{}`。

Reads Thunder's current snapshot (`snapshot()`) in read-only mode to correlate the request and update queue state. **Does not resend or re-deliver.**
以只读方式读取迅雷当前快照（`snapshot()`）进行关联并更新队列状态。**绝不重发或重新投递。**

```json
{
  "ok": true,
  "schema_version": 1,
  "request_id": "0123456789abcdef0123456789abcdef",
  "state": "confirmed",
  "task_id": 1001
}
```

### `GET /v1/status/{task_id}`

Requires `Authorization: Bearer <token>`. Queries the integer `task_id` from the Thunder adapter.
需要 Bearer 鉴权。向迅雷适配器查询整数 `task_id` 的状态。

```json
{
  "ok": true,
  "schema_version": 1,
  "task_id": 1001,
  "raw_state": 0
}
```

---

## 4. Agent Protocol & Error Handling / Agent 协议与异常处理

1. **Receipt states / 回执状态：**
   - `queued`: Accepted and waiting for `tick` when dispatch is enabled.
   - `unknown`: Delivery outcome could not be confirmed immediately; requires reconciliation.
   - `confirmed`: Correlated via a unique new `task_id` together with exact `btih` and `directory`.
   - `failed`: Validation or delivery failed deterministically.
2. **Never auto-resend on exception or `unknown` / 异常与 `unknown` 禁止自动重发：**
   - If `POST /v1/requests` fails with a transport error or timeout, **do not** resend. Use the known `request_id` or `POST /v1/lookup` with the original key once. A miss does not prove non-delivery.
   - If a receipt enters `unknown`, **never** re-enqueue or re-deliver automatically. Call `POST /v1/requests/{id}/reconcile` (or `thunderctl reconcile <ID>`) to read Thunder's snapshot and resolve correlation safely.
3. **One operation per tick / 单步派发：** When `--enable-dispatch` is active, each queue tick executes at most one queued operation.
4. **Admission / 入队：** A non-failed receipt claims its BTIH and directory, even after confirmation. A new key cannot override that claim (400). Only the account default state permits dispatch. 非失败请求独占哈希和目录，确认后仍然有效；更换键不能绕过限制。仅账户默认状态目录允许派发。

---

## 5. CLI Reference / CLI 命令参考

Global options / 全局参数: `--state PATH`, `--version`, `--text` or `--zh` (before command / 放在命令前；默认 JSON)。Use `describe COMMAND` for the complete installed contract. 部署与配置只通过本地 CLI 管理，不提供 HTTP 管理接口。

`thunderctl --text doctor` checks config and pinned roots without a write probe. `ok` means local setup only. Review all hints, `service_online` and `dispatch_enabled` (null if unverified). No task DB, preference access or automatic launch. Health is unauthenticated and does not prove service identity. `config` and `init` show private paths; do not paste them into tickets.

`doctor` 只读检查配置、原卷和访问权限，不试写，不保证实际写入成功。`ok` 不代表迅雷或派发就绪；分别查看版本、会话、旧控制器、恢复日志和服务提示。无法核实派发时为 null。健康端点不验证服务身份。配置输出含路径，不外传。

| CLI Command | Description / 说明 |
|---|---|
| `init [--root PATH] [--port N]` | Prompt on TTY only; automation must supply `--root` / 交互输入已有绝对目录，非交互必填；不覆盖配置 |
| `doctor` | Read-only diagnostics / 只读诊断 |
| `config [--check]` | Show roots and port or validate privately / 查看根目录和端口或检查目录可用性 |
| `config --port N` / `--add-root PATH` / `--remove-root PATH` / `--rotate-token` | One setting per invocation, while stopped / 停服后每次改一项 |
| `service status` / `service pending` | Local process and queue checks / 查看服务、积压和未确认请求；明细含本机路径 |
| `service start` / `stop` / `restart` | Background worker; restart is queue-only / 后台启停，重启只收单 |
| `service install` / `service uninstall` | Manage next-login startup, not the application / 仅管理下次登录启动 |
| `serve` | Foreground. Like `service start`, requires explicit `--enable-dispatch` and, with queued work, `--accept-backlog` / 前台运行；派发积压须明确确认 |
| `backup [--verify] DIR` | Save stopped state or verify a private snapshot / 停服备份或独立校验 |
| `restore DIR --to PATH --port N` | Restore into a new isolated state with a fresh token / 新目录隔离恢复，不启服务 |
| `health` | Query `GET /v1/health` / 查询服务健康状态 |
| `add FILE --dir ABS --key KEY` | Submit local v1 `.torrent` (`<= 1 MiB`) / 提交本地 v1 种子 |
| `request ID` | Query `GET /v1/requests/{id}` / 查询请求回执 |
| `reconcile ID` | Call `POST /v1/requests/{id}/reconcile` / 只读核对请求 |
| `reconcile ID --standalone` | With server stopped, read the vendor snapshot once and update only the local receipt / 停服后单次对账，不派发 |
| `recover [--apply]` | With server stopped, preview or explicitly restore preferences / 停服后预览，显式指定 `--apply` 才恢复偏好 |
| `status TASK_ID` | Query `GET /v1/status/{task_id}` / 查询任务状态 |
| `inspect FILE` | Locally validate v1 `.torrent` (`<= 1 MiB`) and output `btih` and `total_size` / 本地校验种子 |
