# Experimental links / 实验性直链

Keep link dispatch disabled outside authorized tests. One ED2K file and one magnet file passed independent content checks in controlled trials. An earlier unresolved magnet was never resent. Use only trusted, lawful material. Never put a URL in argv, a key, an issue or a log. Link text is stored in the private queue database, **not encrypted**. Preserve an independent pre-upgrade snapshot; do not downgrade a state containing links.

非授权测试请保持直链派发关闭。受控测试中，ED2K、磁力各有一个文件通过独立校验。更早的一条磁力仍未确认，未重发。仅使用可信、合法的自备资源。原文保存在本机私有队列中，**不加密**。不要将链接放进参数、请求键、工单或日志。保留升级前快照，不要用旧版打开含直链的队列。

The helper never interacts with a follow-up window. After a verified press, the worker can still observe the official task. A URL alone is not enough: require a unique new ID, matching identity, exact directory and a valid BT selection or matching ED2K size. The worker clears the journal only after committing the match and verifying the preferences, or on a proven pre-input block with restored preferences. A cleanup conflict stops the worker without undoing a committed receipt. Never resend.

助手不操作后续窗口。已确认按下下载按钮后，即使出现后续窗口，也只观察官方任务。仅有链接不算建单：须有唯一新任务 ID、匹配的资源标识、精确目录，以及有效 BT 选集或匹配的 ED2K 大小。只有保存了匹配回执或明确未输入，且复核偏好已恢复，工作进程才清理日志。清理冲突会停止工作进程，不撤销已保存的回执，不重发。

Thunder can also change `LastSavePath` after input. Check both directories. `recover --apply` can restore the recent path only if the fixed directory is unchanged, the journal has the old value and the current value still equals this request's destination. Recovery does not confirm delivery. A later reconciliation never clears a journal.

输入后迅雷还可能改写最近保存目录 `LastSavePath`。核对固定目录与最近目录。仅当固定目录未变、日志有原值且最近目录仍精确等于本次落点时，`recover --apply` 才能恢复最近目录。恢复不确认建单，事后对账也不会清理日志。

```sh
# Queue only / 仅入队：use a disposable custom state running serve
thunderctl --state "$SANDBOX" add-link --dir "$EMPTY_TASK_DIR" --key "$UNIQUE_KEY" < "$PRIVATE_INPUT"
```

One ASCII link on stdin ending at EOF, up to 4096 characters. `POST /v1/links` accepts a JSON object with `link`, `directory`, `idempotency_key`. Authentication and receipt semantics match [v1](api.md). Percent-encode UTF-8 names; no paths or nested escaping.

标准输入一条 ASCII 链接，最多 4096 字符，读至 EOF。HTTP 字段及鉴权见 [v1](api.md)。非 ASCII 文件名用 UTF-8 百分号编码，不允许路径或二次转义。

- **Magnet / 磁力**: one v1 `xt` (40 hex or 32 base32), optional positive byte count `xl` and optional `dn` only. Supply `--reserve-bytes` (HTTP `reserve_bytes`) only and always when `xl` is absent. This budget is not a download cap. 仅接受一个 v1 `xt`、可选正字节数 `xl` 和可选 `dn`，不接受 tracker。仅缺少 `xl` 时必须提供正整数预算，无法估算则不要提交。预算不是下载上限。
- **ED2K**: single file, size and 32 hex hash. Only one optional AICH field (`h=` + 32 Base32 characters) is accepted and passed through unchanged. The final `|/` is mandatory for submissions, not for reading existing tasks. 仅接受单文件名、大小、32 位十六进制哈希和可选的单个 AICH 字段（`h=` 加 32 个 Base32 字符），原样传递。新提交须以 `|/` 结尾，仅存量读取兼容省略末尾 `/`。
- ED2K releases budget only on an exact live task ID, hash, directory and size match with type 2, state 3 and positive finish time. This is a client report, not file verification. ED2K 仅在非回收任务 ID、哈希、目录、大小一致且 type=2、state=3、完成时间为正时释放预算；这不是文件校验。

Dispatch requires **both** `--enable-dispatch --enable-links` with `serve` or `service start` on the default account state and an isolated, authorized setup. Without link permission a dispatching server rejects new links and refuses to start with queued links. Any backlog requires separate review and `--accept-backlog`. Queue-only mode accepts links but never sends. The helper requires Accessibility access, an unlocked console, the supported running app in the background and fixed-directory mode. It can open a window and Thunder may take focus. It restores `specifySavePath` before binding input. A verified pre-input block fails the request; ambiguous outcomes stop dispatch. On interruption, stop the service, check `recover` and compare the original fixed directory manually. A mismatch is a conflict: no automatic rewrite. Clear only a verified restored journal, then reconcile once. Never repeat the action.

真实派发仅限单独授权的隔离机、账户默认状态，必须同时启用上述两个开关。仅启用普通派发时拒收新直链，如已排队的请求含直链则拒绝启动派发。积压须逐项核对，整批授权后才可加 `--accept-backlog`。仅入队模式绝不投递。助手依赖辅助功能权限、解锁会话、后台运行的受支持迅雷和固定目录模式。可能打开窗口，迅雷可能自行抢焦点。写入资源前先恢复固定目录。明确未输入则失败，结果不明则停止派发。中断后停服检查 `recover`，人工核对固定目录；有冲突不自动改写。只清理已核实恢复的日志，再按请求 ID 对账一次，不重投。

After correcting the cause, use `retry-link ID --key NEW_KEY` only for a proven unsent `failed` link. Same destination and payload, one successor per failed request. Never retry `unknown`.

排除原因后，仅对明确未投递的 `failed` 直链使用 `retry-link ID --key NEW_KEY`，原目录、原链接、原预算，每次失败仅允许一个后继请求。`unknown` 不可重试。

## Isolated acceptance / 隔离验收（未执行）

Follow [the isolation checklist](acceptance.md) first. With separate self-generated samples verify: denied permission and prefilled form cause no input; directory restores before binding; each successful action yields one new matching task ID and exact path; ED2K size matches; interruption blocks replay across restart. Stop on any mismatch. Record only redacted counts and outcomes.

先满足[隔离清单](acceptance.md)。分别用自制样本验证拒权和已有输入时不写入、绑定前恢复偏好、每次成功只有一个身份和目录匹配的新任务、ED2K 大小一致、中断重启不重发。任何偏差立即停止，只记录脱敏计数与结果。
