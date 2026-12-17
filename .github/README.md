# CC Fleet

Own-account Claude Code fleet manager: each paid private slot pairs a dedicated VPS and dedicated exit IP with your own Claude account, while running the original Claude Code CLI locally on your computer.

[Website (`ccfleet.io`)](https://ccfleet.io/) · [User Guide](https://ccfleet.io/docs/guide) · [HTML Documentation Library](https://ccfleet.io/docs/library/docs/index.html) · [Status](https://ccfleet.io/status) · [中文指南](https://ccfleet.io/zh/docs/guide)

> [!NOTE]
> **Alpha — Early Access.** CC Fleet is still being tested and has not launched commercially. Introductory Alpha prices may change for new purchases or Fleet-credit renewals; already agreed periods and confirmed monthly card plans keep their agreed rate. Your own Claude, Devin, or Gemini subscription—or API usage—is billed separately.

---

## How It Works

- **One holder, one slot, one bound Claude account:** Paid private slots do not pool credentials or share inference accounts. A gateway connection can explicitly select several of your own slots while keeping each account's credentials and limits separate.
- **Your Claude plan still sets your limits:** Current individual plans (Pro, Max, and Ultra) govern your allowance; Fleet hosts your connection and does not increase provider quotas.
- **Native local workflow:** `ccfleet claude` (and `ccfleet start`) runs the original Claude Code CLI on your computer, so your project files, local tools, settings, and conversation history remain in their native local locations:

```text
original Claude Code on your computer (local files, tools, history)
  -> direct HTTPS to the CC Fleet gateway
  -> restricted, host-pinned SSH to your selected slot's inference relay
  -> Anthropic
```

- **Privacy & transport boundary:** The HTTPS gateway terminates TLS and can read model requests and replies in transit; prompts and tool results can include local file paths or identifying details. Provider credentials stay on the slot machine and are never returned to your laptop or stored on Fleet servers. `ccfleet claude --transport bridge` retains the legacy local loopback SSH bridge through the WebSocket broker, and plain `ccfleet` (`ccfleet remote`) remains the remote-terminal compatibility mode.

---

## Quick Start

**Windows 11** users can follow the [Windows client guide](../windows/README.md) for native Claude Code, OpenRouter, API chat in T3 and remote project options. The Windows package has a separate release and signature. The instructions below use a POSIX shell.

1. Sign in at [ccfleet.io/account](https://ccfleet.io/account), claim or purchase an available slot, and complete **Sign in to Claude** on that slot with your own account.
2. Install and configure the signed local CLI:
   ```bash
   curl -fsSL https://raw.githubusercontent.com/cdcupt/ccfleet/main/laptop/install.sh | bash -s -- --setup
   ```
3. Open a new terminal in your project directory and launch Claude Code:
   ```bash
   cd ~/code/my-project
   ccfleet start
   ```

### Common Commands

| Command | Purpose |
| :--- | :--- |
| `ccfleet start` | Interactive local launcher (new, continue, or resume a native session) |
| `ccfleet claude` | Start a new native local Claude Code session (`--check` verifies readiness) |
| `ccfleet claude -c` / `-r [NAME_OR_ID]` | Continue the latest conversation or resume a saved local session |
| `ccfleet claude --slot slot-1234 --project PATH` | Pin one of your own slots and choose the local working directory |
| `ccfleet claude --permission-mode plan` | Choose native permissions (pass extra Claude flags after `--`, e.g. `ccfleet claude -- --verbose`) |
| `ccfleet list --remote` | Fetch current own-slot names from the server (`ccfleet list` shows saved pairings) |
| `ccfleet sessions` | Browse native local session history |
| `ccfleet jobs start --prompt "..."` | Run a supervised local print-mode background job (`list`, `status`, `logs`, `stop`) |
| `ccfleet diagnose` | Check Claude setup, route readiness, synthetic uploads and streaming. Save a private report with next steps |
| `ccfleet status --json` / `ccfleet doctor --privacy` | Check reported slot health and run privacy-safe diagnostics |
| `ccfleet update` / `ccfleet update --rollback` | Install or roll back verified signed CLI releases (`ccfleet -v` shows version) |

---

## Other Supported Routes

Anthropic / Claude Code is the primary route. When your account and slot support them, Fleet also provides:

- **OpenRouter in Claude Code:** Use offered OpenRouter models with a personal Fleet key (`ccfleet openrouter` text-only default, `ccfleet openrouter-images` for image input; CLI 0.2.41+ also resolves exact OpenRouter model IDs and URLs). See the [OpenRouter guide](https://ccfleet.io/docs/library/docs/public-gateway.html#openrouter).
- **Gemini on private Mac slots:** Pair a trusted Mac once with `ccfleet pair gemini` to use your private slot's subscription in T3 Code, terminal chat (`ccfleet gemini`), or desktop chat (`ccfleet gemini --desktop`). See [Gemini setup](https://ccfleet.io/docs/library/docs/public-gateway.html#gemini-subscription).
- **Devin pilot & optional daily trial:** Operator-enabled own-slot Devin pilot (`--provider devin`) and an optional Fleet-managed daily trial (separate from paid private slots; do not send secrets). See [Devin pilot setup & pricing](https://ccfleet.io/docs/library/docs/devin.html) and [how the daily trial works](https://ccfleet.io/docs/library/docs/devin-trial-foundation.html).

---

## Architecture

| Path | Role |
| :--- | :--- |
| [`laptop/ccfleet`](https://github.com/cdcupt/ccfleet/blob/main/laptop/ccfleet) | Signed local CLI launching native Claude Code over the HTTPS gateway (plus legacy SSH bridge and remote-terminal commands) |
| [`ccfleetd/`](https://github.com/cdcupt/ccfleet/tree/main/ccfleetd) | Primary server: public site, account portal, Google OAuth, device pairing, HTTPS Messages API gateway (`gateway.py`), and encrypted byte broker |
| [`ccfleet_agent/`](https://github.com/cdcupt/ccfleet/tree/main/ccfleet_agent) | Slot and machine agents: slot user lifecycle & root-owned device keys (`machine.py`), slot inference relay (`local_relay.py`), and legacy bridge client (`inference_client.py`) |
| [`node/slot-entry.sh`](https://github.com/cdcupt/ccfleet/blob/main/node/slot-entry.sh) | Forced SSH entrypoint dispatching only fixed protocols with port/agent/X11 forwarding disabled |
| [`deploy/`](https://github.com/cdcupt/ccfleet/tree/main/deploy) | Docker Compose, systemd unit, and Caddy reverse-proxy examples |
| [`tests/`](https://github.com/cdcupt/ccfleet/tree/main/tests) | Unit, security boundary, UI, and integration test suite |

---

## Server Quickstart

Run the primary `ccfleetd` service behind TLS (for example, host Caddy forwarding to `127.0.0.1:8110` using `deploy/Caddyfile.example`):

```bash
git clone https://github.com/cdcupt/ccfleet.git
cd ccfleet
cp deploy/ccfleetd.env.example deploy/ccfleetd.env
# Set CCFLEET_ADMIN_TOKEN, CCFLEET_PUBLIC_URL, Google OAuth, and cookie secrets.
docker compose -f deploy/docker-compose.yml up -d --build
```

Register a shared machine and slot inside the running container:

```bash
docker compose -f deploy/docker-compose.yml exec ccfleetd ccfleetd node add slot-1234 --owner ops --region us-west
docker compose -f deploy/docker-compose.yml exec ccfleetd ccfleetd slot add slot-1234 --machine slot-1234 --unix-user slot01
```

See the full [Server Quickstart](https://ccfleet.io/docs/library/README.html#server-quickstart) and [Operator Runbooks](https://ccfleet.io/docs/library/docs/runbooks.html) for Ubuntu machine hardening, host-key pinning, egress configuration, and upgrades.

---

## Documentation

Canonical packaged reference documentation in this repository is maintained as standalone HTML (`README.html`, `gateway/README.html`, and `docs/*.html`) and served live at [ccfleet.io/docs/library](https://ccfleet.io/docs/library/docs/index.html). This `.github/README.md` provides a readable GitHub overview linking to the rendered pages:

| Guide | Topic |
| :--- | :--- |
| [User Guide](https://ccfleet.io/docs/guide) ([中文](https://ccfleet.io/zh/docs/guide)) | Sign in, choose a slot, billing options, and connect local Claude Code |
| [How It Works](https://ccfleet.io/docs/how-it-works) | Where tools run, where credentials stay, and who can read model context |
| [Full Reference (`README.html`)](https://ccfleet.io/docs/library/README.html) | Complete HTML overview including lifecycle rules, Alpha pricing formula, and security controls |
| [Public Gateway Guide](https://ccfleet.io/docs/library/docs/public-gateway.html) | HTTPS routing, slot selection, safe failover, connection keys, Gemini, and OpenRouter |
| [Local Relay & Migration](https://ccfleet.io/docs/library/docs/local-relay.html) | Native local Claude Code, diagnostics, management MCP, and legacy migration |
| [Architecture & Verification](https://ccfleet.io/docs/library/docs/platform-comparison.html) | Request routes, dated verification evidence, and design comparisons |
| [Reliability & Privacy Design](https://ccfleet.io/docs/library/docs/reliability-privacy.html) | Token renewal, identity minimization, verified TLS, and per-device transport |
| [Compliance Notes](https://ccfleet.io/docs/library/docs/compliance.html) | Account and credential constraints |
| [Operator Runbooks](https://ccfleet.io/docs/library/docs/runbooks.html) | Node provisioning, pricing, egress, alerts, and migrations |
| [Privacy](https://ccfleet.io/privacy) & [Terms](https://ccfleet.io/docs/terms) | Data handling, keys, slot access, and service terms |

---

## Development

```bash
uv run --python 3.12 --with ruff --no-project -- ruff check .
uv run --python 3.12 --with pytest --with pytest-cov --no-project -- pytest --cov
uvx --from shellcheck-py shellcheck -S warning node/*.sh laptop/*.sh
```

Requires Python 3.9+. The runtime server (`ccfleetd`) uses only the Python standard library.

---

## License

MIT — see [LICENSE](https://github.com/cdcupt/ccfleet/blob/main/LICENSE).
