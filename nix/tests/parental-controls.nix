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
    from llmbot.tools import call_tool

    def ok(result, label):
        assert not result.startswith("Error"), f"{label} returned error: {result}"
        return result

    def parse_id(result, label):
        m = re.search(r"Override #(\d+) created", result)
        assert m, f"{label}: could not parse override id from: {result}"
        return int(m.group(1))

    # --- basic reads with no overrides active ---

    result = ok(pc_list_children(), "pc_list_children")
    assert "TestChild" in result, f"TestChild not found: {result}"

    # pc_get_access_status with NO active override (baseline)
    result = ok(pc_get_access_status(), "pc_get_access_status (no override)")
    assert "TestChild" in result, f"TestChild not in status: {result}"

    # pc_list_overrides globally (no child name) — exercises /api/v1/overrides
    result = ok(pc_list_overrides(), "pc_list_overrides (global, empty)")

    # pc_list_overrides for specific child — empty
    result = ok(pc_list_overrides("TestChild"), "pc_list_overrides (specific, empty)")

    # --- grant override lifecycle ---

    result = ok(pc_create_override("TestChild", "grant", "1h"), "pc_create_override (grant)")
    grant_id = parse_id(result, "pc_create_override (grant)")

    # pc_get_access_status WITH an active grant override — exercises the active_override branch
    result = ok(pc_get_access_status(), "pc_get_access_status (with grant override)")
    assert "TestChild" in result, f"TestChild not in status: {result}"
    assert "grant" in result.lower(), f"Expected 'grant' in active-override status: {result}"

    # pc_list_overrides globally — should now include the grant
    result = ok(pc_list_overrides(), "pc_list_overrides (global, one override)")
    assert f"#{grant_id}" in result, f"Grant #{grant_id} not in global list: {result}"

    # pc_list_overrides for specific child — should include the grant
    result = ok(pc_list_overrides("TestChild"), "pc_list_overrides (specific, one override)")
    assert f"#{grant_id}" in result, f"Grant #{grant_id} not in child list: {result}"

    # --- revoke override (second override, different type) ---

    result = ok(pc_create_override("TestChild", "revoke", "1h"), "pc_create_override (revoke)")
    revoke_id = parse_id(result, "pc_create_override (revoke)")

    # pc_get_access_status with BOTH overrides active
    result = ok(pc_get_access_status(), "pc_get_access_status (with revoke override)")
    assert "TestChild" in result, f"TestChild not in status: {result}"

    # --- cancel both overrides ---

    result = ok(pc_cancel_override(grant_id), "pc_cancel_override (grant)")
    assert "canceled" in result, f"Expected 'canceled': {result}"

    result = ok(pc_cancel_override(revoke_id), "pc_cancel_override (revoke)")
    assert "canceled" in result, f"Expected 'canceled': {result}"

    # --- cancel non-existent override — should return an error message, not raise ---
    result = pc_cancel_override(99999)
    assert "99999" in result, f"Expected id 99999 in response: {result}"

    # --- verify empty again ---
    result = ok(pc_list_overrides("TestChild"), "pc_list_overrides (specific, after cancel)")
    assert f"#{grant_id}" not in result, f"Grant #{grant_id} still listed: {result}"
    assert f"#{revoke_id}" not in result, f"Revoke #{revoke_id} still listed: {result}"

    # --- exercise the full call_tool dispatch path ---
    result = call_tool("pc_list_children", {})
    assert "TestChild" in result, f"call_tool pc_list_children: {result}"

    result = call_tool(
        "pc_create_override",
        {"child_name": "TestChild", "override_type": "grant", "duration": "1h", "reason": "nix test"},
    )
    assert not result.startswith("Error"), f"call_tool pc_create_override: {result}"
    dispatch_id = parse_id(result, "call_tool pc_create_override")

    result = call_tool("pc_get_access_status", {})
    assert not result.startswith("Error"), f"call_tool pc_get_access_status: {result}"
    assert "grant" in result.lower(), f"Expected grant in status via call_tool: {result}"

    result = call_tool("pc_list_overrides", {"child_name": "TestChild"})
    assert not result.startswith("Error"), f"call_tool pc_list_overrides: {result}"
    assert f"#{dispatch_id}" in result, f"Override #{dispatch_id} not found via call_tool: {result}"

    result = call_tool("pc_cancel_override", {"override_id": dispatch_id})
    assert not result.startswith("Error"), f"call_tool pc_cancel_override: {result}"
    assert "canceled" in result, f"Expected 'canceled' via call_tool: {result}"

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
