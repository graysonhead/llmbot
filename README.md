# llmbot

An LLM Gateway for Discord that connects Discord users to Large Language Models via Ollama or the Claude API.

## What it does

`llmbot` is a Python CLI tool that provides two main functions:

1. **Direct CLI queries** - Send questions directly to an LLM backend from the command line
2. **Discord bot** - Run a Discord bot that forwards messages to an LLM, allowing Discord users to chat with it

### Features

- **Multiple backends** - Connect to a local Ollama instance or the Anthropic Claude API
- **Tool use** - Built-in tools for arithmetic, time, web search (via SearXNG), METAR weather data, letter counting, calendars (CalDAV/Google Calendar), and on-call status
- **Plugins** - Other packages can supply extra tools (see [Plugins](#plugins))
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
