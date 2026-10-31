# Builds an env of llmbot + a dummy plugin the same way the NixOS module does
# (plugin as a builder function over llmbot's python package set), then checks
# the plugin is discovered, receives its settings, and dispatches via call_tool.
{ pkgs, llmbot }:

let
  dummyPlugin = ps: ps.buildPythonPackage {
    pname = "llmbot-dummy-plugin";
    version = "0.1.0";
    format = "pyproject";
    src = ./dummy-plugin;
    build-system = [ ps.setuptools ];
  };

  env = llmbot.pythonModule.withPackages (ps: [ llmbot (dummyPlugin ps) ]);

  pluginConfig = (pkgs.formats.json { }).generate "llmbot-plugins.json" {
    dummy.greeting = "Howdy";
  };

  checkScript = pkgs.writeText "check-plugin-loading.py" ''
    from pathlib import Path

    from llmbot.plugins import load_plugins
    from llmbot.tools import LOOP_EXECUTION_TOOLS, TOOL_PLUGIN, call_tool, register_plugins

    prompt = register_plugins(load_plugins(Path("${pluginConfig}")))
    assert prompt == "The dummy plugin is loaded.", prompt
    assert TOOL_PLUGIN == {"dummy_greet": "dummy"}, TOOL_PLUGIN
    assert any(t["function"]["name"] == "dummy_greet" for t in LOOP_EXECUTION_TOOLS)
    result = call_tool("dummy_greet", {"name": "nix"})
    assert result == "Howdy, nix!", result
    print("plugin loading OK")
  '';
in
pkgs.runCommand "llmbot-plugin-loading" { } ''
  export HOME=$TMPDIR
  # Importing the CLI builds an httpx client, which needs a readable CA bundle.
  export SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt
  ${env}/bin/llmbot plugins --plugin-config ${pluginConfig} | tee out
  grep -q dummy_greet out
  ${env}/bin/python3 ${checkScript}
  touch $out
''
