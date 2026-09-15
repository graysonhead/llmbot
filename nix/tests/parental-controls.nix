{ pkgs, parental-controls, llmbot }:

let
  testPython = pkgs.python3.withPackages (_: [ llmbot ]);

  testScriptPy = pkgs.writeText "test-parental-controls.py" ''
    import os
    import re
    import sys

    # Set before import so the module-level constant picks it up.
    os.environ["PARENTAL_CONTROLS_URL"] = "http://127.0.0.1:8000"

    from llmbot.parental_controls_tools import (
        pc_cancel_override,
        pc_create_override,
        pc_get_access_status,
        pc_list_children,
        pc_list_overrides,
    )

    result = pc_list_children()
    assert "TestChild" in result, f"pc_list_children missing TestChild: {result}"
    assert not result.startswith("Error"), f"pc_list_children error: {result}"

    result = pc_get_access_status()
    assert not result.startswith("Error"), f"pc_get_access_status error: {result}"
    assert "TestChild" in result, f"pc_get_access_status missing TestChild: {result}"

    result = pc_create_override("TestChild", "grant", "1h")
    assert not result.startswith("Error"), f"pc_create_override error: {result}"
    m = re.search(r"Override #(\d+) created", result)
    assert m, f"Could not parse override id from: {result}"
    override_id = int(m.group(1))

    result = pc_list_overrides("TestChild")
    assert not result.startswith("Error"), f"pc_list_overrides error: {result}"
    assert f"#{override_id}" in result, f"Override #{override_id} not in: {result}"

    result = pc_cancel_override(override_id)
    assert not result.startswith("Error"), f"pc_cancel_override error: {result}"
    assert "canceled" in result, f"Expected 'canceled' in: {result}"

    result = pc_list_overrides("TestChild")
    assert f"#{override_id}" not in result, f"Override #{override_id} still active: {result}"

    print("All parental-controls tool tests passed!")
    sys.exit(0)
  '';
in
pkgs.testers.nixosTest {
  name = "llmbot-parental-controls-integration";

  nodes.machine = { pkgs, ... }: {
    imports = [ parental-controls.nixosModules.parental-controls-server ];

    services.parental-controls = {
      enable = true;
      secretKey = "test-secret-key";
      package = parental-controls.packages.${pkgs.system}.parental-controls-server;
    };
  };

  testScript = ''
    machine.start()
    machine.wait_for_unit("parental-controls.service")
    machine.wait_for_open_port(8000)

    machine.succeed(
        "curl -sf -X POST http://127.0.0.1:8000/api/v1/children "
        "-H 'Content-Type: application/json' "
        "-d '{\"name\":\"TestChild\",\"pin\":\"1234\"}'"
    )

    machine.succeed("${testPython}/bin/python3 ${testScriptPy}")
  '';
}
