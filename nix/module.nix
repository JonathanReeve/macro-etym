{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.macroetym;
in
{
  options.services.macroetym = {
    enable = lib.mkEnableOption "Macro-Etymological Analyzer Streamlit web service";

    package = lib.mkOption {
      type = lib.types.package;
      description = "The macroetym package providing macroetym and macroetym-web binaries.";
    };

    bind = lib.mkOption {
      type = lib.types.str;
      default = "127.0.0.1";
      description = "Listen address for Streamlit (kept on loopback behind Caddy).";
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8501;
      description = "Listen port for Streamlit.";
    };

    dataDir = lib.mkOption {
      type = lib.types.path;
      default = "/var/lib/macroetym";
      description = "Directory containing etymology.sqlite and preloaded texts/.";
    };

    dbPath = lib.mkOption {
      type = lib.types.path;
      default = "/var/lib/macroetym/etymology.sqlite";
      description = "Path to the read-only etymology.sqlite database.";
    };

    textsDir = lib.mkOption {
      type = lib.types.path;
      default = "/var/lib/macroetym/texts";
      description = "Path to the preloaded Standard Ebooks texts directory.";
    };

    precomputedCacheDir = lib.mkOption {
      type = lib.types.path;
      default = "/var/lib/macroetym/cache";
      description = "Read-only directory of precomputed .json.gz analysis caches for example texts.";
    };

    maxUploadSizeMb = lib.mkOption {
      type = lib.types.ints.positive;
      default = 10;
      description = "Maximum uploaded file size in MB.";
    };

    memoryMax = lib.mkOption {
      type = lib.types.str;
      default = "3G";
      description = "systemd MemoryMax cgroup cap to protect VPS stability.";
    };

    cpuQuota = lib.mkOption {
      type = lib.types.str;
      default = "200%";
      description = "systemd CPUQuota limit.";
    };
  };

  config = lib.mkIf cfg.enable {
    users.users.macroetym = {
      isSystemUser = true;
      group = "macroetym";
      description = "Macro-Etymological Analyzer service user";
    };
    users.groups.macroetym = { };

    systemd.services.macroetym = {
      description = "Macro-Etymological Analyzer Web UI (Streamlit)";
      after = [ "network.target" ];
      wantedBy = [ "multi-user.target" ];

      environment = {
        MACROETYM_DATA_DIR = toString cfg.dataDir;
        MACROETYM_DB_PATH = toString cfg.dbPath;
        MACROETYM_TEXTS_DIR = toString cfg.textsDir;
        MACROETYM_PRECOMPUTED_CACHE_DIR = toString cfg.precomputedCacheDir;
        MACROETYM_CACHE_DIR = "/var/cache/macroetym";
        MACROETYM_AUTO_DOWNLOAD_SPACY = "0";
        HOME = "/run/macroetym";
        XDG_CONFIG_HOME = "/run/macroetym/.config";
        XDG_CACHE_HOME = "/run/macroetym/.cache";
        STREAMLIT_SERVER_HEADLESS = "true";
        STREAMLIT_SERVER_ADDRESS = cfg.bind;
        STREAMLIT_SERVER_PORT = toString cfg.port;
        STREAMLIT_SERVER_MAX_UPLOAD_SIZE = toString cfg.maxUploadSizeMb;
        STREAMLIT_SERVER_ENABLE_CORS = "false";
        STREAMLIT_SERVER_ENABLE_XSRF_PROTECTION = "true";
        STREAMLIT_BROWSER_GATHER_USAGE_STATS = "false";
        PYTHONUNBUFFERED = "1";
      };

      serviceConfig = {
        Type = "simple";
        User = "macroetym";
        Group = "macroetym";
        ExecStart = "${cfg.package}/bin/macroetym-web";
        Restart = "on-failure";
        RestartSec = "3s";

        RuntimeDirectory = "macroetym";
        RuntimeDirectoryMode = "0750";
        CacheDirectory = "macroetym";
        CacheDirectoryMode = "0750";
        WorkingDirectory = "/run/macroetym";

        # Resource & security hardening
        MemoryMax = cfg.memoryMax;
        CPUQuota = cfg.cpuQuota;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        NoNewPrivileges = true;
        LockPersonality = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        CapabilityBoundingSet = "";
        ReadOnlyPaths = [ "-${toString cfg.dataDir}" ];
      };
    };
  };
}
