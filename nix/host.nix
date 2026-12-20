# Portable NixOS VPS configuration for Macro-Etymological Analyzer (Vultr / Hetzner, 4-8 GB RAM, 50+ GB NVMe).
#
# Zero secrets or SSH keys are stored in git. Provide SSH authorized keys at install time via
# `nixos-anywhere --extra-files` into `/var/lib/ssh-keys/{jon,root}.authorized_keys` (see DEPLOY.md).
{
  config,
  lib,
  modulesPath,
  pkgs,
  macroetymPkg,
  ...
}:
let
  domain = "macro-etym.org";
  appPort = 8501;
in
{
  imports = [
    (modulesPath + "/profiles/qemu-guest.nix")
    ./module.nix
    ./disko.nix
  ];

  networking.hostName = "macro-etym";
  networking.useDHCP = lib.mkDefault true;
  services.qemuGuest.enable = true;
  time.timeZone = "America/New_York";
  i18n.defaultLocale = "en_US.UTF-8";

  boot.loader.grub = {
    enable = true;
    efiSupport = true;
    efiInstallAsRemovable = true;
  };

  zramSwap = {
    enable = true;
    memoryPercent = 25;
  };

  swapDevices = [
    {
      device = "/var/lib/swapfile";
      size = 2048;
    }
  ];

  environment.systemPackages = with pkgs; [
    macroetymPkg
    git
    rsync
    sqlite
    htop
    vim
    tmux
  ];

  # Macro-Etymological Analyzer Streamlit server (loopback only, behind Caddy)
  services.macroetym = {
    enable = true;
    package = macroetymPkg;
    bind = "127.0.0.1";
    port = appPort;
    dataDir = "/var/lib/macroetym";
    dbPath = "/var/lib/macroetym/etymology.sqlite";
    textsDir = "/var/lib/macroetym/texts";
    precomputedCacheDir = "/var/lib/macroetym/cache";
    maxUploadSizeMb = 10;
    memoryMax = "3G";
  };

  # Caddy reverse proxy: automatic Let's Encrypt TLS, WebSocket support for Streamlit,
  # JSON access logs for CrowdSec, and immediate drop of common scanner probes.
  services.caddy = {
    enable = true;
    logFormat = "level INFO";
    virtualHosts.${domain} = {
      extraConfig = ''
        encode zstd gzip

        log {
          output file /var/log/caddy/access.log {
            roll_size 50MiB
            roll_keep 10
            roll_keep_for 720h
          }
          format json
        }

        header {
          TDM-Reservation "1"
          X-Content-Type-Options "nosniff"
          X-Frame-Options "SAMEORIGIN"
          Referrer-Policy "strict-origin-when-cross-origin"
        }

        # Serve robots.txt and sitemap.xml directly from the packaged static assets
        @static_seo {
          path /robots.txt /sitemap.xml
        }
        handle @static_seo {
          root * ${macroetymPkg}/share/macroetym
          file_server
        }

        # Immediately reject WordPress / PHP / dotfile scanner noise
        @probes {
          path *.php /wp-admin* /wp-login* /wp-content* /xmlrpc.php /.env /.git*
        }
        handle @probes {
          respond 404
        }

        handle {
          reverse_proxy 127.0.0.1:${toString appPort}
        }
      '';
    };

    virtualHosts."www.${domain}" = {
      extraConfig = ''
        redir https://${domain}{uri} permanent
      '';
    };
  };

  # CrowdSec IPS watching SSH & Caddy JSON access logs
  services.crowdsec = {
    enable = true;
    autoUpdateService = true;
    hub.collections = [
      "crowdsecurity/linux"
      "crowdsecurity/sshd"
      "crowdsecurity/caddy"
      "crowdsecurity/http-cve"
    ];
    localConfig.acquisitions = [
      {
        source = "journalctl";
        journalctl_filter = [ "_SYSTEMD_UNIT=sshd.service" ];
        labels.type = "syslog";
      }
      {
        filenames = [ "/var/log/caddy/access.log" ];
        labels.type = "caddy";
      }
    ];
  };

  users.users.crowdsec.extraGroups = [
    "systemd-journal"
    "caddy"
  ];
  systemd.services.crowdsec.serviceConfig.ReadOnlyPaths = [ "/var/log/caddy" ];

  services.crowdsec-firewall-bouncer.enable = true;

  # Hardened SSH (no keys stored in git; place public keys in /var/lib/ssh-keys/<user>.authorized_keys
  # via `nixos-anywhere --extra-files` or in ~/.ssh/authorized_keys)
  services.openssh = {
    enable = true;
    authorizedKeysFiles = lib.mkForce [
      "/var/lib/ssh-keys/%u.authorized_keys"
      "%h/.ssh/authorized_keys"
      "/etc/ssh/authorized_keys.d/%u"
    ];
    settings = {
      PermitRootLogin = "prohibit-password";
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
    };
  };

  networking.firewall = {
    enable = true;
    allowedTCPPorts = [
      22
      80
      443
    ];
  };

  users.users.jon = {
    isNormalUser = true;
    extraGroups = [ "wheel" ];
  };

  security.sudo.wheelNeedsPassword = false;

  # Unprivileged rsync upload directory for etymology.sqlite, texts/, & precomputed cache
  systemd.tmpfiles.rules = [
    "d /var/lib/macroetym 0755 jon users -"
    "d /var/lib/macroetym/texts 0755 jon users -"
    "d /var/lib/macroetym/cache 0755 jon users -"
    "d /var/lib/ssh-keys 0755 root root -"
    "d /var/log/caddy 0750 caddy caddy -"
  ];

  nix.settings = {
    experimental-features = [
      "nix-command"
      "flakes"
    ];
    trusted-users = [
      "root"
      "@wheel"
    ];
    auto-optimise-store = true;
  };

  system.stateVersion = "25.05";
}
