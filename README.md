# Xunlei CLI

简体中文 · [English](README.en.md) · Beta `0.1.0b3`

**让命令行、脚本和 AI Agent 都能控制 macOS 迅雷。**

`thunderctl` 是一款非官方的迅雷自动化控制工具。无需手动操作迅雷窗口，即可提交下载任务、指定保存目录、查询任务状态，并接入自己的自动化工作流。

## 功能特性

- **下载管理**：支持 BT v1 种子，[磁力链接和 ED2K](docs/links.md) 为实验功能。
- **自动化控制**：提供命令行和本机 HTTP API，默认输出 JSON。
- **AI Agent 接入**：内置命令发现功能，无需额外安装 Skill。
- **可靠提交**：持久化任务队列，防止重复提交，可凭回执核对迅雷是否已建单。
- **本地运行**：支持后台服务、可选登录自启、多下载目录和配置备份。

## 快速开始

需要 macOS、Python 3.9+ 和 Xcode 命令行工具。只想试用？在源码目录运行 `python3 -B -m thunderctl --zh demo`，无需安装或启动迅雷。

**1. 安装** · 在源码目录执行：

```bash
make install PREFIX="$HOME/.local"
export PATH="$HOME/.local/bin:$PATH"
```

**2. 初始化配置** · 按中文提示输入已有、可写的下载根目录的绝对路径。

```bash
thunderctl --zh init
```

**3. 启动服务**

```bash
thunderctl service start
thunderctl service status
```

> 默认只保存请求，不会交给迅雷下载。真实派发需按[部署指南](docs/deployment.md)单独开启。请在隔离环境测试，不要替换日用控制器。

## 使用示例

假设下载根目录为 `~/Downloads`。将 `example.torrent` 换成你有权下载的种子，为任务指定独立的空目录。

```bash
# 检查运行环境，解析种子
thunderctl --zh doctor
thunderctl inspect example.torrent

# 提交请求，按相同的请求键查询回执
thunderctl add example.torrent \
  --dir "$HOME/Downloads/example" \
  --key example-001
thunderctl lookup --key example-001
```

`queued` 表示已入队，`confirmed` 表示已关联迅雷任务，不代表下载完成。开启真实派发后，可用 `thunderctl status 1001` 查询任务状态，将 `1001` 换成回执里的 `task_id`。遇到 `unknown`，请[核对一次](docs/maintenance.md)，不要重复提交。

## AI Agent 接入

安装后，可以直接告诉你的 AI 助手：

> 使用 thunderctl 检查迅雷运行状态，并将我提供的种子下载到指定目录。

Agent 可以运行 `thunderctl describe` 查看可用命令，或用 `thunderctl describe add` 查询参数和操作风险。这两条命令都不会提交任务。

## 文档

[部署与配置](docs/deployment.md) · [入门教程](docs/tutorial.md) · [HTTP API](docs/api.md) · [AI Agent 接入](docs/agent-guide.md) · [版本记录](docs/release-notes.md)

## 免责声明

本项目与迅雷官方无关。当前 Beta 仅适配已运行的 macOS 迅雷 **5.80.8（66675）**，真实派发要求本机会话已解锁。请仅用于合法授权的资源。[暂未授予开源许可](NOTICE.md)。
