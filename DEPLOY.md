# Deploying Macro-Etymological Analyzer on Vultr (NixOS)

This repository includes a reproducible NixOS deployment stack under [`nix/`](nix/) modeled for a Vultr (or Hetzner) VPS using [`nixos-anywhere`](https://github.com/nix-community/nixos-anywhere), [`disko`](https://github.com/nix-community/disko), and [`deploy-rs`](https://github.com/serokell/deploy-rs).

No secrets or SSH keys are stored in git. All 8 SpaCy medium models (`en`, `de`, `fr`, `es`, `pt`, `it`, `nl`, `ja`) are bundled directly into the Nix package so the server never downloads Python packages at runtime.

## Recommended VPS Specs

- **RAM:** 4 GB minimum (8 GB recommended for generous SQLite page-caching and multiple concurrent language models).
- **Disk:** 50+ GB NVMe SSD (holds NixOS, SpaCy models, ~2 GB `etymology.sqlite`, and ~52 MB `texts/`).
- **Initial OS image on Vultr:** Any standard Linux image (e.g., Debian or Ubuntu — `nixos-anywhere` wipes and formats `/dev/vda` via `nix/disko.nix`). Add your SSH key in the Vultr console so `root@<VPS_IP>` is reachable for the one-time install.

## 1. Point DNS to Your Vultr IP

Create DNS records for your domain (configured in [`nix/host.nix`](nix/host.nix) as `macro-etym.org`):

- `A` record: `macro-etym.org` → `<VPS_IP>`
- `A` record: `www.macro-etym.org` → `<VPS_IP>` (redirects permanently to `https://macro-etym.org`)

Caddy will automatically obtain and renew Let's Encrypt TLS certificates once DNS resolves.

## 2. Provision NixOS with `nixos-anywhere` (No Keys in Git)

Stage your SSH **public** key(s) in a temporary local directory and pass `--extra-files` so `nixos-anywhere` copies them onto the new NixOS host at `/var/lib/ssh-keys/` (which `nix/host.nix` configures in `services.openssh.authorizedKeysFiles`):

```bash
# Stage your SSH public key(s) locally (never committed to git)
EXTRA=$(mktemp -d)
mkdir -p "$EXTRA/var/lib/ssh-keys"
cat ~/.ssh/id_ed25519.pub > "$EXTRA/var/lib/ssh-keys/jon.authorized_keys"
cp "$EXTRA/var/lib/ssh-keys/jon.authorized_keys" "$EXTRA/var/lib/ssh-keys/root.authorized_keys"
chmod 755 "$EXTRA/var/lib/ssh-keys"
chmod 644 "$EXTRA/var/lib/ssh-keys/"*.authorized_keys

# Install NixOS onto the fresh Vultr VPS
nix run github:nix-community/nixos-anywhere -- \
  --flake .#macro-etym \
  --extra-files "$EXTRA" \
  root@<VPS_IP>

rm -rf "$EXTRA"
```

> **Tip:** If you have multiple keys (e.g. laptop + desktop), concatenate them all into `jon.authorized_keys`. After install, you can also manage `~/.ssh/authorized_keys` directly on the server.

## 3. Precompute Example Caches & Sync Data

Precompute the compressed `.json.gz` web caches for all 5 preloaded Standard Ebooks locally so clicking *Moby-Dick*, *Pride and Prejudice*, *A Tale of Two Cities*, *Tarzan of the Apes*, or *The Magnificent Ambersons* renders instantaneously on the server (cache keys fingerprint `etymology.sqlite` by size + head/tail bytes, so caches built locally match 100% after `rsync`):

```bash
# Precompute default & common presets (~10 presets × 5 books; add --full for all depth/grouping combos)
macroetym precompute
```

`/var/lib/macroetym` is owned by `jon:users` (mode `0755`) so you can `rsync` data directly without `sudo`. Using `--delay-updates` swaps `etymology.sqlite` atomically so live queries aren't interrupted:

```bash
# Upload the ~2 GB etymology SQLite database
rsync -avhP --delay-updates \
  ~/.local/share/macroetym/etymology.sqlite \
  jon@macro-etym.org:/var/lib/macroetym/etymology.sqlite

# Upload the preloaded Standard Ebooks library
rsync -avhP --delete \
  ./texts/ \
  jon@macro-etym.org:/var/lib/macroetym/texts/

# Upload precomputed example caches so example books load instantaneously
rsync -avhP --delete \
  ~/.local/share/macroetym/cache/ \
  jon@macro-etym.org:/var/lib/macroetym/cache/
```

Any non-precomputed combination or uploaded text is also automatically cached at runtime in `/var/cache/macroetym` (and in-memory via `@st.cache_data`) so subsequent visits are instantaneous too.

Verify the service is healthy:

```bash
ssh jon@macro-etym.org 'systemctl status macroetym caddy'
curl -fsS https://macro-etym.org/_stcore/health
```

## 4. Ongoing Updates with `deploy-rs`

After editing code or NixOS configuration, commit your changes (flakes only read git-tracked files), verify locally, and deploy with automatic magic rollback:

```bash
# Run the full NixOS VM integration test (boots Caddy + Streamlit + fixture SQLite DB)
nix flake check

# Deploy to macro-etym.org
nix run github:serokell/deploy-rs -- .#macro-etym
```

## Architecture & Security Summary

- **Loopback Streamlit service (`macroetym.service`):** Runs as unprivileged user `macroetym` on `127.0.0.1:8501` with `ProtectSystem=strict`, `ReadOnlyPaths=/var/lib/macroetym`, `MemoryMax=3G`, `CPUQuota=200%`, `MACROETYM_AUTO_DOWNLOAD_SPACY=0`, and `maxUploadSize=10` MB.
- **Process-wide caching:** SpaCy pipelines and immutable Glottolog/pycountry tables are cached once per server process across concurrent Streamlit sessions.
- **Caddy + CrowdSec:** Caddy handles automatic HTTPS, WebSocket proxying for Streamlit (`/_stcore/stream`), `X-Frame-Options: SAMEORIGIN` (required for Streamlit HTML annotation iframes), and drops `.php`/dotfile scanner probes with `404`. CrowdSec + firewall bouncer monitor SSH and Caddy JSON access logs.
