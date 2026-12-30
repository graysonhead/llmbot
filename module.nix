{ config, lib, pkgs, ... }:

with lib;

let
  cfg = config.services.llmbot;

  jsonFormat = pkgs.formats.json { };

  # Python env containing llmbot plus every configured plugin. Plugins are
  # builder functions so they're built against llmbot's own package set.
  pythonEnv = cfg.package.pythonModule.withPackages (ps:
    [ cfg.package ] ++ mapAttrsToList (_: p: p.package ps) cfg.plugins);

  pluginConfig = jsonFormat.generate "llmbot-plugins.json"
    (mapAttrs (_: p: p.settings) cfg.plugins);

  pluginModule = types.submodule {
    options = {
      package = mkOption {
        type = types.functionTo types.package;
        description = ''
          Function from a Python package set (e.g. python3Packages) to the
          plugin's Python package. Plugin flakes export this as
          `lib.llmbotPlugin`. Pass the function itself, not a built package:
          llmbot calls it with its own package set so the plugin matches
          llmbot's Python interpreter. The package must declare an entry
          point in the `llmbot.plugins` group named after this plugin's
          attribute name.
        '';
        example = literalExpression "inputs.parental-controls.lib.llmbotPlugin";
      };

      settings = mkOption {
        type = jsonFormat.type;
        default = { };
        description = ''
          Settings passed to the plugin's register() function. They are
          written to a world-readable file in the Nix store, so put secrets
          in `environmentFile` instead.
        '';
        example = { url = "http://127.0.0.1:8000"; };
      };

      environmentFile = mkOption {
        type = types.nullOr types.path;
        default = null;
        description = ''
          Environment file with secrets for this plugin (e.g. an agenix
          secret). It's loaded into the llmbot service's environment.
        '';
      };
    };
  };

  # Jinja2 3.1.6 has a cache-key regression (tuple containing a dict →
  # unhashable). Pin to 3.1.5 until a fixed version lands in nixpkgs.
  jinja2-fixed = pkgs.python3Packages.buildPythonPackage {
    pname = "jinja2";
    version = "3.1.5";
    format = "pyproject";
    src = pkgs.fetchPypi {
      pname = "jinja2";
      version = "3.1.5";
      hash = "sha256-j+//jcMDTie7gNZ8Zx64qbxCTA70wIJu2/8wTM7/Q7s=";
    };
    build-system = with pkgs.python3Packages; [ flit-core ];
    # 3.1.5 declares flit_core<4; nixpkgs now ships 4.x, which builds it fine.
    pypaBuildFlags = [ "--skip-dependency-check" ];
    dependencies = with pkgs.python3Packages; [ markupsafe babel ];
    doCheck = false;
  };

  hardening = {
    NoNewPrivileges = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectControlGroups = true;
    RestrictRealtime = true;
    RestrictNamespaces = true;
    LockPersonality = true;
    MemoryDenyWriteExecute = true;
    RestrictAddressFamilies = [ "AF_INET" "AF_INET6" ];
    SystemCallFilter = [ "@system-service" "~@privileged" ];
  };

  pluginEnvironmentFiles =
    filter (f: f != null) (mapAttrsToList (_: p: p.environmentFile) cfg.plugins);

  isLoopback = a: a == "127.0.0.1" || a == "::1" || a == "localhost";
