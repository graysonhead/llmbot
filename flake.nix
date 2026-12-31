{
  description = "A Python Package";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils, ... }:
    {
      # Export the NixOS module
      nixosModules.default = import ./module.nix;
      nixosModule = self.nixosModules.default;

      # Plugins shipped with llmbot, for services.llmbot.plugins.<name>.package
      lib.healthchecksPlugin = ps: ps.buildPythonPackage {
        pname = "llmbot-healthchecks";
        version = "0.1.0";
        format = "pyproject";
        src = ./plugins/healthchecks;
        build-system = [ ps.setuptools ];
        dependencies = [ ps.requests ];
        pythonImportsCheck = [ "llmbot_healthchecks" ];
      };
    } //
    flake-utils.lib.eachDefaultSystem (system:
      let
        ## Import nixpkgs:
        pkgs = import nixpkgs { inherit system; };

        ## Jinja2 3.1.6 has a cache-key regression (tuple containing a dict →
        ## unhashable). Pin to 3.1.5 until a fixed version lands in nixpkgs.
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

        ## Read pyproject.toml file:
        pyproject = builtins.fromTOML (builtins.readFile ./pyproject.toml);

        ## Get project specification:
        project = pyproject.project;


        ## Get the package:
        package = pkgs.python3Packages.buildPythonPackage {
          ## Set the package name:
          pname = project.name;

          ## Inherit the package version:
          inherit (project) version;

          ## Set the package format:
          format = "pyproject";

          ## Set the package source:
          src = ./.;

          ## Specify the build system to use:
          build-system = with pkgs.python3Packages; [
            setuptools
          ];

          ## Specify test dependencies:
          nativeCheckInputs = [
            ## Python dependencies:
            pkgs.python3Packages.mypy
            pkgs.python3Packages.nox
            pkgs.python3Packages.pytest
            pkgs.python3Packages.ruff

            ## Non-Python dependencies:
            pkgs.taplo
          ];

          ## Define the check phase:
          checkPhase = ''
            runHook preCheck
            nox
            runHook postCheck
          '';

          ## Specify production dependencies:
          propagatedBuildInputs = (with pkgs.python3Packages; [
            anthropic
            caldav
            click
            discordpy
            fastapi
            icalendar
            jsonschema
            mcp
            ollama
            python-multipart
            requests
            uvicorn
          ]) ++ [
            pkgs.python3Packages."google-auth"
            pkgs.python3Packages."google-auth-oauthlib"
            jinja2-fixed
          ];
        };

        ## Make our package editable:
        editablePackage = pkgs.python3.pkgs.mkPythonEditablePackage {
          pname = project.name;
          inherit (project) scripts version;
          root = "$PWD";
        };

      in
      {
        ## Project packages output:
        packages = {
          "${project.name}" = package;
          default = self.packages.${system}.${project.name};
        };

        checks.plugin-loading = import ./nix/tests/plugin-loading.nix {
          inherit pkgs;
          llmbot = package;
        };

        checks.healthchecks-plugin =
          self.lib.healthchecksPlugin pkgs.python3Packages;

        checks.mcp-module = import ./nix/tests/mcp-module.nix {
          inherit pkgs;
          llmbot = package;
        };

        ## Project development shell output:
        devShells = {
          default = pkgs.mkShell {
            inputsFrom = [
              package
            ];

            buildInputs = [
              #################
              ## OUR PACKAGE ##
              #################

              editablePackage

              #################
              # VARIOUS TOOLS #
              #################

              pkgs.python3Packages.build
              pkgs.python3Packages.ipython

              ####################
              # EDITOR/LSP TOOLS #
              ####################

              # LSP server:
              pkgs.python3Packages.python-lsp-server

              # LSP server plugins of interest:
              pkgs.python3Packages.pylsp-mypy
              pkgs.python3Packages.pylsp-rope
              pkgs.python3Packages.python-lsp-ruff
            ];
          };
        };
      });
}
