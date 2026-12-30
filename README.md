# thunderctl

[简体中文](README.zh-CN.md) · [Tutorial](docs/tutorial.md) · [HTTP API](docs/api.md) · [Agent guide](docs/agent-guide.md)

**Control Thunder on macOS from a terminal, script or AI agent.** Submit your own torrent, keep the request ID, and check whether Thunder actually created a task. No GUI scripting required.

> `0.1.0b2` is a private Beta candidate for **Thunder 5.80.8 (build 66675)** in an unlocked local session. Controlled trials confirmed BT task creation and verified one downloaded file each for ED2K and magnet. The [follow-up window fix](docs/release-notes.md) has offline coverage only. Keep [experimental links](docs/links.md) disabled outside authorized tests. No public tap or open-source license. Do not replace a working controller.

## Try it without starting Thunder

From the source directory with Python 3.9+, try the queue without installing anything:

```sh
python3 -B -m thunderctl --text demo
```

```text
Result: OK
simulation: yes
dispatch enabled: no
states: ["queued", "confirmed"]
reused: yes
simulated tasks: 1
```

Two submissions with one key create one simulated task. The queue is temporary. No service, network, user configuration or native helpers are used. This does not test Thunder compatibility.

## Agents without a Skill

Give the agent a trusted executable path and one instruction: start with `thunderctl describe`. For instance, `thunderctl describe add` explains arguments, effects and examples without submitting anything. Keep authorization in the caller. The [subprocess example](examples/agent.py) uses discovery and simulation only.

## Install on macOS

For the full CLI, install Xcode Command Line Tools first, then run:

```sh
make install PREFIX="$HOME/.local"
"$HOME/.local/bin/thunderctl" --version
"$HOME/.local/bin/thunderctl" --help
```

Run `thunderctl compat` before initialization. Stop on session, version or controller conflicts; leave existing controllers alone. `--zh` before `init` or `doctor` selects Chinese prompts and diagnostics. To upgrade, stop the test service, back up state and repeat installation from the new source with the same prefix. Modified targets block replacement. Do not mix Homebrew and manual installations. See [rehearsal](docs/beta.md), [release notes](docs/release-notes.md), [security](SECURITY.md), [contributing](CONTRIBUTING.md) and [rights](NOTICE.md).

Installation builds three native helpers. It starts no service and registers no LaunchAgent. Choose a separate prefix if another tool uses the same name. Follow the [queue-only tutorial](docs/tutorial.md) to inspect a synthetic sample, submit it and look up the receipt without real content.

## Read a receipt

`thunderctl wait ID --timeout 30` watches a queued request until task confirmation, not download completion. If the submission response was lost, use `thunderctl lookup --key ORIGINAL_KEY` once. A missing receipt does not make it safe to resubmit. See [exit codes](docs/agent-guide.md).

An example response from `add`:

```json
{"ok":true,"schema_version":1,"request_id":"0123456789abcdef0123456789abcdef","state":"queued","task_id":null,"reused":false}
```

- `queued`: the local queue saved the request. Use `request ID` to look it up. A request ID is not a Thunder task ID.
- `confirmed`: the controller matched a Thunder task, not necessarily a finished download. `status TASK_ID` queries Thunder through a dispatch-enabled service.
- `unknown`: delivery is uncertain and further dispatch is blocked. Keep the request ID and [reconcile once with the server stopped](docs/maintenance.md). Never automatically resend or change keys after an error or timeout.

## Scope and safeguards

- Bring your own lawful BitTorrent v1 `.torrent` (up to 1 MiB, entire torrent). No v2 or hybrid torrents. [Budgeted magnets and ED2K](docs/links.md) are experimental and require separate dispatch opt-in. Discovery and post-processing belong in separate clients.
- `serve` runs in the foreground on `127.0.0.1` (default port `18767`). It accepts requests without dispatch by default. Custom states cannot dispatch. Explicitly enabling dispatch on the account default state processes the backlog, temporarily changes Thunder preferences and attempts to restore them. Never share a Thunder instance between controllers.
- CLI output defaults to JSON. Use `thunderctl --text doctor` for human diagnostics. Local setup success does not imply the server is online or dispatch is enabled. Every API endpoint except health requires a bearer token.

## Uninstall and development

Stop the server, then run `make uninstall PREFIX="$HOME/.local"` from source with the same prefix. Uninstall preserves state (default `~/Library/Application Support/thunderctl-public`). Keep it outside download roots and out of uploads and issue reports: it contains credentials, torrent bytes and receipts.

Run `python3 -B -m unittest discover -s tests` in a full clone for offline tests. See the [Agent Skill](skills/thunderctl/SKILL.md), [isolated acceptance checklist](docs/acceptance.md) and [release checks](docs/beta.md).
