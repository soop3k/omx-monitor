# OMX Agent Monitor

Dashboard for OMX and Codex on a Linux VPS. Python 3.10+, no third-party runtime dependencies. The interface refreshes every four seconds and exposes sessions, agents, recorded conversations, tool calls, durations and token counters. Verified idle Codex tmux panes also support explicit browser replies.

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

## Public DNS / HTTPS

Do not expose port 8765 directly. Configure the public origin and a strong password as the OMX user (not root):

```bash
cd ~/work/omx-monitor
python3 -m monitor.access https://omx.example.com --username admin
sudo systemctl restart omx-monitor
```

For a fresh installation, configure login and the boot-time service together with:

```bash
bash scripts/install-service.sh "$HOME/work" 8765 https://omx.example.com
```

On first install the script prompts for the HTTPS URL if omitted and the admin password once. Running the installer again reuses the saved password hash, even if the public domain changes. Service starts, VPS reboots and git pull do not reset credentials. The previous IP-only configuration is migrated to password authentication on the first new installation.

For Caddy on the same host, with no IP restrictions:

```caddyfile
omx.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

To change the password intentionally, run `python3 -m monitor.access https://omx.example.com --username admin` and restart the service. Replace the example domain. The password is prompted interactively and stored as a salted hash in ~/.config/omx-monitor/access.json (0600). Once configured, authentication is required on localhost as well.

Configure your existing HTTPS reverse proxy to point to http://127.0.0.1:8765 and preserve the original Host. For example, inside an existing Nginx HTTPS server block with a valid TLS certificate:

```nginx
location / {
    proxy_pass http://127.0.0.1:8765;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-Host $http_host;
    proxy_set_header Authorization $http_authorization;
    proxy_read_timeout 60s;
}
```

Validate and reload Nginx after editing. Redirect HTTP to HTTPS; never send passwords over plain public HTTP. If the proxy is in a container, its loopback is not the VPS loopback: use a host-network or otherwise secured loopback proxy. For internet access prefer an IP allowlist, VPN or an additional identity-aware proxy and rate limiting. Do not remove the application's Host checks or bind its HTTP server to all interfaces. If you have no public reverse proxy, use the SSH tunnel instead.

### Passwordless Caddy access (trusted IP only)

If Caddy runs directly on the same host and receives client connections directly, you can avoid the password prompt by allowing your trusted public IP. Replace the documentation IP and example domain with your actual values:

```bash
python3 -m monitor.access https://omx.example.com --allow-ip 203.0.113.10
sudo systemctl restart omx-monitor
```

```caddyfile
omx.example.com {
    @trusted remote_ip 203.0.113.10
    handle @trusted {
        reverse_proxy 127.0.0.1:8765 {
            header_up Host {http.request.host}
            header_up X-Forwarded-Proto {scheme}
            header_up X-OMX-Client-IP {http.request.remote.host}
        }
    }
    handle {
        respond "Forbidden" 403
    }
}
```

Caddy must overwrite the client IP header rather than accept it from the browser. Never use an unrestricted allowlist. If Caddy is behind a CDN or another proxy, the peer IP is not your browser's IP; use a VPN/SSH tunnel or configure trusted proxy handling separately. Local loopback access remains passwordless in IP mode. To switch back to Basic authentication, rerun the configuration without --allow-ip.

## Conversation replies and summaries

Open Details, enter a one-line message, and confirm Send. The server rescans the actual session and checks the live foreground process, open transcript, tmux socket, panel ID and TTY. It sends a bracketed paste followed by Enter to a uniquely mapped idle Codex pane. Delivery is a terminal action, not an API acknowledgment. Do not use it while another person is typing, while the terminal is on an approval screen or when a different native thread is selected in the Codex UI. Native subagents without their own independent pane, busy or ambiguous sessions and approval prompts are not supported. Never retry a partially failed send blindly.

Summaries are extracted from logs: last instruction, agent updates, tool calls without recorded results, last result, recorded error, counts and recent activity. They are evidence-based excerpts, not LLM-written summaries. No additional tokens are spent by monitoring.

## Design

- monitor/discovery.py: Linux processes, Codex homes and OMX team state.
- monitor/transcript.py: JSONL parsing, recorded messages and token accounting.
- monitor/service.py: session grouping, snapshot cache and detail lookup.
- monitor/http.py: loopback HTTP API and static assets.
- monitor/access.py: explicit HTTPS origin and authentication.
- monitor/reply.py: conservative tmux reply delivery.
- web/: HTML, CSS and JavaScript.
- scripts/install-service.sh: boot-time service installation.
- tests/: offline tests using synthetic data.

## Security and limitations

Loopback binding by default. Local access without a configured password is only appropriate for a trusted single-user VPS/SSH tunnel. Public origin requires explicit authentication and an HTTPS reverse proxy. Logs may contain secrets even after best-effort redaction; never expose the backend port directly to the internet or share it on an untrusted multi-user VPS. This repository contains code only, not actual logs. Session grouping and statuses are inferred from available process and log evidence, not a heartbeat. Shared Codex homes and changing OMX schemas can prevent accurate attribution. An unmapped worker remains visible without guessed token usage. Time is elapsed wall-clock time, not compute time. Token counters are not billed credits; cache and reasoning tokens are subsets. Account limits and credit balance appear only when recorded. Details are saved messages and tool results, not hidden model reasoning. Changed transcripts are reread, so very large logs may increase disk I/O.

## Development

```bash
python3 -m unittest discover -s tests -v
node --check web/app.js
bash -n scripts/install-service.sh
```

GitHub Actions runs these checks. No live VPS integration test is included.
