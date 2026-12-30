# Xunlei CLI

[简体中文](README.md) · English · Beta `0.1.0b3`

**Control Xunlei (Thunder) on macOS from the command line, scripts or AI agents.**

`thunderctl` is an unofficial automation tool for Thunder. Submit a download, choose its destination and check its status without manually operating the app window.

## Features

- **Downloads:** Submit BitTorrent v1 files. [Magnet and ED2K links](docs/links.md) are experimental.
- **Automation:** Use the CLI or local HTTP API. Both return JSON by default.
- **AI agents:** Discover commands and arguments without installing a separate skill.
- **Reliable submissions:** A persistent queue prevents duplicate requests. Receipts tell you whether Thunder has a matching task.
- **Local operation:** Run in the background, optionally start at login, configure multiple download roots and back up your settings.

## Quick start

Requires macOS, Python 3.9+ and Xcode Command Line Tools. To try it offline, run `python3 -B -m thunderctl --text demo` from the source directory. No installation or running Thunder required.

**1. Install** from the source directory:

```bash
make install PREFIX="$HOME/.local"
export PATH="$HOME/.local/bin:$PATH"
```

**2. Configure** the absolute path to an existing, writable download root at the prompt:

```bash
thunderctl init
```

**3. Start the service**

```bash
thunderctl service start
thunderctl service status
```

> The service saves requests but does not send them to Thunder by default. Follow the [deployment guide](docs/deployment.md) to enable dispatch separately. Use an isolated test environment, not your everyday controller.

## Examples

These commands assume `~/Downloads` is your configured root. Replace `example.torrent` with a torrent you have permission to download and choose a dedicated empty directory.

```bash
# Check the environment and inspect a torrent
thunderctl doctor
thunderctl inspect example.torrent

# Queue a request and look up its receipt using the same key
thunderctl add example.torrent \
  --dir "$HOME/Downloads/example" \
  --key example-001
thunderctl lookup --key example-001
```

`queued` means saved. `confirmed` means a task was matched, not that the download finished. With dispatch enabled, use `thunderctl status 1001` to check task status, replacing `1001` with the `task_id` from the receipt. On `unknown`, [reconcile once](docs/maintenance.md) and do not resubmit.

## AI agents

Once installed, try asking your assistant:

> Use thunderctl to check whether Thunder is ready, then download the torrent I provide to the directory I specify.

Agents can run `thunderctl describe` to discover commands or `thunderctl describe add` to inspect arguments and risks. Neither command submits a request.

## Documentation

[Deployment](docs/deployment.md) · [Tutorial](docs/tutorial.md) · [HTTP API](docs/api.md) · [AI agent guide](docs/agent-guide.md) · [Release notes](docs/release-notes.md)

## Disclaimer

This project is not affiliated with Xunlei. This beta targets **Thunder 5.80.8 (66675)** on macOS. Dispatch requires a running app and an unlocked local session. Only download content you are authorized to use. [No open-source license has been granted](NOTICE.md).
