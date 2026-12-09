{
  description = "fakeperson";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
    in {
      packages = forAll (pkgs: rec {
        fakeperson = pkgs.python3Packages.buildPythonApplication {
          pname = "fakeperson";
          version = "0.1.0";
          pyproject = true;
          src = ./.;
          build-system = [ pkgs.python3Packages.hatchling ];
          dependencies = [ pkgs.python3Packages.httpx ];
          nativeCheckInputs = [ pkgs.python3Packages.pytestCheckHook ];
          pythonImportsCheck = [ "fakeperson" ];
          meta = {
            description = "Synthetic, clearly-labelled fictional characters and test data for development, games and creative work (Linux, Quickshell).";
            license = pkgs.lib.licenses.mit;
            mainProgram = "fakeperson";
          };
        };
        default = fakeperson;
      });
      devShells = forAll (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            (python3.withPackages (p: with p; [ httpx pytest mypy ]))
            ruff
          ];
        };
      });
    };
}
