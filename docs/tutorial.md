# Your first receipt · 第一次取得回执

[Install from source](../README.md) · [源码安装](../README.zh-CN.md) · [API](api.md)

This demo uses a one-byte synthetic sample, a private temporary state and a separate port. It writes a real local queue entry but cannot dispatch to Thunder. Use the installed binary in both terminals; adjust the prefix if needed. Stop at any error.

用一字节合成样本、独立临时状态和空闲端口演示。会真实写入临时队列，但自定义状态不能派发给迅雷。两个终端都用同一安装前缀，遇错即停。

## 1 · Terminal A — inspect and initialize / 检查样本并初始化

```sh
ctl="$HOME/.local/bin/thunderctl"
demo=$(python3 -c 'import pathlib,tempfile; print(pathlib.Path(tempfile.mkdtemp()).resolve())')
printf 'demo=%s\n' "$demo"
mkdir -p "${demo:?}/root/task-001"
python3 - "$demo/sample.torrent" <<'PY'
import hashlib, sys
with open(sys.argv[1], 'xb') as f:
    f.write(b'd4:infod6:lengthi1e4:name4:demo12:piece lengthi16384e6:pieces20:'
            + hashlib.sha1(b'x').digest() + b'ee')
PY
"$ctl" inspect "$demo/sample.torrent"
"$ctl" --state "$demo/state" init --root "$demo/root" --port 19767
```

Expect `total_size: 1` and successful initialization. Keep the printed directory private. `inspect` checks metadata, not the contents of any download.

确认 `total_size` 为 `1` 且初始化成功。记下临时目录，不对外分享。`inspect` 仅检查元数据，不验证下载内容。

## 2 · Terminal A — start queue only / 启动仅收单服务

```sh
"$ctl" --state "$demo/state" serve
```

Keep this process running. Require `event: listening`, port `19767` and `dispatch_enabled: false`. If the port is busy, stop here; choose another free port with `"$ctl" --state "$demo/state" config --port 19768` while stopped, then start again. Never enable dispatch for this demo.

保持前台运行。确认 `listening`、端口和关闭派发三项；端口占用就停下，在停服时用上面的 `config` 命令选其他空闲端口再启动。不要开启派发。

## 3 · Terminal B — check the service / 核对服务

Replace the placeholder with the absolute directory from A. 把占位符换成 A 输出的临时目录绝对路径。

```sh
ctl="$HOME/.local/bin/thunderctl"
demo='<DEMO_DIR>'
"$ctl" --state "$demo/state" health
```

Require `ok: true` and `dispatch_enabled: false`. Health is unauthenticated: if A exited or did not bind the expected port, do not submit anything.

确认 `ok` 为真且派发关闭。健康检查不鉴权，不能证明服务身份。如果 A 已退出或监听端口不符，不要提交。

## 4 · Terminal B — enqueue and look up / 入队并查询

```sh
"$ctl" --state "$demo/state" add "$demo/sample.torrent" \
  --dir "$demo/root/task-001" --key tutorial-001
```

Expect `queued`, `task_id: null` and `reused: false`. Substitute the returned `request_id` below. 不会生成迅雷任务 ID；将下方占位符替换为回执中的 `request_id`。

```sh
"$ctl" --state "$demo/state" request '<REQUEST_ID>'
"$ctl" --state "$demo/state" lookup --key tutorial-001
```

The receipt should still say `queued`. Identical key, bytes and directory reuse one request; changing the payload under that key is a conflict. Never resend automatically after an error or timeout. `status` and `reconcile` are unavailable in this mode.

查询仍应为 `queued`。同键、同内容和同目录复用同一请求；同键改内容或目录会冲突。报错或超时不自动重投。本模式不能用 `status` 和 `reconcile`。

## 5 · Terminal A — stop / 停服

Press **Ctrl+C**. State persists until removed. After checking the exact temporary path, discard only this demo directory. Never share the token or copy this queue into a live state.

按 **Ctrl+C** 停服。状态不会随停服消失。核实临时路径后可手动清理本次演示目录；不要分享令牌或将队列复制到正式环境。
