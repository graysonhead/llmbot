# Evaluates the NixOS module with only the MCP server enabled and checks the
# generated llmbot-mcp unit: token via LoadCredential, settings via env, no
# Discord bot unit, and no failed assertions.
{ pkgs, llmbot }:

let
  system = pkgs.nixos {
    imports = [ ../../module.nix ];
    services.llmbot = {
      package = llmbot;
      mcp = {
        enable = true;
        publicHostnames = [ "mcp.example.net" ];
        tokenFile = "/run/secrets/llmbot-mcp-token";
        tools = [ "get_*" "plugin:dummy" ];
        environmentFile = "/run/secrets/llmbot-env";
      };
    };
    fileSystems."/" = { device = "none"; fsType = "tmpfs"; };
    boot.loader.grub.enable = false;
    system.stateVersion = "25.11";
  };
  inherit (system) config;
  failed = map (a: a.message) (builtins.filter (a: !a.assertion) config.assertions);
  unit = config.systemd.units."llmbot-mcp.service".unit;
in
assert failed == [ ] || throw (builtins.concatStringsSep "\n" failed);
assert !(config.systemd.services ? llmbot);
assert config.users.users ? llmbot;
pkgs.runCommand "llmbot-mcp-module" { } ''
  f=${unit}/llmbot-mcp.service
  cat $f
  grep -q 'LoadCredential=mcp-token:/run/secrets/llmbot-mcp-token' $f
  grep -q 'LLMBOT_MCP_ALLOWED_HOSTS=mcp.example.net' $f
  grep -q 'LLMBOT_MCP_TOOLS=get_\*,plugin:dummy' $f
  grep -q 'EnvironmentFile=/run/secrets/llmbot-env' $f
  grep -q 'RestrictAddressFamilies=AF_INET6' $f
  # `! grep` wouldn't fail the build under set -e.
  if grep -q 'LLMBOT_MCP_ALLOW_DESTRUCTIVE' $f; then exit 1; fi
  if grep -q 'StateDirectory' $f; then exit 1; fi
  touch $out
''
