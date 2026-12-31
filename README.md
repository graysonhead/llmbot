# llmbot

An LLM Gateway for Discord that connects Discord users to Large Language Models via Ollama or the Claude API.

## What it does

`llmbot` is a Python CLI tool that provides two main functions:

1. **Direct CLI queries** - Send questions directly to an LLM backend from the command line
2. **Discord bot** - Run a Discord bot that forwards messages to an LLM, allowing Discord users to chat with it

### Features

- **Multiple backends** - Connect to a local Ollama instance or the Anthropic Claude API
- **Tool use** - Built-in tools for arithmetic, time, web search (via SearXNG), METAR weather data, letter counting, calendars (CalDAV/Google Calendar), and on-call status
- **Plugins** - Other packages can supply extra tools, and events that external apps push to trigger loops (see [Plugins](#plugins))
- **Multi-channel support** - Responds when mentioned in servers/groups or to any message in DMs
- **Model selection** - Users can specify models per-message with `!model=<model_name>` syntax
- **User awareness** - Formats messages with usernames so the LLM can distinguish between users
- **Conversation context** - Maintains chat history per Discord channel with automatic token-based trimming
- **Long response handling** - Automatically splits responses longer than Discord's 2000 character limit

## Backends

### Ollama (default)

Connects to a local [Ollama](https://ollama.com) instance. Requires Ollama to be running with at least one model pulled.

```sh
ollama pull llama3.1:8b
```

### Claude API

Connects to Anthropic's Claude API. Requires an Anthropic API key.

Set the key via environment variable or `--api-key` flag:

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
```

## Installation & Setup

### Environment Variables

```bash
export DISCORD_BOT_TOKEN="your-discord-bot-token"

# Required only for --backend claude:
export ANTHROPIC_API_KEY="sk-ant-..."
```

### Using Nix (Recommended)

```sh
nix develop
```

### NixOS Module

A system module is available for running llmbot as a systemd service. Import the module from the flake:

```nix
{
  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    llmbot.url = "github:graysonhead/llmbot";
  };

  outputs = { self, nixpkgs, llmbot }: {
    nixosConfigurations.yourhostname = nixpkgs.lib.nixosSystem {
      modules = [
        llmbot.nixosModules.default
        {
          services.llmbot = {
            enable = true;
            model = "llama3.1:8b";
            requestTimeout = 15.0;

            # Security: use file-based secrets (recommended)
            environmentFile = "/etc/llmbot/secrets.env";
          };
        }
      ];
    };
  };
}
```

`/etc/llmbot/secrets.env`:
```bash
DISCORD_BOT_TOKEN=your-discord-bot-token
```

## Plugins

Plugins add tools without llmbot depending on them. A plugin is a Python package that declares an entry point in the `llmbot.plugins` group:

```toml
[project.entry-points."llmbot.plugins"]
my-plugin = "my_package:register"
```

llmbot loads every installed plugin at startup and calls `register(settings)` with that plugin's settings. The function returns a dict:

```python
def register(settings: dict) -> dict:
    return {
        "tools": [...],            # OpenAI/Ollama-style function definitions
        "functions": {...},        # tool name -> synchronous callable
        "system_prompt": "...",    # optional, appended to the system message
        "events": {...},           # optional, see "Events" below
    }
```

Plugins don't import llmbot. If `register` raises, llmbot logs the error and skips that plugin. A tool name that's already in use is a fatal startup error. Settings are read from a JSON file keyed by plugin name (`--plugin-config` / `LLMBOT_PLUGIN_CONFIG`), and plugins without an entry get `{}`. Run `llmbot plugins` to see what loaded.

### Enabling a plugin on NixOS

1. Add the plugin's flake as an input next to llmbot.
2. Add an entry under `services.llmbot.plugins`. The attribute name must be exactly the plugin's entry-point name. For parental-controls that's `parental-controls`.

```nix
{
  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    llmbot.url = "github:graysonhead/llmbot";
    parental-controls.url = "github:graysonhead/parental-controls";
  };

  outputs = { self, nixpkgs, llmbot, parental-controls }: {
    nixosConfigurations.yourhostname = nixpkgs.lib.nixosSystem {
      modules = [
        llmbot.nixosModules.default
        {
          services.llmbot = {
            enable = true;
            environmentFile = "/etc/llmbot/secrets.env";

            plugins.parental-controls = {
              # Note: no `.${system}` and no parentheses. This is a function,
              # and llmbot calls it with its own Python package set.
              package = parental-controls.lib.llmbotPlugin;
              settings.url = "http://127.0.0.1:8000";
            };
          };
        }
      ];
    };
  };
}
```

Options for each `services.llmbot.plugins.<name>` entry:

| Option | Type | Description |
|---|---|---|
| `package` | function | Function from a Python package set to the plugin package, e.g. `parental-controls.lib.llmbotPlugin`. Required. |
| `settings` | JSON-compatible attrset | Passed to the plugin's `register(settings)`. The plugin's docs list the keys it reads. Default `{}`. |
| `environmentFile` | path or null | Extra environment file for this plugin's secrets (API tokens etc.), loaded into the llmbot service. Default `null`. |

**Secrets:** `settings` is written to a world-readable JSON file in `/nix/store`, so never put tokens there. Put them in the plugin's `environmentFile` (for example an agenix or sops secret) and have the plugin read them from environment variables.

If the plugin declares [events](#events), put its hook token (`LLMBOT_HOOK_TOKEN_<PLUGIN>`) in the same file. The hooks endpoint is configured with `services.llmbot.hooks.{enable,host,port}`, and the default is `127.0.0.1:8090`.

**Checking that it loaded:** after `nixos-rebuild switch`, look at the service log:

```sh
journalctl -u llmbot | grep -i plugin
# Loaded plugin 'parental-controls' with 5 tools: pc_list_children, ...
```

If you see `Plugin 'x' is configured but not installed`, the attribute name doesn't match the plugin's entry-point name. If you see `Failed to load plugin 'x'`, the traceback that follows comes from the plugin's own `register()`.

### Publishing a plugin from your own flake

1. Put the plugin's Python package in your repo, keeping its dependencies small. Every dependency ends up in llmbot's Python environment.
2. Declare the entry point in its `pyproject.toml`, as shown above.
3. Export a builder function as `lib.llmbotPlugin` from your flake:

```nix
outputs = { self, nixpkgs, ... }: {
  lib.llmbotPlugin = ps: ps.buildPythonPackage {
    pname = "llmbot-my-plugin";
    version = "0.1.0";
    format = "pyproject";
    src = ./llmbot-plugin;
    build-system = [ ps.setuptools ];
    dependencies = [ ps.requests ];
  };
};
```

The plugin is exported as a function, not a built package, because it has to run in the same interpreter as llmbot. If your flake built it against its own nixpkgs, the Python version could differ from llmbot's and the plugin would fail to import. A function taking `ps` gets built against whatever Python llmbot uses, so you also don't need any `inputs.*.follows`.

For a working example, see `llmbot-plugin/` and `nix/tests/llmbot-plugin.nix` in the parental-controls repo. Its NixOS test loads the plugin through llmbot's real loader. `nix/tests/plugin-loading.nix` in this repo shows the minimal version.

### Healthchecks plugin

`plugins/healthchecks` lets the LLM triage failing checks on a [Healthchecks](https://healthchecks.io) instance:

- `hc_list_checks`, `hc_get_history` and `hc_get_failure_log` read checks and the logs sent with their pings.
- `hc_update_window` changes a check's period and grace time.
- `hc_rerun_job` starts the systemd unit behind a check. It only works for units listed in `units`, only while the check is down, and only if the job hasn't started again since it went down.

```nix
services.llmbot.plugins.healthchecks = {
  package = llmbot.lib.healthchecksPlugin;
  settings = {
    url = "https://healthchecks.example.net";
    host = config.networking.hostName;
    units = [ "restic-backups-home.service" ];  # may be started
  };
  environmentFile = config.age.secrets.healthchecks-api.path;  # HEALTHCHECKS_API_KEY=...
};
```

Checks are listed from the API, so a new one needs no configuration. To make a check rerunnable, its job names itself in the first line of the body it sends with its pings: `unit=restic-backups-home.service host=myhost`.

The key must be the project's read-write key, because read-only keys can't fetch pings or logs. The plugin can't create, pause or delete checks.

Rerunning needs two more things on the host: a polkit rule that lets the `llmbot` user start those units, and `AF_UNIX` in the service's `RestrictAddressFamilies` so `systemctl` can reach D-Bus.

### Events

A plugin can declare events. An event is something that happens in the plugin's app (a child finished their chores, a build failed, and so on). The app pushes it to llmbot over HTTP, and llmbot runs every loop bound to that event:

```python
"events": {
    "chores_completed": {
        "description": "A child finished every chore for today.",  # required, shown to the LLM
        "payload": {                                               # optional JSON Schema, default: any object
            "type": "object",
            "properties": {"child_name": {"type": "string"}},
            "required": ["child_name"],
        },
        "default_prompt": "Tell the parent and offer extra time.",  # optional suggestion
    },
},
```

The app fires the event with a bearer token:

```sh
curl -X POST http://127.0.0.1:8090/hooks/parental-controls/chores_completed \
  -H "Authorization: Bearer $LLMBOT_HOOK_TOKEN_PARENTAL_CONTROLS" \
  -H "Idempotency-Key: alice-2026-11-05" \
  -d '{"child_name": "Alice"}'
# 202 {"run_ids": ["3f9c1a2b7d0e"]}
```

- **Endpoint.** It runs on its own listener (`--hooks-host` / `--hooks-port`, default `127.0.0.1:8090`), separate from the web UI, which has no authentication. It only starts when a loaded plugin declares an event.
- **Tokens.** Each plugin has its own token, read from `LLMBOT_HOOK_TOKEN_<PLUGIN>`: the plugin name upper-cased, with `-` replaced by `_`. Put it in the plugin's `environmentFile`. A token only works for its own plugin's events. A plugin without a token rejects every request.
- **Responses.** `401` means a bad token. `404` means the event isn't declared. `422` means the payload doesn't match the schema. Otherwise llmbot returns `202` with one run id per loop it started, or `[]` if no enabled loop is bound to the event.
- **Delivery.** Runs happen in the background after the 202, one at a time per loop. Nothing is persisted. If llmbot is unreachable, the caller should retry. If a run fails after the 202, llmbot posts a notice with the run id to the loop's channel. A repeated `Idempotency-Key` within 10 minutes is not run again. llmbot returns the original run ids with `"duplicate": true`.

To bind a loop to an event, ask the bot (it has `loop_list_events` and `loop_create`), or use the web UI's loop form. A loop has either a frequency or an event, not both. The event payload is given to the LLM as data, inside a fenced-off block labelled as data. Each loop also has a tool allowlist: tool names, `plugin:<name>` groups, or `*`. Event loops default to the emitting plugin's own tools. Scheduled loops default to `*`.

What a loop posts is added to the channel's history, along with a short note about the event that triggered it. If the loop asks a question ("Alice finished her chores. Want me to give her an hour?"), a plain reply in the channel has the context it needs.

## Remote MCP server (Claude connector)

`llmbot mcp --transport http` serves llmbot's tools as a remote MCP server, so Claude can use them as a custom connector. Authentication is a single static bearer token. There is no OAuth: the server doesn't serve or advertise any OAuth metadata.

**What it exposes.** By default it exposes every tool, plugin tools included, with three exceptions:

- `discord_*` and `loop_*` tools are never exposed. They need the Discord bot and the memory DB.
- `*_delete_*` tools are exposed only with `--allow-destructive`.
- A tool group is hidden until its credentials are set, so Claude never sees tools that can only fail. CalDAV needs `CALDAV_URL`, `CALDAV_USER` and `CALDAV_PASSWORD`. Google Calendar needs `GCAL_URL` and the three `GOOGLE_*` variables. IMAP needs `IMAP_USER` and `IMAP_PASSWORD`. On-call needs `ONCALL_WEBCAL_URL`.

To narrow the set, pass `--tools` with fnmatch patterns or `plugin:<name>` entries, e.g. `--tools 'get_*,caldav_*,plugin:parental-controls'`. The same exceptions still apply. Tools carry read-only and destructive hints, and the server lists the names it exposes on stderr at startup.

**Token.** Generate one with `openssl rand -base64 48`. llmbot reads it only from a file (`--token-file`) and refuses to start if it's shorter than 32 bytes. It never logs the token. Every path returns `401` without it. To rotate the token, write a new file, restart the server and update the connector.

**Reverse proxy.** Claude reaches connectors from Anthropic's cloud, so the server must be public, over HTTPS, on port 443. llmbot speaks plain HTTP on loopback (`127.0.0.1:8765/mcp` by default) and doesn't configure the proxy itself. The proxy should:

- terminate TLS on 443 and forward to the loopback port;
- pass the `Host` header through unchanged. llmbot answers `421` to any Host not listed in `--allowed-host`, and the proxy should reject those first;
- cap request bodies (1 MiB is plenty) and rate-limit per IP;
- optionally allow only Anthropic's outbound ranges (`160.79.104.0/21`, `153.61.208.0/20`). Every Anthropic customer shares those ranges, so they cut noise but don't authenticate anyone.

**NixOS.** The module runs the server as its own hardened `llmbot-mcp` unit, independent of the Discord bot:

```nix
services.llmbot.mcp = {
  enable = true;
  publicHostnames = [ "llmbot-mcp.example.net" ];  # accepted Host headers
  tokenFile = config.age.secrets.llmbot-mcp-token.path;  # via LoadCredential
  environmentFile = config.age.secrets.llmbot-env.path;  # tool credentials; may be the bot's file
  # tools = [ "get_*" "caldav_*" ];  # default: everything allowed (see above)
  # allowDestructive = false;
  # listenAddress = "127.0.0.1"; port = 8765; path = "/mcp";
};
```

Plugins configured under `services.llmbot.plugins` are loaded here too. The module doesn't open the firewall; the proxy owns 443.

**Adding it to Claude.** Open the custom connector form:

- on claude.ai: the connectors page, then **Add**, then **Add custom connector**;
- in Claude Duet: Settings > Plugins.

Enter `https://<host>/mcp` with no port. Choose API key sign-in with `Authorization: Bearer`, and paste the token. Everyone who uses the connector shares that key, so this is a single-user setup.

**Checking it by hand:**

```sh
H=(-H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -H "Authorization: Bearer $(cat token)")
curl -s "${H[@]}" https://<host>/mcp \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'
curl -s "${H[@]}" -H 'MCP-Protocol-Version: 2025-06-18' https://<host>/mcp \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
curl -s -o /dev/null -w '%{http_code}\n' https://<host>/mcp -d '{}'   # 401
```

The server answers with plain JSON (`json_response=True`). It hasn't been tested against Claude itself yet. If Claude can't list the tools, switch it to SSE streaming first (`json_response` in `llmbot/mcp.py`).

Without flags, `llmbot mcp` serves the same tools over stdio for local MCP clients.

## Usage

### CLI Query

```sh
# Ollama (default)
llmbot query "What is Python?"

# With a specific model
llmbot query --model llama3.1:70b "Explain quantum computing"

# Without tools
llmbot query --no-tools "Hello"

# Claude
llmbot query --backend claude "What is Python?"

# Claude with a specific model
llmbot query --backend claude --claude-model claude-opus-4-6 "Write a haiku"
```

### Discord Bot

```sh
# Ollama (default)
llmbot discord

# Ollama with options
llmbot discord --model llama3.1:70b --host http://my-ollama-server:11434 --context-length 8192

# Claude
ANTHROPIC_API_KEY=sk-ant-... llmbot discord --backend claude

# Claude with a specific model
llmbot discord --backend claude --claude-model claude-opus-4-6

# With a custom system message appended from a file
llmbot discord --system-message-file /path/to/extra-instructions.txt
```

### Discord Usage

Once the bot is running:

- **In DMs**: Send any message directly to the bot
- **In servers/groups**: Mention the bot (`@BotName your question`)
- **Model selection**: Add `!model=<name>` to your message to override the model for that query

Examples:
```
@LLMBot What is Python?
@LLMBot !model=llama3.1:70b Explain machine learning
```

### Available Options

#### `llmbot query`

| Flag | Default | Description |
|---|---|---|
| `--backend` | `ollama` | Backend to use: `ollama` or `claude` |
| `--host` | `http://localhost:11434` | Ollama server URL |
| `--model` | `llama3.1:8b` | Ollama model name |
| `--claude-model` | `claude-sonnet-4-6` | Claude model ID |
| `--api-key` | `$ANTHROPIC_API_KEY` | Anthropic API key |
| `--context-length` | `2048` | Ollama context window size |
| `--searxng-url` | `http://localhost:8080/search` | SearXNG URL for web search tool |
| `--no-tools` | off | Disable tool calling |
| `--plugin-config` | `$LLMBOT_PLUGIN_CONFIG` | JSON file of per-plugin settings |

#### `llmbot discord`

Same backend/model flags as `query`, plus:

| Flag | Default | Description |
|---|---|---|
| `--timeout` | `15.0` | Request timeout in seconds |
| `--context-length` | `2048` | Max tokens for history trimming (also sets Ollama `num_ctx`) |
| `--system-message-file` | — | Path to file with extra system prompt content |
| `--no-tools` | off | Disable tool calling (also skips loading plugins) |
| `--plugin-config` | `$LLMBOT_PLUGIN_CONFIG` | JSON file of per-plugin settings |
| `--no-hooks` | off | Don't serve the hooks endpoint for plugin events |
| `--hooks-host` | `127.0.0.1` | Hooks endpoint bind host (`$LLMBOT_HOOKS_HOST`) |
| `--hooks-port` | `8090` | Hooks endpoint bind port (`$LLMBOT_HOOKS_PORT`) |

#### `llmbot mcp`

| Flag | Env var | Default | Description |
|---|---|---|---|
| `--transport` | `$LLMBOT_MCP_TRANSPORT` | `stdio` | `stdio` or `http` |
| `--host` | `$LLMBOT_MCP_HOST` | `127.0.0.1` | HTTP bind address |
| `--port` | `$LLMBOT_MCP_PORT` | `8765` | HTTP bind port |
| `--path` | `$LLMBOT_MCP_PATH` | `/mcp` | HTTP endpoint path |
| `--token-file` | `$LLMBOT_MCP_TOKEN_FILE` | — | Bearer token file (required for `http`) |
| `--allowed-host` | `$LLMBOT_MCP_ALLOWED_HOSTS` | — | Accepted Host header; repeatable or comma list (required for `http`) |
| `--tools` | `$LLMBOT_MCP_TOOLS` | all allowed | fnmatch patterns or `plugin:<name>`; repeatable or comma list |
| `--allow-destructive` | `$LLMBOT_MCP_ALLOW_DESTRUCTIVE` | off | Also expose `*_delete_*` tools |
| `--searxng-url` | `$SEARXNG_URL` | `http://localhost:8080/search` | SearXNG URL for web search tool |
| `--plugin-config` | `$LLMBOT_PLUGIN_CONFIG` | — | JSON file of per-plugin settings |

## Develop

```sh
nix develop
nox           # run all checks and tests
nox --list    # list available sessions
nox -s fix    # auto-fix formatting and lint issues
```

## Build

```sh
nix build
```