in
{
  imports = [
    (mkRemovedOptionModule [ "services" "llmbot" "parentalControlsUrl" ] ''
      Parental controls is now a plugin. Configure it with
      services.llmbot.plugins.parental-controls = {
        package = parental-controls.lib.llmbotPlugin;
        settings.url = "...";
      };
    '')
  ];

  options.services.llmbot = {
    enable = mkEnableOption "llmbot Discord LLM gateway service";

    package = mkOption {
      type = types.package;
      default = pkgs.python3Packages.buildPythonPackage {
        pname = "llmbot";
        version = "0.1.0";
        format = "pyproject";
        src = ./.;
        build-system = with pkgs.python3Packages; [ setuptools ];
        propagatedBuildInputs = with pkgs.python3Packages; [
          anthropic
          caldav
          click
          discordpy
          fastapi
          google-auth
          google-auth-oauthlib
          icalendar
          jsonschema
          mcp
          ollama
          python-multipart
          requests
          uvicorn
        ] ++ [ jinja2-fixed ];
      };
      description = "The llmbot package to use.";
    };

    discordToken = mkOption {
      type = types.str;
      description = "Discord bot token. Consider using discordTokenFile for better security.";
      default = "";
    };

    discordTokenFile = mkOption {
      type = types.nullOr types.path;
      description = "Path to file containing Discord bot token.";
      default = null;
    };

    environmentFile = mkOption {
      type = types.nullOr types.path;
      description = "Path to environment file containing bot configuration (e.g. an agenix secret). Variables in this file override per-option defaults set in the module.";
      default = null;
    };

    ollamaHost = mkOption {
      type = types.str;
      description = "Ollama server host URL.";
      default = "http://localhost:11434";
      example = "http://localhost:11434";
    };

    model = mkOption {
      type = types.str;
      description = "Default LLM model to use.";
      default = "llama3.1:8b";
    };

    requestTimeout = mkOption {
      type = types.float;
      description = "Request timeout in seconds.";
      default = 15.0;
    };

    searxngUrl = mkOption {
      type = types.str;
      description = "SearXNG instance URL for web search functionality.";
      default = "http://localhost:8080/search";
    };

    plugins = mkOption {
      type = types.attrsOf pluginModule;
      default = { };
      description = ''
        llmbot plugins that provide extra tools. Each attribute name must match
        the plugin's `llmbot.plugins` entry-point name. A name that doesn't
        match is logged as "configured but not installed" at startup. See the
        README's Plugins section for details.
      '';
      example = literalExpression ''
        {
          parental-controls = {
            package = inputs.parental-controls.lib.llmbotPlugin;
            settings.url = "http://127.0.0.1:8000";
          };
        }
      '';
    };

    hooks = {
      enable = mkOption {
        type = types.bool;
        default = true;
        description = ''
          Serve the hooks endpoint (`POST /hooks/<plugin>/<event>`) that lets
          external apps fire plugin events. It only starts if a loaded plugin
          declares events. Each plugin's bearer token is read from
          `LLMBOT_HOOK_TOKEN_<PLUGIN>` (upper-cased, `-` replaced by `_`), so
          put it in that plugin's `environmentFile`.
        '';
      };

      host = mkOption {
        type = types.str;
        default = "127.0.0.1";
        description = "Address the hooks endpoint binds to. Separate from the (unauthenticated) web UI.";
      };

      port = mkOption {
        type = types.port;
        default = 8090;
        description = "Port the hooks endpoint listens on.";
      };
    };

    systemMessage = mkOption {
      type = types.nullOr types.str;
      description = "Additional system message content to append to the default system message.";
      default = null;
    };

    systemMessageFile = mkOption {
      type = types.nullOr types.path;
      description = "Path to file containing additional system message content to append to the default system message.";
      default = null;
    };

    user = mkOption {
      type = types.str;
      description = "User to run the service as.";
      default = "llmbot";
    };

    group = mkOption {
      type = types.str;
      description = "Group to run the service as.";
      default = "llmbot";
    };

    logLevel = mkOption {
      type = types.enum [ "DEBUG" "INFO" "WARNING" "ERROR" "CRITICAL" ];
      description = "Logging level.";
      default = "INFO";
    };

    mcp = {
      enable = mkEnableOption ''
        the llmbot remote MCP server (`llmbot-mcp` unit), which exposes
        llmbot's tools over streamable HTTP behind a static bearer token.
        It runs independently of the Discord bot. Put a TLS reverse proxy on
        443 in front of it; this module doesn't configure one or open the
        firewall
      '';

      listenAddress = mkOption {
        type = types.str;
        default = "127.0.0.1";
        description = "Address to bind. Keep it on loopback and let the reverse proxy reach it.";
      };

      port = mkOption {
        type = types.port;
        default = 8765;
        description = "Port to bind.";
      };

      path = mkOption {
        type = types.str;
        default = "/mcp";
        description = "Endpoint path.";
      };

      publicHostnames = mkOption {
        type = types.listOf types.str;
        default = [ ];
        example = [ "llmbot-mcp.example.net" ];
        description = ''
          Host header values to accept, i.e. the public name(s) the proxy
          serves. Requests with any other Host get 421. The proxy must pass
          the Host header through unchanged.
        '';
      };

      tokenFile = mkOption {
        type = types.nullOr types.path;
        default = null;
        description = ''
          File holding the bearer token (at least 32 bytes; generate one with
          `openssl rand -base64 48`). Loaded with LoadCredential, so pass a
          path outside the Nix store, such as an agenix secret.
        '';
      };

      tools = mkOption {
        type = types.nullOr (types.nonEmptyListOf types.str);
        default = null;
        example = [ "get_*" "caldav_*" "plugin:parental-controls" ];
        description = ''
          Expose only tools matching these fnmatch patterns or
          `plugin:<name>` entries. null exposes every tool, plugin tools
          included. `discord_*` and `loop_*` tools are never exposed, and
          tool groups whose credentials are missing are hidden.
        '';
      };

      allowDestructive = mkOption {
        type = types.bool;
        default = false;
        description = "Also expose `*_delete_*` tools.";
      };

      environmentFile = mkOption {
        type = types.nullOr types.path;
        default = null;
        description = ''
          Environment file with tool credentials (CalDAV, IMAP, Google
          Calendar, on-call). It can be the same file as
          services.llmbot.environmentFile.
        '';
      };
    };
  };

  config = mkMerge [
  (mkIf (cfg.enable || cfg.mcp.enable) {
    users.users.llmbot = mkIf (cfg.user == "llmbot") {
      description = "llmbot service user";
      group = cfg.group;
      isSystemUser = true;
    };

    users.groups.llmbot = mkIf (cfg.group == "llmbot") {};
  })

  (mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.discordToken != "" || cfg.discordTokenFile != null || cfg.environmentFile != null;
        message = "services.llmbot: either discordToken, discordTokenFile, or environmentFile must be set";
      }
    ];

    systemd.services.llmbot = {
      description = "llmbot Discord LLM gateway";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];

      serviceConfig = hardening // {
        Type = "exec";
        User = cfg.user;
        Group = cfg.group;
        Restart = "always";
        RestartSec = 5;

        # Creates /var/lib/llmbot with correct ownership for the service user
        StateDirectory = "llmbot";

        # Environment variables — EnvironmentFile entries take precedence over these
        Environment = [
          "PYTHONUNBUFFERED=1"
          "LLMBOT_DB_PATH=/var/lib/llmbot/memory.db"
          "OLLAMA_HOST=${cfg.ollamaHost}"
          "LLMBOT_MODEL=${cfg.model}"
          "REQUEST_TIMEOUT=${toString cfg.requestTimeout}"
          "SEARXNG_URL=${cfg.searxngUrl}"
          "LLMBOT_PLUGIN_CONFIG=${pluginConfig}"
          "LLMBOT_HOOKS_HOST=${cfg.hooks.host}"
          "LLMBOT_HOOKS_PORT=${toString cfg.hooks.port}"
        ] ++ optionals (cfg.discordToken != "") [
          "DISCORD_BOT_TOKEN=${cfg.discordToken}"
        ] ++ optionals (cfg.systemMessage != null) [
          "SYSTEM_MESSAGE=${cfg.systemMessage}"
        ];

        # Load secrets from files
        EnvironmentFile = optional (cfg.environmentFile != null) cfg.environmentFile
          ++ pluginEnvironmentFiles;
        
        # Load credentials from files using systemd's LoadCredential
        LoadCredential = mkIf (cfg.discordTokenFile != null) [
          "discord-token:${cfg.discordTokenFile}"
        ];
      };

      script = let
        credentialSetup = optionalString (cfg.discordTokenFile != null) ''
          export DISCORD_BOT_TOKEN="$(cat "$CREDENTIALS_DIRECTORY/discord-token")"
        '';
        systemMessageFileSetup = optionalString (cfg.systemMessageFile != null) ''
          export SYSTEM_MESSAGE_FILE="${cfg.systemMessageFile}"
        '';
      in ''
        ${credentialSetup}
        ${systemMessageFileSetup}
        exec ${pythonEnv}/bin/llmbot discord${optionalString (!cfg.hooks.enable) " --no-hooks"}
      '';
    };
  })

  (mkIf cfg.mcp.enable {
    assertions = [
      {
        assertion = cfg.mcp.publicHostnames != [ ];
        message = "services.llmbot.mcp.publicHostnames must list the public hostname(s) the reverse proxy serves";
      }
      {
        assertion = cfg.mcp.tokenFile != null;
        message = "services.llmbot.mcp.tokenFile must be set";
      }
    ];

    warnings = optional (!isLoopback cfg.mcp.listenAddress) ''
      services.llmbot.mcp.listenAddress is ${cfg.mcp.listenAddress}, not loopback.
      The MCP server speaks plain HTTP; expose it only through a TLS reverse proxy.
    '';

    systemd.services.llmbot-mcp = {
      description = "llmbot remote MCP server";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];

      serviceConfig = hardening // {
        Type = "exec";
        User = cfg.user;
        Group = cfg.group;
        Restart = "always";
        RestartSec = 5;

        # Non-secret settings only; credentials come from environmentFile.
        Environment = [
          "PYTHONUNBUFFERED=1"
          "SEARXNG_URL=${cfg.searxngUrl}"
          "LLMBOT_PLUGIN_CONFIG=${pluginConfig}"
          "LLMBOT_MCP_TRANSPORT=http"
          "LLMBOT_MCP_HOST=${cfg.mcp.listenAddress}"
          "LLMBOT_MCP_PORT=${toString cfg.mcp.port}"
          "LLMBOT_MCP_PATH=${cfg.mcp.path}"
          "LLMBOT_MCP_ALLOWED_HOSTS=${concatStringsSep "," cfg.mcp.publicHostnames}"
        ] ++ optionals (cfg.mcp.tools != null) [
          "LLMBOT_MCP_TOOLS=${concatStringsSep "," cfg.mcp.tools}"
        ] ++ optionals cfg.mcp.allowDestructive [
          "LLMBOT_MCP_ALLOW_DESTRUCTIVE=1"
        ];

        EnvironmentFile = optional (cfg.mcp.environmentFile != null) cfg.mcp.environmentFile
          ++ pluginEnvironmentFiles;

        LoadCredential = [ "mcp-token:${toString cfg.mcp.tokenFile}" ];
      };

      script = ''
        exec ${pythonEnv}/bin/llmbot mcp --token-file "$CREDENTIALS_DIRECTORY/mcp-token"
      '';
    };
  })
  ];
}