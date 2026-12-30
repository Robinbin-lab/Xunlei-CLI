# thunderctl

[简体中文](README.zh-CN.md) · [Deployment](docs/deployment.md) · [HTTP API](docs/api.md) · [AI agents](docs/agent-guide.md)

**An unofficial CLI and local HTTP API for Xunlei (Thunder) on macOS.** Submit a torrent from a script or AI agent, keep the receipt, and check whether Thunder created a task. Reusing the same key, torrent and directory returns the original receipt instead of creating a duplicate.

> **Private Beta `0.1.0b3`** · Real delivery targets Thunder **5.80.8 (66675)** in an unlocked local session. No public Homebrew tap or [open-source license](NOTICE.md) yet. Do not replace a working controller.

## Try it offline

From the source directory, with Python 3.9+:

```sh
python3 -B -m thunderctl --text demo
```

Two submissions, one simulated task: `queued` → `confirmed`. No installation, configuration, network or running Thunder required.

## Install on macOS

With Xcode Command Line Tools installed, run in a trusted source directory:

```sh
make install PREFIX="$HOME/.local"
make verify-install PREFIX="$HOME/.local"
ctl="$HOME/.local/bin/thunderctl"
"$ctl" --version
"$ctl" describe add
```

Installation starts nothing. `describe` explains the command to an agent without submitting a request. The CLI returns JSON by default; use `--text` or `--zh` before a command for human diagnostics.

- **First run:** [Configure a download root and start a queue-only service](docs/deployment.md), then [try a synthetic torrent](docs/tutorial.md). The API listens only on `127.0.0.1` and requires a bearer token except for health.
- **Inputs:** Bring your own lawful BitTorrent v1 file (≤ 1 MiB, whole torrent). [Magnet and ED2K](docs/links.md) delivery is experimental and separately enabled.
- **Receipts:** `queued` means saved, `confirmed` means a task was matched, not downloaded. On `unknown`, [reconcile once](docs/maintenance.md). Never resubmit automatically.

[Upgrade, backup & uninstall](docs/deployment.md) · [Release notes](docs/release-notes.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md)
