# thunderctl (`0.1.0.dev0`)

[中文说明](README.zh-CN.md) | [API & Agent Protocol](docs/api.md)

Unofficial local controller for Thunder on macOS.

> [!WARNING]
> **Candidate Notice & Target Scope**
> - Supports **only** a running, **unlocked** **Thunder 5.80.8 (build 66675)** instance on macOS.
> - This candidate (`0.1.0.dev0`) has **not** been live-verified on physical hardware against a real Thunder installation.
> - No Homebrew distribution is provided.

## Requirements

- **OS:** macOS
- **Python:** 3.9+ (standard library only)
- **Toolchain:** Xcode Command Line Tools (compiles `native/runtime-helper.m` and `native/prefs-helper.m` into `.build/thunder-runtime-helper` and `.build/thunder-prefs-helper`)

## Build, Install, and Uninstall

```sh
make build
make install PREFIX="$HOME/.local"
# make uninstall PREFIX="$HOME/.local"
```

No background services or `LaunchAgent` entries are installed. The controller runs strictly in the foreground when invoked.
Add the chosen `bin` directory to PATH or invoke the executable by absolute path. Uninstall preserves state, including torrent bytes and receipts. Use a dedicated private state directory outside the download root.

Run `python3 -B -m unittest discover -s tests` for offline tests. No Thunder installation is needed. See [maintenance notes](docs/maintenance.md).

Only the account default state can dispatch. Custom states are for offline / queue-only use. See [isolated acceptance](docs/acceptance.md).

## Operational & Safety Rules

- **Foreground service & dispatch switch:** `serve` binds only to loopback (`127.0.0.1`, default port `18767`, no proxy or redirects) and keeps **dispatch disabled by default**. Pass `--enable-dispatch` explicitly when you want queued operations delivered.
- **Temporary preference updates:** Explicit delivery operations temporarily modify saved Thunder preferences and restore them after delivery.
- **No parallel controllers:** Never run multiple controller processes concurrently against the same state directory or Thunder instance.
- **Lawful v1 torrents only:** Use only your own lawful BitTorrent v1 `.torrent` files (`<= 1 MiB`).
- **Token & state protection:** `init` creates the state directory (default `~/Library/Application Support/thunderctl-public`, mode `0700`) and `config.json` (mode `0600`) storing pinned roots, port, and the API bearer token. **Never log, commit, or share the API token.**
- **Agent protocol & no auto-resend:** Enqueue requests require an `idempotency_key` and track receipts through `queued`, `unknown`, `confirmed`, and `failed`. On any exception or `unknown` state, **never automatically resend**; inspect or run `reconcile` instead. See [docs/api.md](docs/api.md).

## Quick Start (Synthetic Examples)

Except for help and version, CLI commands emit JSON on stdout and exit nonzero on errors. You can invoke `thunderctl` (when installed) or `python3 -B -m thunderctl`.

```sh
# Show version
thunderctl --version

# Initialize state directory and pin a storage root (optional: --state PATH, --port 18767)
thunderctl init --root /example/storage

# Validate a synthetic BitTorrent v1 file (<= 1 MiB)
thunderctl inspect ./synthetic-example.torrent

# Start foreground HTTP server (dispatch disabled by default)
thunderctl serve

# Start foreground HTTP server with dispatch enabled
# thunderctl serve --enable-dispatch

# In a second terminal, check local server health and dispatch flag
thunderctl health

# Enqueue a synthetic torrent to an absolute directory under a pinned root
thunderctl add ./synthetic-example.torrent \
  --dir /example/storage/Downloads \
  --key req-example-001

# Check receipt state, reconcile an unknown receipt (read-only), or query task status
thunderctl request 0123456789abcdef0123456789abcdef
thunderctl reconcile 0123456789abcdef0123456789abcdef
thunderctl status 1001
```
