# OMX Agent Monitor

Read-only dashboard for OMX and Codex on a Linux VPS. Python 3.10+, no third-party runtime dependencies. The interface refreshes every four seconds and exposes sessions, agents, recorded conversations, tool calls, durations and token counters.

## Install on Linux

```bash
git clone https://github.com/soop3k/omx-monitor.git
cd omx-monitor
bash scripts/install-service.sh
```

Run the installer as the same non-root Linux user who runs OMX. It installs and enables a systemd system service that runs as that user, including before login. It uses sudo only for systemd configuration. Defaults: scan ~/work, port 8765. Optional: `bash scripts/install-service.sh /absolute/project/root 8766`.

```bash
systemctl status omx-monitor
journalctl -u omx-monitor -f
sudo systemctl restart omx-monitor
sudo systemctl disable --now omx-monitor
```

Open http://127.0.0.1:8765 in a browser on the VPS. For remote access, use an SSH tunnel:

```bash
ssh -N -L 8765:127.0.0.1:8765 USER@VPS
```

Manual mode: `python3 server.py --root ~/work --port 8765`. Repeat --root or --codex-home as needed. --days changes the history window (default 7); --include-codex also shows non-verified Codex threads.

## Design

- monitor/discovery.py: Linux processes, Codex homes and OMX team state.
- monitor/transcript.py: JSONL parsing, recorded messages and token accounting.
- monitor/service.py: session grouping, snapshot cache and detail lookup.
- monitor/http.py: localhost-only HTTP API and static assets.
- web/: HTML, CSS and JavaScript.
- scripts/install-service.sh: boot-time service installation.
- tests/: offline tests using synthetic data.

## Security and limitations

Localhost only; no application authentication. Logs may contain secrets even after best-effort redaction; never expose this port to the internet or share it on an untrusted multi-user VPS. This repository contains code only, not actual logs. Session grouping and statuses are inferred from available process and log evidence, not a heartbeat. Shared Codex homes and changing OMX schemas can prevent accurate attribution. An unmapped worker remains visible without guessed token usage. Time is elapsed wall-clock time, not compute time. Token counters are not billed credits; cache and reasoning tokens are subsets. Account limits and credit balance appear only when recorded. Details are saved messages and tool results, not hidden model reasoning. Changed transcripts are reread, so very large logs may increase disk I/O.

## Development

```bash
python3 -m unittest discover -s tests -v
node --check web/app.js
bash -n scripts/install-service.sh
```

GitHub Actions runs these checks. No live VPS integration test is included.
