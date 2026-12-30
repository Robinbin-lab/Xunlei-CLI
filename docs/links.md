# Experimental links / 实验性直链

Keep link dispatch disabled. A magnet trial returned `unknown`; ED2K dispatch remains untested. Use only trusted, lawful material. Never put a URL in argv, a key, an issue or a log. Link text is stored in the private queue database, **not encrypted**. Do not downgrade a state containing links; preserve an independent pre-upgrade snapshot.

请保持直链派发关闭。磁力实测返回 `unknown`，ED2K 未实测派发。仅使用可信、合法的自备资源。原文保存在本机私有队列中，**不加密**。不要将链接放进参数、请求键、工单或日志。保留升级前快照，不要用旧版打开含直链的队列。

Thunder can also change `LastSavePath` after input. Stop on a follow-up dialog; do not confirm or resend. Check both directories. New journals allow `recover --apply` to restore the previous recent path only when the current value equals the test destination and the fixed directory is unchanged. Legacy journals lack that evidence. This fix still needs live verification.

输入后迅雷还可能改写最近保存目录 `LastSavePath`。出现后续弹窗就停止，不确认、不重发。核对固定目录与最近目录。新版日志支持 `recover --apply`，仅在固定目录未变、最近目录仍精确等于本次落点时恢复最近目录。旧日志缺少该证据。修复仍待实机复验。

When reading existing Thunder tasks only, an optional AICH `h=` field and omitted final slash are recognized. This does not change what `add-link` accepts.

仅读取迅雷已有任务时，兼容可选的 AICH `h=` 字段和省略末尾 `/` 的写法。新提交仍使用 `|/` 结尾的无扩展格式。

```sh
# Queue only / 仅入队：use a disposable custom state running serve
thunderctl --state "$SANDBOX" add-link --dir "$EMPTY_TASK_DIR" --key "$UNIQUE_KEY" < "$PRIVATE_INPUT"
```

One ASCII link on stdin ending at EOF, up to 4096 characters. `POST /v1/links` accepts a JSON object with `link`, `directory`, `idempotency_key`. Authentication and receipt semantics match [v1](api.md). Magnet: one v1 `xt` (40 hex or 32 base32), optional positive byte count `xl`, optional `dn` only. ED2K: single file with name, size and 32 hex hash, no extensions. Percent-encode UTF-8 names; no paths or nested escaping. Sizes are declarations, **not** independently verified limits; remote content cannot be inspected ahead of time. Only for magnets missing `xl`, provide a conservative positive integer `--reserve-bytes` (HTTP `reserve_bytes`). ED2K releases budget only on an exact live task ID, hash, directory and size match with type 2, state 3 and positive finish time. This is a client report, not file verification.

标准输入一条 ASCII 链接，最多 4096 字符，读至 EOF。HTTP 字段及鉴权见 [v1](api.md)。磁力仅接受单个 v1 `xt`、可选正字节数 `xl` 和可选 `dn`，不接受 tracker。ED2K 仅接受单文件名、大小、32 位十六进制哈希，无扩展。非 ASCII 文件名用 UTF-8 百分号编码，不允许路径或二次转义。声明大小只用于预算，不是下载上限，无法预检远端内容。仅缺少 `xl` 的磁力必须传 `--reserve-bytes`（HTTP `reserve_bytes`，正整数），无法估算则不要提交。ED2K 仅在非回收任务 ID、哈希、目录、大小一致且 type=2、state=3、完成时间为正时释放预留；这不是文件校验。

Dispatch requires **both** `serve --enable-dispatch --enable-links` on the default account state and an isolated, authorized setup. Without link permission a dispatching server rejects new links; an existing link at the FIFO head stops the worker. Queue-only mode accepts links but never sends. The helper requires Accessibility access, an unlocked console, the supported running app in the background and fixed-directory mode. It can open a window and Thunder may take focus. It restores `specifySavePath` before binding input. A verified pre-input block fails the request; ambiguous outcomes stop dispatch. On interruption, stop the service, check `recover` and compare the original fixed directory manually. A mismatch is a conflict: no automatic rewrite. Clear only a verified restored journal, then reconcile once. Never repeat the action.

真实派发仅限单独授权的隔离机、账户默认状态，必须同时启用上述两个开关。仅启用普通派发时拒收新直链，存量直链排到队首会停止工作进程。仅入队模式绝不投递。助手依赖辅助功能权限、解锁会话、后台运行的受支持迅雷和固定目录模式。可能打开窗口，迅雷可能自行抢焦点。写入资源前先恢复固定目录。明确未输入则失败，结果不明则停止派发。中断后停服检查 `recover`，人工核对固定目录；有冲突不自动改写。只清理已核实恢复的日志，再按请求 ID 对账一次，不重投。

After correcting the cause, use `retry-link ID --key NEW_KEY` only for a proven unsent `failed` link. Same destination and payload, one successor per failed request. Never retry `unknown`.

排除原因后，仅对明确未投递的 `failed` 直链使用 `retry-link ID --key NEW_KEY`，原目录、原链接、原预算，每次失败仅允许一个后继请求。`unknown` 不可重试。

## Isolated acceptance / 隔离验收（未执行）

Follow [the isolation checklist](acceptance.md) first. With separate self-generated samples verify: denied permission and prefilled form cause no input; directory restores before binding; each successful action yields one new matching task ID and exact path; ED2K size matches; interruption blocks replay across restart. Stop on any mismatch. Record only redacted counts and outcomes.

先满足[隔离清单](acceptance.md)。分别用自制样本验证拒权和已有输入时不写入、绑定前恢复偏好、每次成功只有一个身份和目录匹配的新任务、ED2K 大小一致、中断重启不重发。任何偏差立即停止，只记录脱敏计数与结果。
