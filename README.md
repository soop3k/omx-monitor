# OMX Agent Monitor

Dashboard for OMX and Codex on a Linux VPS. Python 3.10+, no third-party runtime dependencies. The interface refreshes every four seconds and exposes sessions, agents, recorded conversations, tool calls, durations and token counters. Verified idle Codex tmux panes also support explicit browser replies.

## Installation

Run these commands as the Linux user who runs OMX, not root. Python 3.10+ and systemd are required.

```bash
git clone https://github.com/soop3k/omx-monitor.git
cd omx-monitor
bash scripts/install-service.sh "$HOME/work" 8765 https://omx.example.com
```

Replace the example domain. The installer asks for the admin password on first setup, saves a salted hash in ~/.config/omx-monitor/access.json (0600), and enables the service at boot. Reinstallation preserves existing credentials. If an old configuration has no password, the installer asks for one.

### Caddy

Use a DNS record pointing to your server and this Caddyfile site block:

```caddyfile
omx.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Open the HTTPS domain and sign in as admin. Keep the backend port private.

### Update

```bash
git pull
sudo systemctl restart omx-monitor
```

### Change password

```bash
python3 -m monitor.access
sudo systemctl restart omx-monitor
```

### Service commands

```bash
systemctl status omx-monitor
journalctl -u omx-monitor -f
sudo systemctl restart omx-monitor
sudo systemctl disable --now omx-monitor
```

For local development: `python3 server.py --root ~/work`. Use `python3 server.py --help` for additional monitoring options.

## Conversation replies and summaries

Open Details, enter a one-line message, and confirm Send. The server rescans the actual session and checks the live foreground process, open transcript, tmux socket, panel ID and TTY. It sends a bracketed paste followed by Enter to a uniquely mapped idle Codex pane. Delivery is a terminal action, not an API acknowledgment. Do not use it while another person is typing, while the terminal is on an approval screen or when a different native thread is selected in the Codex UI. Messages addressed to native subagents are sent as explicit forwarding instructions to their idle Orchestrator, not directly to the subagent. Delivery depends on the Orchestrator. Busy or ambiguous sessions and approval prompts are not supported. The actual TTY is matched against same-user tmux sockets; other terminal multiplexers are not supported. Never retry a partially failed send blindly.

The default dashboard uses the actual task assignment, OpenSpec task descriptions when available, current plan steps, agent messages and task-level phases. Technical commands remain in Details. Default monitoring makes no model requests.

For optional semantic summaries in Polish, run `python3 -m monitor.brief` as the service user, explicitly opt in, enter an OpenAI API model supporting JSON output and an API key, then restart the service. Configuration is saved outside the repository in `~/.config/omx-monitor/summary.json` (0600). The API receives selected task text, plan, agent messages and file names; these may contain confidential data despite masking. Raw tool output and complete transcripts are not included. Requests incur separate API charges and are limited to one concurrent request, at most one every 15 seconds globally and once per minute per agent. Only recently active agents are eligible. Without the configuration or on API failure, local summaries remain available. Disable by removing summary.json and restarting the service.

The sidebar lists running OMX sessions only. The agent list ranks working agents first by recorded recent tool activity and last update. A live panel automatically appears for each working agent and waiting orchestrator in the selected session. Live cards show the task-level goal and progress, not the command timeline; Details retains the full log.

## VPS resources

Open the VPS tab for RAM, CPU, swap, disk, OOM kill count, running Docker containers and the top 100 processes by RSS. Containers are grouped by Docker Compose project, sorted by measured RAM, with collapsible groups and totals. Missing measurements are indicated rather than counted as zero. Each named Compose project offers Stop group and Kill group controls. The backend checks that the confirmed container IDs still match the running project, sends one Docker stop/kill operation, and verifies how many remain running. Standalone containers retain individual controls. Group actions do not delete containers or volumes. Host metrics are sampled every five seconds; Docker is collected independently. The 30-minute chart is kept in memory and resets when the monitor restarts. Stop sends SIGTERM or runs docker stop; Kill sends SIGKILL or runs docker kill. Both require browser confirmation. Only processes owned by the monitor's Linux user can be signalled; the monitor, its ancestors and key system process names are protected. Process signalling requires Linux pidfd support. Docker controls require existing permission to use Docker; the installer does not grant Docker or sudo privileges. Docker stop does not delete containers or volumes, but can interrupt workloads.

Check Docker access as the service user with `docker ps`. If Docker is inaccessible, the rest of the dashboard remains usable. A stopped service may be restarted by its supervisor or by subsequent orchestration. If the VPS becomes completely unresponsive, this same-host dashboard also becomes unavailable.

## Design

- monitor/discovery.py: Linux processes, Codex homes and OMX team state.
- monitor/transcript.py: JSONL parsing, recorded messages and token accounting.
- monitor/service.py: session grouping, snapshot cache and detail lookup.
- monitor/http.py: loopback HTTP API and static assets.
- monitor/access.py: explicit HTTPS origin and authentication.
- monitor/reply.py: conservative tmux reply delivery.
- monitor/vps.py: host metrics and guarded process/container actions.
- web/: HTML, CSS and JavaScript.
- scripts/install-service.sh: boot-time service installation.
- tests/: offline tests using synthetic data.

## Security and limitations

Loopback binding by default. Local access without a configured password is only appropriate for a trusted single-user VPS/SSH tunnel. Public origin requires explicit authentication and an HTTPS reverse proxy. Logs may contain secrets even after best-effort redaction; never expose the backend port directly to the internet or share it on an untrusted multi-user VPS. This repository contains code only, not actual logs. Session grouping and statuses are inferred from available process and log evidence, not a heartbeat. A live OMX parent does not establish that its workers are still running. After three minutes without new transcript activity, working or waiting states become stale and are excluded from the live panel; old idle states without a matched process also become stale. Long silent operations may still be running, so stale does not mean terminated. Shared Codex homes and changing OMX schemas can prevent accurate attribution. An unmapped worker remains visible without guessed token usage. Time is elapsed wall-clock time, not compute time. Token counters are not billed credits; cache and reasoning tokens are subsets. Account limits and credit balance appear only when recorded. Details are saved messages and tool results, not hidden model reasoning. Changed transcripts are reread, so very large logs may increase disk I/O.

## Development

```bash
python3 -m unittest discover -s tests -v
node --check web/app.js
node --check web/vps.js
node --test tests/test_web.cjs
bash -n scripts/install-service.sh
```

GitHub Actions runs these checks. No live VPS integration test is included.

## Agent detail views and token scope

Details opens on a compact overview (goal, current progress, token count and confirmed skills). Used Skills, Tokens and Conversation/logs are separate tabs; the conversation tab defaults to messages rather than all tool output.

Used Skills is evidence-based and per thread: a recorded skill body injection or a recognized successful SKILL.md read. A skill catalog, agent role, failed read or simple reference is not sufficient. Missing evidence does not prove a skill was never used. The recorded evidence does not distinguish automatic from explicit invocation, or prove that instructions were followed. Shell commands that the parser cannot recognize may be missed.

Session token totals aggregate the latest recorded cumulative counter for each distinct thread assigned to the selected root conversation and its linked agents. Independent root conversations sharing a runtime directory are separated. Missing measurements are unknown, not zero. Cached input and reasoning are subsets, not added a second time. These are recorded conversation-lifetime totals, including earlier turns of a resumed conversation, not account credits or an estimate of tokens since the current process started.


### Recent token pressure (excluding cache)

The roster, live cards, Details and session overview show full-rate input plus output tokens: input minus cached input, plus output (reasoning is already part of output). Yellow indicates at least 20,000 such tokens in the last five minutes; red indicates at least 60,000. The session overview links to the highest-consumption agents. Thresholds are heuristics, not billing limits or evidence of waste. Cached input remains available internally for calculating the difference but is excluded from the displayed totals and warnings. Cached tokens can still have discounted billing rates; these metrics are not currency, actual charges or account credits. The calculation uses nonnegative differences between successive cumulative samples fully inside the rolling window. If cached usage is unknown, the monitor does not assume zero cache. Sparse or missing samples can underestimate consumption; unknown measurements are shown as a dash. Response-only token records still contribute to lifetime totals but do not produce a recent-rate alert. Counter resets start a fresh measurement baseline. Warnings never stop an agent automatically.

### API-equivalent cost estimates (USD, excluding cache)

The agent list, live cards and Details display estimated API value over the
recorded thread lifetime and the last five minutes. Details also show the
observed five-minute rate multiplied by twelve, not a forecast of the bill.
The session overview aggregates distinct threads, shows pricing coverage and
ranks the five highest-priced agents. Click an agent to open its details.

Prices are kept in `monitor/cost.py` (USD per million input/output tokens,
standard short-context rates verified 2026-12-11 against
https://developers.openai.com/api/docs/pricing). The estimate is
(uncached input × input rate + output × output rate) / 1,000,000.
Reasoning tokens are already part of output; cached input is deliberately
excluded. These are **not actual account charges, Codex credits, or the
cost of the dashboard's AI summary requests**. No long-context surcharges,
processing-tier premiums, tool fees, tax or discounts are applied.

Cost pressure per five-minute window: yellow at $0.50, red at $1,
critical at $3. Token-only alerts remain available when cost cannot be
classified. No agent is stopped automatically. Unknown models, missing
token splits and mixed-model cumulative totals are not guessed. Recent
intervals are priced only when both endpoint samples name the same known
model and both input/output deltas are available. Partial session totals
show the number of priced threads; partial recent estimates are lower
bounds. A missing measurement is shown as a dash, never zero. The lifetime
estimate may include earlier turns of a resumed conversation.
