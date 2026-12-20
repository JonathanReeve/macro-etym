# Deploying Macro-Etymological Analyzer on Vultr (NixOS)

This repository includes a reusable NixOS module ([`nix/module.nix`](nix/module.nix)) and standalone VPS configuration ([`nix/host.nix`](nix/host.nix), [`nix/disko.nix`](nix/disko.nix), [`nix/vm-test.nix`](nix/vm-test.nix)) with all 8 SpaCy medium models (`en`, `de`, `fr`, `es`, `pt`, `it`, `nl`, `ja`) bundled directly into the Nix package and zero secrets or SSH keys stored in git.

## Current Production Setup (Co-Hosted with `corpus-db.org`)

`https://macro-etym.org` (and `www.macro-etym.org` → redirect) is currently co-hosted on the same Vultr NixOS VPS as `corpus-db.org` (`155.138.224.250`) via `~/Programaroj/corpus-db/flake.nix` and `nix/host.nix`:

- **DNS (Vultr DNS, `ns1.vultr.com` / `ns2.vultr.com`):** `A` → `155.138.224.250`, `CNAME www` → `macro-etym.org`.
- **Service:** `macroetym.service` runs on `127.0.0.1:8501` (`MemoryMax=1536M`; bump to `2500M` after upgrading VPS to 4 GB RAM), reverse-proxied by Caddy with auto-TLS and CrowdSec.
- **Data (`/var/lib/macroetym/`):** `etymology.sqlite` (2.1 GB), `texts/` (52 MB), and 50 precomputed v2 `.json.gz` example caches (`cache/`, ~10.6 MB).

### Deploying Updates to the Co-Hosted VPS

```bash
# 1. Commit changes in ~/Programaroj/macro-etym (rebuild precomputed caches if UI/HTML changed)
cd ~/Programaroj/macro-etym
rm -rf ~/.local/share/macroetym/cache && .venv/bin/macroetym precompute

# 2. Update the flake input in ~/Programaroj/corpus-db and deploy via deploy-rs
cd ~/Programaroj/corpus-db
nix flake update macro-etym
nix run github:serokell/deploy-rs -- .#corpus-db --skip-checks

# 3. Sync updated precomputed caches (if rebuilt)
rsync -avh --delete ~/.local/share/macroetym/cache/ jon@corpus-db.org:/var/lib/macroetym/cache/
```

> **Note for GitHub Actions CI:** Switch `macro-etym.url` in `corpus-db/flake.nix` from `git+file:///home/jon/Programaroj/macro-etym` to `github:JonathanReeve/macro-etym/main` and run `nix flake update macro-etym`. Also add the `@static_seo` Caddy block (`path /robots.txt /sitemap.xml` → `root * ${macroetymPkg}/share/macroetym` + `file_server`) from [`nix/host.nix`](nix/host.nix) to `corpus-db/nix/host.nix` so `https://macro-etym.org/robots.txt` and `https://macro-etym.org/sitemap.xml` are served directly by Caddy.

---

## Standalone VPS Deployment (Optional)

If you ever move `macro-etym` onto its own dedicated Vultr/Hetzner VPS, follow the standalone instructions below:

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
