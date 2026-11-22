{
  pkgs,
  lib,
  config,
  inputs,
  ...
}:

{
  # https://devenv.sh/packages/
  packages = [
    pkgs.git
    pkgs.nixfmt
    pkgs.mongosh
  ];

  # Node/npm come from Meteor's bundled toolchain so versions match the app.
  scripts.npm.exec = ''exec meteor npm "$@"'';

  tasks."jolly-roger:npm-install" = {
    exec = "meteor npm install";
    execIfModified = [
      "package.json"
      "package-lock.json"
    ];
    before = [ "devenv:enterShell" ];
  };

  # https://devenv.sh/git-hooks/
  # Use the repo-pinned biome/oxlint so hooks match `npm run lint`.
  git-hooks.hooks = {
    treefmt.enable = true;
    biome = {
      enable = true;
      package = null;
      settings.binPath = "${pkgs.writeShellScript "biome" ''meteor npx --no biome "$@"''}";
    };
    oxlint = {
      enable = true;
      name = "oxlint";
      package = null;
      entry = "meteor npx --no oxlint --tsconfig tsconfig.json --type-aware --deny-warnings";
      files = ''\.(js|jsx|ts|tsx|mjs|mts)$'';
    };
  };

  # Biome owns JS/TS/JSON/CSS/Markdown formatting; treefmt covers the rest.
  treefmt = {
    enable = true;
    config.programs = {
      shfmt = {
        enable = true;
        indent_size = 4;
      };
      nixfmt.enable = true;
    };
    config.settings.formatter.shfmt.options = [ "--space-redirects" ];
  };

  # See full reference at https://devenv.sh/reference/options/

  devcontainer = {
    enable = true;
    settings = {
      onCreateCommand = "curl https://install.meteor.com/\?release\=3.6.1 | sh";
    };
  };
  difftastic.enable = true;
  delta.enable = true;
}
