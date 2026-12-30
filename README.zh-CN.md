# thunderctl

[English](README.md) · [部署与配置](docs/deployment.md) · [HTTP API](docs/api.md) · [AI Agent 接入](docs/agent-guide.md)

**用命令行、本机 HTTP API 或 AI Agent 控制 macOS 迅雷。** 提交种子后，凭回执核对迅雷是否真的建了任务。使用相同请求键、种子和目录，只会返回原回执。

> **非官方内部 Beta `0.1.0b3`** · 真实派发仅支持已运行的迅雷 **5.80.8（66675）** 和已解锁的本机会话。暂无公开 Homebrew 安装源，[尚未授予开源许可](NOTICE.md)。请勿替换日用控制器。

## 不装软件，先试一次

在源码目录使用 Python 3.9+ 执行：

```sh
python3 -B -m thunderctl --zh demo
```

同一请求提交两次，只创建一个模拟任务：`queued` → `confirmed`。不读现有配置，不联网，也不启动迅雷。

## 安装到 macOS

准备好 Xcode 命令行工具，在可信源码目录执行：

```sh
make install PREFIX="$HOME/.local"
make verify-install PREFIX="$HOME/.local"
ctl="$HOME/.local/bin/thunderctl"
"$ctl" --version
"$ctl" describe add
```

安装不会启动服务。Agent 不装 Skill 也可以用 `describe` 查询参数和操作风险，不会提交任务。默认输出 JSON；人工查看可在子命令前加 `--zh`。

- **第一次用**：先[配置下载目录并启动仅收单服务](docs/deployment.md)，再按[教程](docs/tutorial.md)提交合成样本。API 只监听 `127.0.0.1`，除健康检查外均需令牌。
- **支持的输入**：自备合法 BT v1 种子（不超过 1 MiB，整包下载）。[磁力和 ED2K](docs/links.md) 为实验功能，真实派发需另行开启。
- **怎么看回执**：`queued` 只是入队，`confirmed` 表示已关联迅雷任务，不代表下载完成。遇到 `unknown`，按[维护指南](docs/maintenance.md)核对一次，不自动重投。

[升级、备份与卸载](docs/deployment.md) · [版本说明](docs/release-notes.md) · [安全政策](SECURITY.md) · [贡献说明](CONTRIBUTING.md)
