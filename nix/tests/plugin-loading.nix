# Builds an env of llmbot + a dummy plugin the same way the NixOS module does
# (plugin as a builder function over llmbot's python package set), then checks
# the plugin is discovered, receives its settings, dispatches via call_tool,
# and that its declared event can be fired through the hooks app.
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

    # Events: registered from the plugin, and accepted by the hooks app.
    import os, tempfile
    from fastapi.testclient import TestClient
    from llmbot.hooks import EVENTS, create_hooks_app, register_events, token_env_var
    from llmbot.memory import MemoryStore
    from llmbot.plugins import load_plugins as load

    register_events(load(Path("${pluginConfig}")))
    assert "dummy.waved" in EVENTS, EVENTS
    os.environ[token_env_var("dummy")] = "s3cret"
    store = MemoryStore(Path(tempfile.mkdtemp()) / "memory.db")
    store.initialize()
    store.create_loop("wave", "", "p", 1, None, event="dummy.waved", tools="plugin:dummy")
    fired = []

    async def dispatch(loop, hook):
        fired.append((loop["name"], hook.payload))

    with TestClient(create_hooks_app(store, dispatch)) as client:
        ok = client.post("/hooks/dummy/waved", json={"who": "nix"}, headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 202, ok.text
        assert len(ok.json()["run_ids"]) == 1, ok.json()
        bad = client.post("/hooks/dummy/waved", json={"who": "nix"}, headers={"Authorization": "Bearer nope"})
        assert bad.status_code == 401, bad.text
        invalid = client.post("/hooks/dummy/waved", json={}, headers={"Authorization": "Bearer s3cret"})
        assert invalid.status_code == 422, invalid.text
    assert fired == [("wave", {"who": "nix"})], fired
    print("plugin events OK")

    # MCP: plugin tools are exposed by default and callable over HTTP.
    from starlette.testclient import TestClient as McpClient
    from llmbot.mcp import build_http_app, build_server
    from llmbot.mcp_tools import select_tools

    exposed = select_tools(None, allow_destructive=False, env={})
    assert "dummy_greet" in [t["function"]["name"] for t in exposed]
    token = "k" * 40
    app = build_http_app(build_server(exposed), token.encode(), ["testserver"])
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
        "MCP-Protocol-Version": "2025-06-18",
    }
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "dummy_greet", "arguments": {"name": "mcp"}}}
    with McpClient(app) as client:
        r = client.post("/mcp", json=call, headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["result"]["content"][0]["text"] == "Howdy, mcp!", r.text
    print("plugin over MCP OK")
  '';
in
pkgs.runCommand "llmbot-plugin-loading" { } ''
  export HOME=$TMPDIR
  # Importing the CLI builds an httpx client, which needs a readable CA bundle.
  export SSL_CERT_FILE=${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt
  ${env}/bin/llmbot plugins --plugin-config ${pluginConfig} | tee out
  grep -q dummy_greet out
  grep -q "event: dummy.waved" out
  ${env}/bin/python3 ${checkScript}
  touch $out
''
