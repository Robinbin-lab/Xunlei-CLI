# thunderctl

[English](README.md) · [上手教程](docs/tutorial.md) · [HTTP API](docs/api.md) · [Agent 接入](docs/agent-guide.md)

**用命令行、脚本或 AI Agent 控制 macOS 迅雷。** 提交你自己的种子，拿到可追踪的请求 ID，再核对迅雷是否真的建了任务。无需让 Agent 操作窗口。

> `0.1.0.dev0` 是非官方开发预览，未通过真实迅雷验收。派发仅面向已运行的迅雷 **5.80.8（66675）** 和已解锁的本机会话。尚无 Homebrew 发布，未授予开源许可。请勿替换日用控制器。

## 先试一次，不启动迅雷

只需 Python 3.9+，在源码目录执行，无需安装：

```sh
python3 -B -m thunderctl --text demo
```

看到 `simulation: yes`、`queued` → `confirmed` 和 `simulated tasks: 1`，说明同键提交两次只建了一个模拟任务。演示使用临时队列，不读用户配置、不联网、不启服务或原生助手，不能证明迅雷实机兼容。

## 在 macOS 上安装

完整安装还需要 Xcode 命令行工具。在源码目录执行：

```sh
make install PREFIX="$HOME/.local"
"$HOME/.local/bin/thunderctl" --version
"$HOME/.local/bin/thunderctl" --help
```

安装会编译三个原生助手，不启动服务、不注册 LaunchAgent。已有同名工具时换用独立前缀。随后按[仅入队教程](docs/tutorial.md)用合成样本走完检查、入队和查询，不需要真实资源。

## 如何读回执

用 `thunderctl wait ID --timeout 30` 等待建单，不等下载完成。提交后没收到请求 ID 时，用 `thunderctl lookup --key ORIGINAL_KEY` 按原键查一次。查不到也不能据此重投。脚本请看[退出码说明](docs/agent-guide.md)。

例如，`add` 成功后可能收到以下回执（示意）：

```json
{"ok":true,"schema_version":1,"request_id":"0123456789abcdef0123456789abcdef","state":"queued","task_id":null,"reused":false}
```

- `queued`：请求已持久保存，尚未确认建单。用 `request ID` 查本地回执，别把请求 ID 当成迅雷任务 ID。
- `confirmed`：已关联迅雷任务，不代表下载完成。用 `status TASK_ID` 查官方任务状态，需要启用派发的服务。
- `unknown`：结果不明，队列暂停派发。保存请求 ID，按[停服维护](docs/maintenance.md)核对一次。超时或异常时也不要自动重投或换键。

## 控制范围

- 支持自备合法 BT v1 `.torrent`（最多 1 MiB，整包）。不支持 v2 或混合种子。[需预留容量的磁力链接与 ED2K](docs/links.md) 为实验功能，派发需单独开启。资源发现和下载后处理由调用方负责。
- `serve` 仅在前台监听 `127.0.0.1`（默认 `18767`），默认只收单。自定义状态目录不能派发。默认账户状态下显式开启派发会处理积压请求，临时修改迅雷偏好并尝试恢复。禁止多个控制器共同操作迅雷。
- CLI 默认输出 JSON，人工诊断可用 `thunderctl --text doctor`。本地配置正常不等于服务在线或允许派发。除健康检查外，API 都需要 Bearer 令牌。

## 卸载与开发

先停止前台服务，再从源码目录运行 `make uninstall PREFIX="$HOME/.local"`，前缀与安装时一致。卸载保留状态目录（默认 `~/Library/Application Support/thunderctl-public`）。它含令牌、种子和回执，放在下载根目录之外，不要上传或附在问题报告中。

完整克隆中运行 `python3 -B -m unittest discover -s tests` 进行离线测试。另见 [Agent Skill](skills/thunderctl/SKILL.md) · [隔离实机验收](docs/acceptance.md) · [发布检查](docs/beta.md)。
