# thunderctl (`0.1.0.dev0`)

[English README](README.md) | [API 与 Agent 协议](docs/api.md)

面向 macOS 的非官方迅雷本地控制工具。

> [!WARNING]
> **候选版本说明与支持边界**
> - **仅支持**在 macOS 上运行且处于**已解锁**状态的 **Thunder 5.80.8 (build 66675)**。
> - 本候选版本（`0.1.0.dev0`）**尚未经过实机与真实迅雷环境验收**。
> - 暂无 Homebrew 发布。

## 运行环境

- **系统：** macOS
- **Python：** 3.9+（仅依赖 Python 标准库）
- **编译工具：** Xcode Command Line Tools（用于将 `native/runtime-helper.m` 与 `native/prefs-helper.m` 编译为 `.build/thunder-runtime-helper` 和 `.build/thunder-prefs-helper`）

## 构建、安装与卸载

```sh
make build
make install PREFIX="$HOME/.local"
# make uninstall PREFIX="$HOME/.local"
```

安装过程不会注册任何后台服务或 `LaunchAgent`，服务仅在显式执行时于前台运行。
将安装前缀下的 `bin` 加入 PATH，或使用绝对路径运行。卸载保留状态目录，包括种子内容和回执。请在下载根目录之外使用独立私有状态目录。

运行 `python3 -B -m unittest discover -s tests` 进行离线测试，无需安装迅雷。另见[维护说明](docs/maintenance.md)。

仅当前用户默认状态目录允许派发，自定义目录只用于离线操作或收单。参见[隔离验收](docs/acceptance.md)。

## 安全与操作约束

- **前台本地服务与派发开关：** `serve` 仅监听本机回环地址 `127.0.0.1`（默认端口 `18767`，不走代理或重定向），且**默认禁用派发**。仅在明确需要投递队列任务时显式传入 `--enable-dispatch`。
- **临时偏好修改与恢复：** 显式投递操作会临时修改已保存的迅雷偏好设置，并在操作完成后恢复原偏好。
- **禁止并行多开控制器：** 不要同时运行多个控制器实例操作同一状态目录或同一迅雷进程。
- **仅限自有合法种子：** 只处理您自有且合法的 BitTorrent v1 `.torrent` 文件（大小不超过 `1 MiB`）。
- **令牌与状态目录保护：** `init` 会创建状态目录（默认 `~/Library/Application Support/thunderctl-public`，权限 `0700`）和 `config.json`（权限 `0600`），保存已固定的根目录、端口与 API 令牌。**严禁在日志、终端记录或外部输出中记录或泄露 API 令牌。**
- **Agent 协议与异常不重发：** 提交请求使用 `idempotency_key` 保持幂等，回执状态包括 `queued`、`unknown`、`confirmed`、`failed`。遇到异常或 `unknown` 状态时**严禁自动重发**，请通过 `reconcile` 进行只读核对。详见 [docs/api.md](docs/api.md)。

## 快速上手（合成示例）

除帮助和版本外，CLI 命令均向标准输出打印 JSON，发生错误时返回非零退出码。安装后可直接运行 `thunderctl`，也可使用 `python3 -B -m thunderctl`。

```sh
# 查看版本
thunderctl --version

# 初始化状态目录并固定存储根目录（可选：--state PATH、--port 18767）
thunderctl init --root /example/storage

# 检查合成 BitTorrent v1 种子（<= 1 MiB）
thunderctl inspect ./synthetic-example.torrent

# 启动前台本地服务（默认禁用派发）
thunderctl serve

# 启动前台本地服务并显式开启派发
# thunderctl serve --enable-dispatch

# 在另一个终端查看服务健康状态与派发开关
thunderctl health

# 提交合成种子到已固定根目录下的绝对路径
thunderctl add ./synthetic-example.torrent \
  --dir /example/storage/Downloads \
  --key req-example-001

# 查询回执、对 unknown 回执进行只读核对、查询任务状态
thunderctl request 0123456789abcdef0123456789abcdef
thunderctl reconcile 0123456789abcdef0123456789abcdef
thunderctl status 1001
```
