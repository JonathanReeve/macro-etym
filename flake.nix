{
  description = "The Macro-Etymological Analyzer — CLI, Streamlit Web UI, and NixOS Vultr deployment";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
    disko = {
      url = "github:nix-community/disko";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    deploy-rs = {
      url = "github:serokell/deploy-rs";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      flake-utils,
      disko,
      deploy-rs,
    }:
    let
      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
        "aarch64-darwin"
      ];

      perSystem = flake-utils.lib.eachSystem supportedSystems (
        system:
        let
          pkgs = import nixpkgs {
            inherit system;
            # it_core_news_md uses CC-BY-NC-SA-3.0 (non-commercial academic/research use)
            config.allowUnfreePredicate =
              pkg: builtins.elem (nixpkgs.lib.getName pkg) [ "it_core_news_md" ];
          };
          inherit (pkgs) lib;
          python = pkgs.python312;
          pyPkgs = python.pkgs;

          # Common C libraries that Python wheels in local uv .venv often require
          libraryPath = lib.makeLibraryPath [
            pkgs.stdenv.cc.cc.lib # libstdc++
            pkgs.zlib
            pkgs.glib
            pkgs.xorg.libX11
          ];

          # Clean source containing only the Python package & packaging metadata
          src = lib.fileset.toSource {
            root = ./.;
            fileset = lib.fileset.unions [
              ./pyproject.toml
              ./README.md
              ./LICENSE.txt
              ./MANIFEST.in
              ./CITATION.cff
              ./robots.txt
              ./sitemap.xml
              ./macroetym
            ];
          };

          macroetymPkg = pyPkgs.buildPythonApplication {
            pname = "macroetym";
            version = "0.4.0";
            pyproject = true;
            inherit src;

            build-system = [
              pyPkgs.setuptools
              pyPkgs.wheel
            ];

            dependencies = with pyPkgs; [
              click
              pycountry
              pandas
              matplotlib
              spacy
              streamlit
              plotly
              requests
              sudachipy
              sudachidict-core
              rich
              gitpython
              newick
              # Bundled SpaCy medium models so production needs zero runtime pip downloads
              spacy-models.en_core_web_md
              spacy-models.de_core_news_md
              spacy-models.fr_core_news_md
              spacy-models.es_core_news_md
              spacy-models.pt_core_news_md
              spacy-models.it_core_news_md
              spacy-models.nl_core_news_md
              spacy-models.ja_core_news_md
            ];

            # pycldf (only used for offline `macroetym init`) and unused spacy-streamlit are not needed at runtime
            dontCheckRuntimeDeps = true;
            doCheck = false;

            postInstall = ''
              cat > $out/bin/macroetym-web <<'EOF'
              #!${python.interpreter}
              import sys
              from pathlib import Path
              from streamlit.web.cli import main
              import macroetym

              web_ui = str(Path(macroetym.__file__).resolve().parent / "web_ui.py")
              sys.argv = ["streamlit", "run", web_ui, *sys.argv[1:]]
              raise SystemExit(main())
              EOF
              chmod +x $out/bin/macroetym-web
              install -Dm644 robots.txt $out/share/macroetym/robots.txt
              install -Dm644 sitemap.xml $out/share/macroetym/sitemap.xml
            '';

            meta = with lib; {
              description = "Macro-etymological textual analysis CLI and Streamlit web UI";
              homepage = "https://github.com/JonathanReeve/macro-etym";
              license = licenses.gpl3Only;
              mainProgram = "macroetym";
            };
          };
        in
        {
          packages = {
            macroetym = macroetymPkg;
            default = macroetymPkg;
          };

          checks =
            {
              macroetym = macroetymPkg;
            }
            // lib.optionalAttrs pkgs.stdenv.hostPlatform.isLinux {
              vm-test = import ./nix/vm-test.nix {
                inherit pkgs macroetymPkg;
              };
            };

          devShells.default = pkgs.mkShell {
            packages = [
              python
              pkgs.uv
              pkgs.bump2version
              pkgs.rsync
              pkgs.sqlite
              pkgs.caddy
            ];

            # 1. Tell uv not to download managed Python versions
            # 2. Tell uv exactly which python interpreter to use (the Nix one)
            env = {
              UV_PYTHON_DOWNLOADS = "never";
              UV_PYTHON = "${python}/bin/python";
            };

            # Expose dynamic libraries pre-compiled wheels expect in local .venv
            shellHook = ''
              export LD_LIBRARY_PATH=${libraryPath}:$LD_LIBRARY_PATH

              if [ ! -d ".venv" ]; then
                echo "Creating virtual environment..."
                ${pkgs.uv}/bin/uv venv
              fi

              source .venv/bin/activate

              if [ "pyproject.toml" -nt ".venv_timestamp" ]; then
                echo "pyproject.toml has changed, installing dependencies..."
                ${pkgs.uv}/bin/uv sync
                ${pkgs.uv}/bin/uv pip install -e .
                touch .venv_timestamp
              fi

              echo "Python environment ready."
              echo "Python: $(which python)"
              echo "UV: $(which uv)"
            '';
          };
        }
      );

      nixosSystem = nixpkgs.lib.nixosSystem {
        system = "x86_64-linux";
        specialArgs = {
          macroetymPkg = perSystem.packages.x86_64-linux.macroetym;
        };
        modules = [
          disko.nixosModules.disko
          ./nix/host.nix
        ];
      };
    in
    perSystem
    // {
      nixosModules.default = import ./nix/module.nix;

      nixosConfigurations.macro-etym = nixosSystem;

      deploy.nodes.macro-etym = {
        hostname = "macro-etym.org";
        sshUser = "jon";
        user = "root";
        magicRollback = true;
        autoRollback = true;
        profiles.system = {
          path = deploy-rs.lib.x86_64-linux.activate.nixos nixosSystem;
        };
      };
    };
}
